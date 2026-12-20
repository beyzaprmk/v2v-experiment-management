"""Unit tests for shell session execution semantics, GUI providers, and backend registry."""

from pathlib import Path

import pytest

from v2v_experiment_manager.config.profiles import CommandStep, ResolvedExecutionPlan
from v2v_experiment_manager.domain.enums import BackendName, RunStatus
from v2v_experiment_manager.errors import RunnerError
from v2v_experiment_manager.runner.factory import BackendRegistry
from v2v_experiment_manager.runner.gui import (
    GuiProviderRegistry,
    NoneGuiProvider,
    NoVncGuiProvider,
    X11GuiProvider,
)
from v2v_experiment_manager.runner.local import LocalSubprocessRunner
from v2v_experiment_manager.runner.shell_session import build_shell_session_script, quote_argv


class TestShellSessionScript:
    def test_ordering_deduplication_and_escaping(self):
        steps = (
            CommandStep(shell='export PATH="$SUMO_HOME/bin:$PATH"'),
            CommandStep(working_directory="/opt/omnetpp-6.2.0", shell="source ./setenv -q", once_per_session=True),
            # Duplicate once_per_session step must NOT appear a second time.
            CommandStep(working_directory="/opt/omnetpp-6.2.0", shell="source ./setenv -q", once_per_session=True),
        )
        script = build_shell_session_script(
            environment={"SUMO_HOME": "/opt/sumo-1.22.0", "DISPLAY": "host.docker.internal:0"},
            init_steps=steps,
            working_directory="/opt/plexe-3.2/examples/platooning",
            final_executable="./run",
            final_arguments=("-v", "-u", "Qtenv", "--note", "a value with 'quotes' & spaces"),
        )
        assert script.startswith("set -e\n")
        assert script.count("source ./setenv -q") == 1
        assert "export DISPLAY=host.docker.internal:0" in script
        assert "export SUMO_HOME=/opt/sumo-1.22.0" in script
        assert script.index("cd /opt/omnetpp-6.2.0") < script.index("source ./setenv -q")
        assert script.index("source ./setenv -q") < script.index("cd /opt/plexe-3.2/examples/platooning")
        assert "exec ./run -v -u Qtenv --note" in script
        assert quote_argv(["a b", "c'd"]) == "'a b' 'c'\"'\"'d'"


class TestRealLocalShellExecution:
    def _plan(self, tmp_path: Path, **overrides) -> ResolvedExecutionPlan:
        out = tmp_path / "run-out"
        out.mkdir(exist_ok=True)
        defaults = dict(
            run_id="run-shell-1",
            scenario_id="SCN-001",
            scenario_version="SCN-001.1234567890abcdef",
            seed=0,
            environment_id="local-test",
            execution_profile_id="prof-test",
            backend=BackendName.LOCAL,
            shell="/bin/bash",
            init_steps=(),
            environment={},
            gui_provider="none",
            gui_settings={"provider": "none"},
            final_executable="/bin/echo",
            final_arguments=("ok",),
            effective_working_directory=str(tmp_path),
            output_directory=str(out / "simulation"),
            host_output_directory=out,
            timeout_s=10.0,
            terminate_grace_s=2.0,
        )
        defaults.update(overrides)
        script = build_shell_session_script(
            environment=defaults["environment"],
            init_steps=defaults["init_steps"],
            working_directory=defaults["effective_working_directory"],
            final_executable=defaults.get("final_executable"),
            final_arguments=defaults.get("final_arguments", ()),
            final_shell_command=defaults.get("final_shell_command"),
        )
        defaults["rendered_session_script"] = script
        return ResolvedExecutionPlan(**defaults)

    def test_same_shell_persistence_and_source_setenv_once(self, tmp_path):
        init_dir = tmp_path / "omnetpp"
        init_dir.mkdir()
        sim_dir = tmp_path / "sim"
        sim_dir.mkdir()
        counter_file = tmp_path / "setenv_count.txt"
        # Simulate OMNeT++ setenv reading an unset variable and exporting OMNET_READY.
        (init_dir / "setenv").write_text(
            f'echo x >> "{counter_file}"\n'
            'UNUSED="${IN_NIX_SHELL}"\n'
            'export OMNET_READY="yes-from-setenv"\n'
            'export PATH="$SUMO_HOME/bin:$PATH"\n',
            encoding="utf-8",
        )
        steps = (
            CommandStep(working_directory=str(init_dir), shell="source ./setenv", once_per_session=True),
            CommandStep(working_directory=str(init_dir), shell="source ./setenv", once_per_session=True),
        )
        plan = self._plan(
            tmp_path,
            environment={"SUMO_HOME": "/custom/sumo"},
            init_steps=steps,
            effective_working_directory=str(sim_dir),
            final_executable=None,
            final_arguments=(),
            final_shell_command='printf "PWD=%s READY=%s PATH_HAS_SUMO=%s\\n" "$PWD" "$OMNET_READY" "$(echo "$PATH" | grep -c /custom/sumo)"',
        )
        result = LocalSubprocessRunner(terminate_grace_s=1.0).execute_plan(plan)
        assert result.status is RunStatus.COMPLETED
        assert result.return_code == 0
        stdout = result.stdout_path.read_text(encoding="utf-8")
        assert f"PWD={sim_dir.resolve()}" in stdout or f"PWD={sim_dir}" in stdout
        assert "READY=yes-from-setenv" in stdout
        assert "PATH_HAS_SUMO=1" in stdout
        # Proven: setenv was sourced strictly ONCE.
        assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 1

    def test_init_failure_stops_simulation_and_preserves_exit_code(self, tmp_path):
        marker = tmp_path / "sim_should_not_run.txt"
        steps = (
            CommandStep(shell="echo failing-init >&2; exit 42"),
        )
        plan = self._plan(
            tmp_path,
            init_steps=steps,
            final_executable=None,
            final_arguments=(),
            final_shell_command=f'echo ran > "{marker}"',
        )
        result = LocalSubprocessRunner(terminate_grace_s=1.0).execute_plan(plan)
        assert result.status is RunStatus.FAILED
        assert result.return_code == 42
        assert "failing-init" in result.stderr_path.read_text(encoding="utf-8")
        assert not marker.exists()

    def test_timeout_reports_timed_out(self, tmp_path):
        plan = self._plan(
            tmp_path,
            final_executable=None,
            final_arguments=(),
            final_shell_command="sleep 30",
            timeout_s=0.4,
            terminate_grace_s=0.5,
        )
        result = LocalSubprocessRunner(terminate_grace_s=0.5).execute_plan(plan)
        assert result.status is RunStatus.TIMED_OUT
        assert result.timed_out is True


class TestGuiProviders:
    def test_none_provider_always_passes(self):
        provider = NoneGuiProvider()
        res = provider.validate({})
        assert res.passed is True
        assert provider.environment({}) == {}

    def test_x11_provider_validates_display_and_xquartz_without_mutating_host(self):
        p_down = X11GuiProvider(host_system="Darwin", xquartz_probe=lambda: False)
        res_missing = p_down.validate({"display": None, "xquartz_required": True})
        assert res_missing.passed is False

        res_down = p_down.validate({"display": "host.docker.internal:0", "xquartz_required": True})
        assert res_down.passed is False
        assert "open -a XQuartz" in (res_down.remediation or "")
        assert "xhost +localhost" in (res_down.remediation or "")

        p_up = X11GuiProvider(host_system="Darwin", xquartz_probe=lambda: True)
        res_up = p_up.validate({"display": "host.docker.internal:0", "xquartz_required": True})
        assert res_up.passed is True
        assert p_up.environment({"display": "host.docker.internal:0"}) == {"DISPLAY": "host.docker.internal:0"}

    def test_novnc_provider_validates_config_and_reachability(self):
        p_down = NoVncGuiProvider(tcp_probe=lambda h, p, t: False)
        assert p_down.validate({}).passed is False
        res_unreach = p_down.validate({"novnc_url": "http://localhost:6080/vnc.html", "novnc_port": 6080})
        assert res_unreach.passed is False
        assert "not reachable" in res_unreach.message

        p_up = NoVncGuiProvider(tcp_probe=lambda h, p, t: (h, p) == ("localhost", 6080))
        res_ok = p_up.validate({"novnc_url": "http://localhost:6080/vnc.html", "novnc_port": 6080})
        assert res_ok.passed is True

    def test_gui_registry_raises_on_failed_prerequisite_never_downgrades(self):
        reg = GuiProviderRegistry(
            {
                "none": NoneGuiProvider(),
                "x11": X11GuiProvider(host_system="Darwin", xquartz_probe=lambda: False),
                "novnc": NoVncGuiProvider(tcp_probe=lambda h, p, t: False),
            }
        )
        with pytest.raises(RunnerError, match="GUI preflight failed"):
            reg.validate_or_raise("x11", {"display": "host.docker.internal:0", "xquartz_required": True})
        with pytest.raises(RunnerError, match="unsupported GUI provider"):
            reg.get("wayland")


class TestBackendRegistry:
    def test_registry_selects_and_rejects_unregistered_backend(self):
        reg = BackendRegistry()
        with pytest.raises(RunnerError, match="unsupported backend"):
            reg.create_for_plan(
                ResolvedExecutionPlan(
                    run_id="r1",
                    scenario_id="SCN-001",
                    scenario_version="SCN-001.1",
                    seed=0,
                    environment_id="e1",
                    execution_profile_id="p1",
                    backend=BackendName.LOCAL,
                    shell="/bin/bash",
                    effective_working_directory="/tmp",
                    output_directory="/tmp/out",
                    host_output_directory=Path("/tmp/out"),
                    timeout_s=10,
                    terminate_grace_s=2,
                )
            )
