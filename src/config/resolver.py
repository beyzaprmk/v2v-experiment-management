"""Configuration resolution, schema validation, precedence enforcement, and ExecutionPlanBuilder.

Precedence order (lowest to highest):
1. Application defaults
2. Global Manager configuration
3. User environment configuration
4. Execution profile configuration
5. Scenario-specific runtime parameters
6. Explicit per-run overrides

Environment isolation:
Scenarios and per-run parameter overrides cannot override protected user environment
or security settings (docker, backend, container, shell, gui, installation_paths,
protected_keys, or secret environment variables).
"""

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from config.loader import (
    LoadedConfig,
    deep_merge,
    expand_env,
    read_yaml_mapping,
)
from config.profiles import (
    CommandStep,
    ExecutionCommand,
    ExecutionProfile,
    PreflightCheckResult,
    ResolvedExecutionPlan,
    UserEnvironmentProfile,
    is_secret_name,
    redact_environment,
)
from domain.enums import BackendName
from domain.fields import thaw
from errors import ConfigurationError
from scenario.loader import LoadedScenario

_INSTALL_REF_RE = re.compile(r"\{install:([A-Za-z0-9_.-]+)\}")
_TEMPLATE_REF_RE = re.compile(r"\{([a-z_]+)(?::([A-Za-z0-9_.-]+))?\}")

# Keys that a scenario is NEVER permitted to smuggle into its parameters or top-level definition.
FORBIDDEN_SCENARIO_ENV_KEYS = frozenset(
    {
        "docker",
        "docker_container",
        "container",
        "backend",
        "shell",
        "gui",
        "display",
        "xquartz",
        "installation_paths",
        "init_steps",
        "host_platform",
    }
)


def _format_pydantic_error(kind: str, path: Path | str, exc: ValidationError) -> str:
    lines = [f"invalid {kind} ({path}):"]
    for error in exc.errors():
        loc = ".".join(str(p) for p in error["loc"]) or "<root>"
        lines.append(f"  {loc}: {error['msg']}")
    return "\n".join(lines)


def validate_against_schema(document: Mapping[str, Any], schema_path: Path, *, label: str) -> None:
    """Validate a raw mapping against a JSON Schema Draft 2020-12 file."""
    if not schema_path.is_file():
        raise ConfigurationError(f"configuration schema file not found: {schema_path}")
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"cannot load schema {schema_path}: {exc}") from exc
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(dict(document)), key=lambda e: list(e.absolute_path))
    if errors:
        formatted = "; ".join(
            f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in errors[:10]
        )
        raise ConfigurationError(f"{label} violates schema {schema_path.name}: {formatted}")


def _resolve_install_refs(text: str, install_paths: Mapping[str, str], *, context: str) -> str:
    """Expand ``{install:NAME}`` references (up to 3 passes for chained refs)."""
    current = text
    for _ in range(3):
        if "{install:" not in current:
            return current

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in install_paths:
                raise ConfigurationError(
                    f"{context}: references unknown installation_paths key {key!r} "
                    f"(available: {sorted(install_paths)})"
                )
            return install_paths[key]

        current = _INSTALL_REF_RE.sub(_replace, current)
    if "{install:" in current:
        raise ConfigurationError(f"{context}: cyclic {{install:...}} reference in {text!r}")
    return current


def _render_string(
    text: str,
    *,
    install_paths: Mapping[str, str],
    simple_values: Mapping[str, str],
    parameters: Mapping[str, Any],
    context: str,
) -> str:
    """Expand ``{install:NAME}``, simple placeholders, and ``{param:NAME}`` in one string."""
    expanded = _resolve_install_refs(text, install_paths, context=context)

    def _replace(match: re.Match[str]) -> str:
        name, arg = match.group(1), match.group(2)
        if name == "param":
            if arg is None or arg not in parameters:
                raise ConfigurationError(f"{context}: references undefined parameter {arg!r}")
            val = parameters[arg]
            if isinstance(val, bool):
                return "true" if val else "false"
            if isinstance(val, (str, int, float)):
                return str(val)
            raise ConfigurationError(f"{context}: parameter {arg!r} is not a scalar")
        if name == "install":
            return match.group(0)
        if arg is None and name in simple_values:
            return simple_values[name]
        # Leave unknown brace expressions (e.g. bash ${VAR}) untouched if preceded by $.
        start = match.start()
        if start > 0 and expanded[start - 1] == "$":
            return match.group(0)
        raise ConfigurationError(f"{context}: unknown placeholder {match.group(0)!r}")

    return _TEMPLATE_REF_RE.sub(_replace, expanded)


def _find_profile_file(directory: Path, profile_id: str, *, kind: str) -> Path:
    """Locate ``<id>.yaml`` or ``<id>.yml`` in ``directory``. Does not silently fall back to .example."""
    for suffix in (".yaml", ".yml"):
        candidate = directory / f"{profile_id}{suffix}"
        if candidate.is_file():
            return candidate
    raise ConfigurationError(
        f"{kind} {profile_id!r} not found in {directory} "
        f"(expected {profile_id}.yaml or {profile_id}.yml)"
    )


def load_environment_profile(
    path: Path,
    *,
    environ: Mapping[str, str] | None = None,
    schema_path: Path | None = None,
) -> UserEnvironmentProfile:
    """Load, expand env vars, schema-validate, and parse a user environment profile."""
    raw = read_yaml_mapping(path)
    env_map = os.environ if environ is None else environ
    expanded = expand_env(raw, env_map)
    if schema_path is not None:
        validate_against_schema(expanded, schema_path, label=f"environment profile {path}")
    try:
        return UserEnvironmentProfile.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigurationError(_format_pydantic_error("environment profile", path, exc)) from None


def load_execution_profile(
    path: Path,
    *,
    environ: Mapping[str, str] | None = None,
    schema_path: Path | None = None,
) -> ExecutionProfile:
    """Load, expand env vars, schema-validate, and parse an execution profile."""
    raw = read_yaml_mapping(path)
    env_map = os.environ if environ is None else environ
    expanded = expand_env(raw, env_map)
    if schema_path is not None:
        validate_against_schema(expanded, schema_path, label=f"execution profile {path}")
    try:
        return ExecutionProfile.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigurationError(_format_pydantic_error("execution profile", path, exc)) from None


def resolve_environment_ref(
    environment_ref: str | Path,
    *,
    environments_dir: Path,
    schemas_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> UserEnvironmentProfile:
    """Load a ``UserEnvironmentProfile`` by file path or profile ID in ``environments_dir``."""
    schema = (schemas_dir / "environment.schema.json") if schemas_dir and (schemas_dir / "environment.schema.json").is_file() else None
    ref_path = Path(environment_ref)
    if ref_path.is_file():
        return load_environment_profile(ref_path, environ=environ, schema_path=schema)
    if ref_path.suffix in {".yaml", ".yml"} or "/" in str(environment_ref):
        raise ConfigurationError(f"environment profile file not found: {environment_ref}")
    path = _find_profile_file(environments_dir, str(environment_ref), kind="environment profile")
    return load_environment_profile(path, environ=environ, schema_path=schema)


class ConfigurationResolver:
    """Resolves global config, user environment, execution profile, scenario, and overrides."""

    def __init__(
        self,
        loaded_config: LoadedConfig,
        *,
        base_dir: Path | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.loaded_config = loaded_config
        self.base_dir = (base_dir or Path.cwd()).resolve()
        self.environ = os.environ if environ is None else environ
        cfg = loaded_config.config.configuration
        self.environments_dir = self._resolve_dir(cfg.environments_dir)
        self.execution_profiles_dir = self._resolve_dir(cfg.execution_profiles_dir)
        self.scenarios_dir = self._resolve_dir(cfg.scenarios_dir)
        self.schemas_dir = self._resolve_dir(cfg.schemas_dir)

    def _resolve_dir(self, path: Path) -> Path:
        return path if path.is_absolute() else (self.base_dir / path).resolve()

    def _schema_if_present(self, filename: str) -> Path | None:
        candidate = self.schemas_dir / filename
        return candidate if candidate.is_file() else None

    def resolve_environment(
        self,
        environment_ref: str | Path | None = None,
    ) -> UserEnvironmentProfile:
        """Load the authoritative user environment profile from an explicit path/ID or global default."""
        chosen = environment_ref or self.loaded_config.config.configuration.default_environment
        if chosen is not None:
            return resolve_environment_ref(
                chosen,
                environments_dir=self.environments_dir,
                schemas_dir=self.schemas_dir,
                environ=self.environ,
            )
        raise ConfigurationError(
            "no user environment profile configured; pass --environment or set configuration.default_environment"
        )

    def resolve_execution_profile(
        self,
        profile_ref: str | Path | None = None,
        *,
        scenario_profile_ref: str | None = None,
    ) -> ExecutionProfile:
        """Load the execution profile from explicit ref, scenario ref, or global default."""
        schema = self._schema_if_present("execution-profile.schema.json")
        chosen = profile_ref or scenario_profile_ref or self.loaded_config.config.configuration.default_execution_profile
        if chosen is None:
            raise ConfigurationError(
                "no execution profile configured; pass --profile, set scenario.execution_profile, "
                "or set configuration.default_execution_profile"
            )
        ref_path = Path(chosen)
        if ref_path.is_file():
            return load_execution_profile(ref_path, environ=self.environ, schema_path=schema)
        if ref_path.suffix in {".yaml", ".yml"} or "/" in str(chosen):
            raise ConfigurationError(f"execution profile file not found: {chosen}")
        path = _find_profile_file(self.execution_profiles_dir, str(chosen), kind="execution profile")
        return load_execution_profile(path, environ=self.environ, schema_path=schema)

    def check_scenario_isolation(
        self,
        loaded_scenario: LoadedScenario,
        user_env: UserEnvironmentProfile,
    ) -> None:
        """Prevent scenarios from smuggling or overriding protected user environment settings."""
        protected = set(user_env.protected_keys) | FORBIDDEN_SCENARIO_ENV_KEYS
        params = thaw(loaded_scenario.scenario.parameters)
        violations = [k for k in params if k in protected or is_secret_name(str(k))]
        if violations:
            raise ConfigurationError(
                f"scenario {loaded_scenario.scenario.scenario_id!r} attempts to override protected "
                f"environment/security keys: {sorted(violations)}"
            )


class ExecutionPlanBuilder:
    """Builds an immutable ``ResolvedExecutionPlan`` enforcing precedence and validation."""

    def __init__(self, resolver: ConfigurationResolver) -> None:
        self.resolver = resolver

    def build(
        self,
        loaded_scenario: LoadedScenario,
        *,
        run_id: str,
        host_output_directory: Path,
        seed: int | None = None,
        environment_ref: str | Path | None = None,
        execution_profile_ref: str | Path | None = None,
        parameter_overrides: Mapping[str, Any] | None = None,
        run_overrides: Mapping[str, Any] | None = None,
        validation_results: tuple[PreflightCheckResult, ...] = (),
    ) -> ResolvedExecutionPlan:
        from runner.shell_session import build_shell_session_script

        app_cfg = self.resolver.loaded_config.config
        scenario = loaded_scenario.scenario
        if not scenario.enabled:
            raise ConfigurationError(f"scenario {scenario.scenario_id} is disabled")

        # Resolve execution profile first (it may reference a specific environment ID).
        exec_profile = self.resolver.resolve_execution_profile(
            execution_profile_ref,
            scenario_profile_ref=scenario.execution_profile,
        )
        effective_env_ref = environment_ref if environment_ref is not None else exec_profile.environment
        user_env = self.resolver.resolve_environment(effective_env_ref)

        # Enforce environment isolation: scenario cannot override protected environment keys.
        self.resolver.check_scenario_isolation(loaded_scenario, user_env)

        # Reject conflicting backend declarations between environment and execution profile.
        if exec_profile.backend is not None and exec_profile.backend is not user_env.backend:
            raise ConfigurationError(
                f"conflicting backend: execution profile {exec_profile.id!r} requires "
                f"{exec_profile.backend.value!r}, but environment {user_env.id!r} uses "
                f"{user_env.backend.value!r}"
            )
        backend = user_env.backend

        # Seed precedence: per-run arg -> global defaults.seed.
        resolved_seed = seed if seed is not None else app_cfg.defaults.seed
        if resolved_seed is None:
            raise ConfigurationError("no seed given and defaults.seed is not configured")

        # Parameter precedence:
        # 1. app defaults -> 2. scenario parameters -> 3. explicit per-run overrides
        merged_params: dict[str, Any] = deep_merge(
            deep_merge(app_cfg.defaults.parameters, thaw(scenario.parameters)),
            parameter_overrides or {},
        )
        # Ensure per-run parameter overrides also cannot smuggle protected keys or secrets.
        for key in (parameter_overrides or {}):
            if key in set(user_env.protected_keys) or is_secret_name(str(key)):
                raise ConfigurationError(
                    f"per-run parameter override {key!r} cannot override protected environment or secret key"
                )

        # Explicit per-run overrides.
        run_ov = dict(run_overrides or {})

        # Resolve timeout & grace period following precedence:
        # Global manager -> Execution profile -> explicit per-run overrides
        timeout_s = float(
            run_ov.get("timeout_s")
            or exec_profile.timeout_s
            or app_cfg.execution.timeout_s
        )
        terminate_grace_s = float(
            run_ov.get("terminate_grace_s")
            or exec_profile.terminate_grace_s
            or exec_profile.termination_policy.grace_s
            or app_cfg.execution.terminate_grace_s
        )

        # Output directory and execution request path (translated via the single canonical PathMapper).
        from contracts.integration import build_execution_request
        from storage.layout import RunPaths

        run_paths = RunPaths(host_output_directory)
        host_sim_dir = run_paths.simulation_dir
        host_request_path = run_paths.execution_request
        effective_mappings = user_env.effective_path_mappings()
        if backend is BackendName.DOCKER:
            assert user_env.docker is not None
            translated = user_env.path_mapper().host_to_container(host_sim_dir)
            if translated is None:
                raise ConfigurationError(
                    f"host output directory {host_sim_dir} is not covered by "
                    f"environment {user_env.id!r} docker.path_mappings"
                )
            effective_output_dir = str(translated)
            translated_req = user_env.path_mapper().host_to_container(host_request_path)
            if translated_req is None:
                raise ConfigurationError(
                    f"host execution request path {host_request_path} is not covered by "
                    f"environment {user_env.id!r} docker.path_mappings"
                )
            effective_request_path = str(translated_req)
        else:
            effective_output_dir = str(host_sim_dir)
            effective_request_path = str(host_request_path)

        # Build effective installation_paths (including authoritative simulation.container_repository_path).
        install_paths = dict(user_env.installation_paths)
        if (
            backend is BackendName.DOCKER
            and user_env.simulation is not None
            and user_env.simulation.container_repository_path is not None
        ):
            install_paths.setdefault("simulation_repo", str(user_env.simulation.container_repository_path))

        sim_repo_val = ""
        if backend is BackendName.DOCKER and "simulation_repo" in install_paths:
            sim_repo_val = _resolve_install_refs(
                install_paths["simulation_repo"],
                install_paths,
                context=f"environment {user_env.id}.installation_paths.simulation_repo",
            )
        elif user_env.simulation is not None and user_env.simulation.host_repository_path is not None:
            sim_repo_val = str(user_env.simulation.host_repository_path)
        elif app_cfg.simulation.repository_path is not None:
            sim_repo_val = str(app_cfg.simulation.repository_path)

        simple_values = {
            "run_id": run_id,
            "scenario_id": scenario.scenario_id,
            "seed": str(resolved_seed),
            "output_dir": effective_output_dir,
            "simulation_repository": sim_repo_val,
            "execution_request": effective_request_path,
        }

        # Environment variable precedence:
        # 1. Global execution.environment
        # 2. User environment.environment
        # 3. Execution profile environment_overrides
        # 4. Per-run override environment
        raw_env: dict[str, str] = {}
        raw_env.update(app_cfg.execution.environment)
        raw_env.update(user_env.environment)
        raw_env.update(exec_profile.environment_overrides)
        if isinstance(run_ov.get("environment"), Mapping):
            for k, v in run_ov["environment"].items():
                if is_secret_name(str(k)):
                    raise ConfigurationError(f"per-run environment key {k!r} looks like a secret")
                raw_env[str(k)] = str(v)

        resolved_env = {
            k: _render_string(
                v,
                install_paths=install_paths,
                simple_values=simple_values,
                parameters=merged_params,
                context=f"environment[{k}]",
            )
            for k, v in raw_env.items()
        }

        # GUI settings: never silently downgrade!
        gui_mode = run_ov.get("gui_mode") or exec_profile.gui_mode
        if gui_mode != "none" and user_env.gui.provider != gui_mode:
            raise ConfigurationError(
                f"GUI provider mismatch: execution profile {exec_profile.id!r} requires "
                f"gui_mode={gui_mode!r}, but environment {user_env.id!r} configures "
                f"gui.provider={user_env.gui.provider!r} (never silently downgrading)"
            )
        gui_settings: dict[str, Any] = {
            "provider": gui_mode,
            "display": user_env.gui.display if gui_mode != "none" else None,
            "xquartz_required": user_env.gui.xquartz_required if gui_mode == "x11" else False,
            "novnc_url": user_env.gui.novnc_url if gui_mode == "novnc" else None,
            "novnc_port": user_env.gui.novnc_port if gui_mode == "novnc" else None,
            "extra_env": dict(user_env.gui.extra_env) if gui_mode != "none" else {},
        }
        if gui_mode != "none":
            if user_env.gui.display:
                resolved_env["DISPLAY"] = user_env.gui.display
            for k, v in user_env.gui.extra_env.items():
                resolved_env[k] = v

        # Working directory precedence:
        # User environment -> Execution profile -> per-run override
        raw_workdir = (
            run_ov.get("working_directory")
            or exec_profile.working_directory
            or (str(user_env.docker.working_directory) if user_env.docker else user_env.working_directory)
        )
        effective_workdir = _render_string(
            str(raw_workdir),
            install_paths=install_paths,
            simple_values=simple_values,
            parameters=merged_params,
            context="working_directory",
        )

        # Ordered initialization steps: User environment init_steps followed by Execution profile init_steps.
        def _render_step(step: CommandStep, idx: int, source: str, *, default_wd: str | None = None) -> CommandStep:
            wd = (
                _render_string(
                    step.working_directory,
                    install_paths=install_paths,
                    simple_values=simple_values,
                    parameters=merged_params,
                    context=f"{source}[{idx}].working_directory",
                )
                if step.working_directory
                else default_wd
            )
            if step.argv is not None:
                rendered_argv = tuple(
                    _render_string(
                        a,
                        install_paths=install_paths,
                        simple_values=simple_values,
                        parameters=merged_params,
                        context=f"{source}[{idx}].argv",
                    )
                    for a in step.argv
                )
                return step.model_copy(update={"argv": rendered_argv, "working_directory": wd})
            assert step.shell is not None
            rendered_shell = _render_string(
                step.shell,
                install_paths=install_paths,
                simple_values=simple_values,
                parameters=merged_params,
                context=f"{source}[{idx}].shell",
            )
            return step.model_copy(update={"shell": rendered_shell, "working_directory": wd})

        init_steps = tuple(
            [
                *(_render_step(s, i, "environment.init_steps") for i, s in enumerate(user_env.init_steps)),
                *(_render_step(s, i, "profile.init_steps") for i, s in enumerate(exec_profile.init_steps)),
            ]
        )

        # Validation commands: profile commands without explicit working_directory run in effective_workdir;
        # deduplicate by (argv, shell, resolved working_directory) so no check runs twice.
        raw_validations = [
            *(_render_step(s, i, "environment.validation_commands") for i, s in enumerate(user_env.validation_commands)),
            *(
                _render_step(s, i, "profile.validation_commands", default_wd=effective_workdir)
                for i, s in enumerate(exec_profile.validation_commands)
            ),
        ]
        seen_validations: set[tuple[tuple[str, ...] | None, str | None, str | None]] = set()
        deduped_validations: list[CommandStep] = []
        for vstep in raw_validations:
            sig = (vstep.argv, vstep.shell, vstep.working_directory or effective_workdir)
            if sig not in seen_validations:
                seen_validations.add(sig)
                deduped_validations.append(vstep)
        validation_commands = tuple(deduped_validations)

        # Render final command (profile command, optionally overridden in run_overrides).
        cmd_obj: ExecutionCommand = exec_profile.command
        if "command" in run_ov and run_ov["command"] is not None:
            cmd_obj = ExecutionCommand.model_validate(run_ov["command"])

        final_executable: str | None = None
        final_arguments: tuple[str, ...] = ()
        final_shell_command: str | None = None
        if cmd_obj.executable is not None:
            final_executable = _render_string(
                cmd_obj.executable,
                install_paths=install_paths,
                simple_values=simple_values,
                parameters=merged_params,
                context="command.executable",
            )
            final_arguments = tuple(
                _render_string(
                    arg,
                    install_paths=install_paths,
                    simple_values=simple_values,
                    parameters=merged_params,
                    context=f"command.arguments[{i}]",
                )
                for i, arg in enumerate(cmd_obj.arguments)
            )
        else:
            assert cmd_obj.shell is not None
            final_shell_command = _render_string(
                cmd_obj.shell,
                install_paths=install_paths,
                simple_values=simple_values,
                parameters=merged_params,
                context="command.shell",
            )

        rendered_script = build_shell_session_script(
            environment=resolved_env,
            init_steps=init_steps,
            working_directory=effective_workdir,
            final_executable=final_executable,
            final_arguments=final_arguments,
            final_shell_command=final_shell_command,
        )

        host_storage_root = user_env.storage.host_root if user_env.storage else app_cfg.storage.root
        container_storage_root = (
            str(user_env.storage.container_root)
            if (user_env.storage and user_env.storage.container_root)
            else (
                str(user_env.path_mapper().host_to_container(host_storage_root))
                if (backend is BackendName.DOCKER and user_env.path_mapper().host_to_container(host_storage_root))
                else None
            )
        )
        host_sim_repo = (
            user_env.simulation.host_repository_path
            if (user_env.simulation and user_env.simulation.host_repository_path)
            else app_cfg.simulation.repository_path
        )

        execution_request_doc: dict[str, Any] | None = None
        if scenario.simulation is not None:
            execution_request_doc = build_execution_request(
                run_id=run_id,
                scenario_id=scenario.scenario_id,
                seed=resolved_seed,
                execution_mode=gui_mode,
                ini_file=scenario.simulation.ini_file,
                config_name=scenario.simulation.config_name,
                parameters=merged_params,
                output_dir=effective_output_dir,
                required_artifact_types=scenario.evidence.required_artifact_types,
                required_telemetry_groups=scenario.evidence.required_telemetry_groups,
                optional_telemetry_groups=scenario.evidence.optional_telemetry_groups,
            )

        return ResolvedExecutionPlan(
            run_id=run_id,
            scenario_id=scenario.scenario_id,
            scenario_version=loaded_scenario.version_id,
            seed=resolved_seed,
            environment_id=user_env.id,
            execution_profile_id=exec_profile.id,
            backend=backend,
            docker_executable=user_env.docker.executable if user_env.docker else None,
            docker_container=user_env.docker.container if user_env.docker else None,
            docker_image=user_env.docker.image if user_env.docker else None,
            docker_exec_user=user_env.docker.exec_user if user_env.docker else None,
            docker_path_mappings=effective_mappings,
            container_working_directory=str(user_env.docker.working_directory) if user_env.docker else None,
            shell=user_env.shell,
            init_steps=init_steps,
            validation_commands=validation_commands,
            environment=redact_environment(resolved_env),
            gui_provider=gui_mode,
            gui_settings=gui_settings,
            final_executable=final_executable,
            final_arguments=final_arguments,
            final_shell_command=final_shell_command,
            effective_working_directory=effective_workdir,
            output_directory=effective_output_dir,
            host_output_directory=host_output_directory,
            execution_request_path=effective_request_path,
            execution_request=execution_request_doc,
            host_storage_root=host_storage_root,
            container_storage_root=container_storage_root,
            host_simulation_repository=host_sim_repo,
            timeout_s=timeout_s,
            terminate_grace_s=terminate_grace_s,
            dependency_versions=dict(user_env.dependency_versions),
            parameters=merged_params,
            validation_results=validation_results,
            rendered_session_script=rendered_script,
        )
