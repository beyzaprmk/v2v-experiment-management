"""GUI provider abstraction and preflight validation.

GUI handling is decoupled from execution backends (Docker, local).
Supported provider types:
- ``none``: headless execution (no display prerequisites)
- ``x11``: X11 / XQuartz display forwarding (validates prerequisites without modifying host security)
- ``novnc``: browser-based noVNC display (validates configured endpoint; never invents endpoints)

A failed GUI prerequisite ALWAYS raises a clear preflight error; it NEVER silently
downgrades a requested GUI execution to headless mode.
"""

import platform
import socket
import subprocess
from collections.abc import Callable, Mapping
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

from v2v_experiment_manager.config.profiles import GuiProviderName, PreflightCheckResult
from v2v_experiment_manager.errors import RunnerError


@runtime_checkable
class GuiProvider(Protocol):
    name: GuiProviderName

    def validate(self, settings: Mapping[str, Any]) -> PreflightCheckResult:
        """Check prerequisites for this GUI provider without mutating host security settings."""

    def environment(self, settings: Mapping[str, Any]) -> dict[str, str]:
        """Return environment variables required by this GUI provider."""


def _default_is_xquartz_running() -> bool:
    """Read-only check whether XQuartz is running on macOS. Never launches or modifies xhost."""
    try:
        completed = subprocess.run(
            ["pgrep", "-x", "Xquartz"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _default_tcp_reachable(host: str, port: int, timeout_s: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


class NoneGuiProvider:
    name: GuiProviderName = "none"

    def validate(self, settings: Mapping[str, Any]) -> PreflightCheckResult:
        return PreflightCheckResult(
            name="gui.none",
            passed=True,
            message="headless execution selected (no GUI prerequisites)",
        )

    def environment(self, settings: Mapping[str, Any]) -> dict[str, str]:
        return {}


class X11GuiProvider:
    name: GuiProviderName = "x11"

    def __init__(
        self,
        *,
        host_system: str | None = None,
        xquartz_probe: Callable[[], bool] = _default_is_xquartz_running,
    ) -> None:
        self._host_system = (host_system or platform.system()).lower()
        self._xquartz_probe = xquartz_probe

    def validate(self, settings: Mapping[str, Any]) -> PreflightCheckResult:
        display = settings.get("display")
        if not display or not str(display).strip():
            return PreflightCheckResult(
                name="gui.x11",
                passed=False,
                message="X11 GUI provider requires a non-empty 'display' setting (e.g. 'host.docker.internal:0')",
                remediation="Set gui.display in your user environment profile.",
            )
        xquartz_required = bool(settings.get("xquartz_required", False))
        if xquartz_required and self._host_system == "darwin":
            if not self._xquartz_probe():
                return PreflightCheckResult(
                    name="gui.x11",
                    passed=False,
                    message="XQuartz is not running on this macOS host (X11 GUI prerequisite failed)",
                    remediation=(
                        "Prepare host XQuartz manually before running GUI simulations:\n"
                        "  open -a XQuartz\n"
                        "  xhost +localhost"
                    ),
                )
        return PreflightCheckResult(
            name="gui.x11",
            passed=True,
            message=f"X11 GUI provider ready (DISPLAY={display})",
        )

    def environment(self, settings: Mapping[str, Any]) -> dict[str, str]:
        env: dict[str, str] = {}
        if settings.get("display"):
            env["DISPLAY"] = str(settings["display"])
        extra = settings.get("extra_env")
        if isinstance(extra, Mapping):
            env.update({str(k): str(v) for k, v in extra.items()})
        return env


class NoVncGuiProvider:
    name: GuiProviderName = "novnc"

    def __init__(
        self,
        *,
        tcp_probe: Callable[[str, int, float], bool] = _default_tcp_reachable,
    ) -> None:
        self._tcp_probe = tcp_probe

    def validate(self, settings: Mapping[str, Any]) -> PreflightCheckResult:
        url = settings.get("novnc_url")
        port = settings.get("novnc_port")
        if not url and not port:
            return PreflightCheckResult(
                name="gui.novnc",
                passed=False,
                message="noVNC GUI provider is not configured (neither novnc_url nor novnc_port is set)",
                remediation="Configure gui.novnc_url and gui.novnc_port in your environment profile, or use a headless profile.",
            )
        host = "127.0.0.1"
        target_port: int | None = int(port) if port is not None else None
        if url:
            parsed = urlparse(str(url))
            if parsed.hostname:
                host = parsed.hostname
            if parsed.port is not None:
                target_port = parsed.port
            elif target_port is None:
                target_port = 443 if parsed.scheme == "https" else 80
        if target_port is None:
            return PreflightCheckResult(
                name="gui.novnc",
                passed=False,
                message="noVNC GUI provider port could not be determined",
                remediation="Set gui.novnc_port explicitly in your environment profile.",
            )
        if not self._tcp_probe(host, target_port, 2.0):
            return PreflightCheckResult(
                name="gui.novnc",
                passed=False,
                message=f"noVNC service is not reachable at {host}:{target_port}",
                remediation=f"Start or verify your noVNC service listening on {host}:{target_port} before running.",
            )
        return PreflightCheckResult(
            name="gui.novnc",
            passed=True,
            message=f"noVNC GUI provider reachable at {host}:{target_port}",
        )

    def environment(self, settings: Mapping[str, Any]) -> dict[str, str]:
        env: dict[str, str] = {}
        if settings.get("display"):
            env["DISPLAY"] = str(settings["display"])
        extra = settings.get("extra_env")
        if isinstance(extra, Mapping):
            env.update({str(k): str(v) for k, v in extra.items()})
        return env


class GuiProviderRegistry:
    """Registry mapping GUI provider names to provider implementations."""

    def __init__(self, providers: Mapping[str, GuiProvider] | None = None) -> None:
        self._providers: dict[str, GuiProvider] = dict(
            providers
            if providers is not None
            else {
                "none": NoneGuiProvider(),
                "x11": X11GuiProvider(),
                "novnc": NoVncGuiProvider(),
            }
        )

    def register(self, name: str, provider: GuiProvider) -> None:
        self._providers[name] = provider

    def get(self, name: str) -> GuiProvider:
        if name not in self._providers:
            raise RunnerError(
                f"unsupported GUI provider {name!r} (registered: {', '.join(sorted(self._providers))})"
            )
        return self._providers[name]

    def validate_or_raise(self, provider_name: str, settings: Mapping[str, Any]) -> PreflightCheckResult:
        provider = self.get(provider_name)
        result = provider.validate(settings)
        if not result.passed:
            detail = f"{result.message}"
            if result.remediation:
                detail += f"\nRemediation:\n{result.remediation}"
            raise RunnerError(f"GUI preflight failed ({provider_name}): {detail}")
        return result


default_gui_registry = GuiProviderRegistry()
