"""Unit and multi-user configuration tests for EM-DOCKER-003.

Covers:
- Loading and JSON-Schema validation of every shipped .example configuration
- Missing required fields, invalid references, schema version mismatches, secret rejection
- Strict 6-level configuration precedence
- Scenario environment isolation (protected keys cannot be overridden by scenarios)
- Three synthetic user profiles producing independent ResolvedExecutionPlans without code changes
- Dry-run CLI output without launching or creating run directories
"""

import json
from pathlib import Path

import pytest
import yaml

from cli.main import main
from config.loader import expand_env, load_app_config, read_yaml_mapping
from config.profiles import REDACTED, redact_environment, redact_text
from config.resolver import (
    ConfigurationResolver,
    ExecutionPlanBuilder,
    load_environment_profile,
    load_execution_profile,
    validate_against_schema,
)
from domain.enums import BackendName
from errors import ConfigurationError
from scenario.loader import load_scenario

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGS_DIR = REPO_ROOT / "configs"
SCHEMAS_DIR = CONFIGS_DIR / "schemas"


def _base_env(tmp_path: Path) -> dict[str, str]:
    return {
        "EXPERIMENT_DATA_PATH": str(tmp_path / "data"),
        "V2V_SIMULATION_REPOSITORY": str(tmp_path / "sim"),
        "V2V_DOCKER_CONTAINER": "sumo-project",
        "V2V_DOCKER_DATA_PATH": "/workspace/data",
        "V2V_DOCKER_SIMULATION_PATH": "/tmp/v2v-platooning-simulation",
    }


class TestShippedExamplesAndSchemas:
    def test_manager_yaml_example_validates_against_schema_and_loader(self, tmp_path):
        env = _base_env(tmp_path)
        path = CONFIGS_DIR / "manager.yaml.example"
        raw = expand_env(read_yaml_mapping(path), env)
        validate_against_schema(raw, SCHEMAS_DIR / "manager.schema.json", label="manager.yaml.example")
        # manager.yaml.example sets backend: docker without legacy execution.docker (uses profiles);
        # validate schema passes cleanly and local override loads via AppConfig.
        local_override = tmp_path / "local_backend.yaml"
        local_override.write_text("execution:\n  backend: local\n", encoding="utf-8")
        loaded = load_app_config([path, local_override], environ=env)
        assert loaded.config.schema_version == "1.0.0"
        assert loaded.config.configuration.default_environment == "user-a"

    @pytest.mark.parametrize(
        "filename, expected_id, expected_gui",
        [
            ("user-a.yaml.example", "user-a", "x11"),
            ("user-b.yaml.example", "user-b", "none"),
            ("user-c.yaml.example", "user-c", "novnc"),
        ],
    )
    def test_all_three_user_environment_examples_load_and_validate(
        self, tmp_path, filename, expected_id, expected_gui
    ):
        env = _base_env(tmp_path)
        profile = load_environment_profile(
            CONFIGS_DIR / "environments" / filename,
            environ=env,
            schema_path=SCHEMAS_DIR / "environment.schema.json",
        )
        assert profile.id == expected_id
        assert profile.schema_version == "1.0.0"
        assert profile.backend is BackendName.DOCKER
        assert profile.gui.provider == expected_gui
        assert profile.docker is not None
        assert len(profile.init_steps) >= 2

    @pytest.mark.parametrize(
        "filename, expected_id, expected_gui",
        [
            ("docker-headless.yaml.example", "docker-headless", "none"),
            ("docker-x11.yaml.example", "docker-x11", "x11"),
            ("docker-novnc.yaml.example", "docker-novnc", "novnc"),
            ("plexe-qtenv.yaml.example", "plexe-qtenv", "x11"),
        ],
    )
    def test_all_execution_profile_examples_load_and_validate(
        self, tmp_path, filename, expected_id, expected_gui
    ):
        profile = load_execution_profile(
            CONFIGS_DIR / "execution-profiles" / filename,
            environ=_base_env(tmp_path),
            schema_path=SCHEMAS_DIR / "execution-profile.schema.json",
        )
        assert profile.id == expected_id
        assert profile.gui_mode == expected_gui

    @pytest.mark.parametrize("filename", ["SCN-001.yaml", "SCN-001.yaml.example"])
    def test_scenario_files_validate_against_schema_and_are_machine_independent(self, filename):
        path = CONFIGS_DIR / "scenarios" / filename
        raw = read_yaml_mapping(path)
        validate_against_schema(raw, SCHEMAS_DIR / "scenario.schema.json", label=filename)
        loaded = load_scenario(path)
        assert loaded.scenario.scenario_id == "SCN-001"
        assert loaded.scenario.execution_profile == "docker-headless"
        # Ensure no machine-specific settings exist in SCN-001.
        serialized = json.dumps(raw).lower()
        for forbidden in ("sumo-project", "xquartz", "host.docker.internal", "/opt/sumo"):
            assert forbidden not in serialized


class TestValidationAndIsolation:
    def test_missing_required_fields_rejected(self, tmp_path):
        bad_env = tmp_path / "bad_env.yaml"
        bad_env.write_text("id: broken\nschema_version: '1.0.0'\nbackend: docker\n", encoding="utf-8")
        with pytest.raises(ConfigurationError, match="violates schema"):
            load_environment_profile(bad_env, environ={}, schema_path=SCHEMAS_DIR / "environment.schema.json")

    def test_invalid_schema_version_rejected(self, tmp_path):
        bad_prof = tmp_path / "bad_prof.yaml"
        bad_prof.write_text(
            yaml.safe_dump(
                {
                    "id": "p1",
                    "schema_version": "9.9.9",
                    "gui_mode": "none",
                    "command": {"executable": "./run.sh"},
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ConfigurationError, match="violates schema"):
            load_execution_profile(bad_prof, environ={}, schema_path=SCHEMAS_DIR / "execution-profile.schema.json")

    def test_secret_environment_variable_rejected_in_profile(self, tmp_path):
        raw = read_yaml_mapping(CONFIGS_DIR / "environments" / "user-b.yaml.example")
        raw["environment"]["API_TOKEN"] = "super-secret"
        path = tmp_path / "secret_env.yaml"
        path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        with pytest.raises(ConfigurationError, match="looks like a secret"):
            load_environment_profile(path, environ=_base_env(tmp_path))

    def test_invalid_reference_and_missing_profile_rejected(self, tmp_path):
        env = _base_env(tmp_path)
        loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
        resolver = ConfigurationResolver(loaded_cfg, base_dir=REPO_ROOT, environ=env)
        with pytest.raises(ConfigurationError, match="not found"):
            resolver.resolve_environment("nonexistent-user")
        with pytest.raises(ConfigurationError, match="not found"):
            resolver.resolve_execution_profile("nonexistent-profile")

    def test_scenario_cannot_override_protected_environment_keys(self, tmp_path):
        env = _base_env(tmp_path)
        loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
        resolver = ConfigurationResolver(loaded_cfg, base_dir=REPO_ROOT, environ=env)
        builder = ExecutionPlanBuilder(resolver)

        bad_scn = tmp_path / "SCN-BAD.yaml"
        bad_scn.write_text(
            yaml.safe_dump(
                {
                    "scenario_id": "SCN-BAD",
                    "name": "Attempted override",
                    "configuration_version": "1",
                    "parameters": {"docker": "evil-container"},
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ConfigurationError, match="protected environment/security keys"):
            builder.build(
                load_scenario(bad_scn),
                run_id="run-1",
                host_output_directory=tmp_path / "data" / "experiments" / "SCN-BAD" / "run-1",
                seed=0,
                environment_ref=CONFIGS_DIR / "environments" / "user-b.yaml.example",
                execution_profile_ref=CONFIGS_DIR / "execution-profiles" / "docker-headless.yaml.example",
            )

    def test_gui_provider_mismatch_never_silently_downgrades(self, tmp_path):
        env = _base_env(tmp_path)
        loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
        resolver = ConfigurationResolver(loaded_cfg, base_dir=REPO_ROOT, environ=env)
        builder = ExecutionPlanBuilder(resolver)
        scn = load_scenario(CONFIGS_DIR / "scenarios" / "SCN-001.yaml")

        # user-b has gui.provider: none, but docker-x11 requires gui_mode: x11 -> must fail!
        with pytest.raises(ConfigurationError, match="never silently downgrading"):
            builder.build(
                scn,
                run_id="run-1",
                host_output_directory=tmp_path / "data" / "experiments" / "SCN-001" / "run-1",
                seed=0,
                environment_ref=CONFIGS_DIR / "environments" / "user-b.yaml.example",
                execution_profile_ref=CONFIGS_DIR / "execution-profiles" / "docker-x11.yaml.example",
            )

    def test_configuration_precedence_order(self, tmp_path):
        data_root = tmp_path / "data"
        env = {
            "EXPERIMENT_DATA_PATH": str(data_root),
            "V2V_DOCKER_DATA_PATH": "/workspace/data",
        }
        mgr_file = tmp_path / "manager.yaml"
        mgr_file.write_text(
            yaml.safe_dump(
                {
                    "config_version": 1,
                    "storage": {
                        "root": str(data_root),
                        "database": {"path": "database/experiments.sqlite"},
                        "experiments": {"path": "experiments"},
                        "logs": {
                            "manager": {"path": "logs/manager"},
                            "simulation": {"path": "logs/simulation"},
                            "sumo": {"path": "logs/sumo"},
                            "omnetpp": {"path": "logs/omnetpp"},
                            "veins": {"path": "logs/veins"},
                            "cacc": {"path": "logs/cacc"},
                            "communication": {"path": "logs/communication"},
                            "events": {"path": "logs/events"},
                        },
                        "telemetry": {"path": "telemetry"},
                        "analysis": {"path": "analysis"},
                        "verification": {"path": "verification"},
                        "manifests": {"path": "manifests"},
                        "integrity": {"path": "integrity"},
                        "archives": {"path": "archives"},
                        "backups": {"path": "backups"},
                        "temporary": {"path": "temporary"},
                    },
                    "execution": {
                        "backend": "local",
                        "timeout_s": 1000,
                        "environment": {"VAR_A": "from-global", "VAR_B": "from-global", "VAR_C": "from-global"},
                    },
                    "defaults": {"seed": 1, "parameters": {"p1": "from-default", "p2": "from-default"}},
                }
            ),
            encoding="utf-8",
        )
        env_file = tmp_path / "env.yaml"
        env_file.write_text(
            yaml.safe_dump(
                {
                    "id": "u1",
                    "schema_version": "1.0.0",
                    "backend": "local",
                    "shell": "/bin/bash",
                    "working_directory": str(tmp_path),
                    "environment": {"VAR_B": "from-env", "VAR_C": "from-env"},
                    "gui": {"provider": "none"},
                }
            ),
            encoding="utf-8",
        )
        prof_file = tmp_path / "prof.yaml"
        prof_file.write_text(
            yaml.safe_dump(
                {
                    "id": "p1",
                    "schema_version": "1.0.0",
                    "gui_mode": "none",
                    "timeout_s": 500,
                    "environment_overrides": {"VAR_C": "from-profile"},
                    "command": {"executable": "./sim", "arguments": ["--p1", "{param:p1}", "--p2", "{param:p2}"]},
                }
            ),
            encoding="utf-8",
        )
        scn_file = tmp_path / "SCN-P.yaml"
        scn_file.write_text(
            yaml.safe_dump(
                {
                    "scenario_id": "SCN-P",
                    "name": "Precedence Test",
                    "configuration_version": "1",
                    "parameters": {"p1": "from-scenario"},
                }
            ),
            encoding="utf-8",
        )
        loaded_cfg = load_app_config([mgr_file], environ=env)
        builder = ExecutionPlanBuilder(ConfigurationResolver(loaded_cfg, base_dir=tmp_path, environ=env))
        plan = builder.build(
            load_scenario(scn_file),
            run_id="run-prec",
            host_output_directory=data_root / "experiments" / "SCN-P" / "run-prec",
            seed=7,
            environment_ref=env_file,
            execution_profile_ref=prof_file,
            parameter_overrides={"p2": "from-cli"},
            run_overrides={"timeout_s": 120, "environment": {"VAR_RUN": "from-run"}},
        )
        assert plan.seed == 7
        assert plan.timeout_s == 120
        assert plan.environment["VAR_A"] == "from-global"
        assert plan.environment["VAR_B"] == "from-env"
        assert plan.environment["VAR_C"] == "from-profile"
        assert plan.environment["VAR_RUN"] == "from-run"
        assert plan.final_arguments == ("--p1", "from-scenario", "--p2", "from-cli")

    def test_secret_redaction_helpers(self):
        redacted = redact_environment({"SUMO_HOME": "/opt/sumo", "GITHUB_TOKEN": "ghp_12345"})
        assert redacted["SUMO_HOME"] == "/opt/sumo"
        assert redacted["GITHUB_TOKEN"] == REDACTED
        assert REDACTED in redact_text("export MY_SECRET_KEY=topsecret\necho ok")


class TestThreeSyntheticUsers:
    """Verify three completely different synthetic user environments produce independent plans
    for the same SCN-001 scenario without modifying any Python code."""

    def test_three_synthetic_users_resolve_independent_plans(self, tmp_path):
        data_root = tmp_path / "data"
        env = {"EXPERIMENT_DATA_PATH": str(data_root)}
        loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
        scn = load_scenario(CONFIGS_DIR / "scenarios" / "SCN-001.yaml")
        run_dir = data_root / "experiments" / "SCN-001" / "run-synth"

        user_specs = [
            (
                "synth-a",
                "sumo-project",
                "/workspace/sim-a",
                "/workspace/data",
                "x11",
                "host.docker.internal:0",
                None,
                None,
                "/opt/omnetpp-6.2.0",
                "./scripts/run.sh",
                ["--scenario", "{scenario_id}", "--seed", "{seed}", "--output-dir", "{output_dir}"],
            ),
            (
                "synth-b",
                "container-user-b",
                "/sim/work-b",
                "/sim/data",
                "none",
                None,
                None,
                None,
                "/usr/local/omnetpp-6.2.0",
                "./custom_runner_b.sh",
                ["-s", "{scenario_id}", "-r", "{seed}", "-o", "{output_dir}"],
            ),
            (
                "synth-c",
                "container-user-c",
                "/srv/v2v-c",
                "/srv/data",
                "novnc",
                ":1",
                "http://localhost:6080/vnc.html",
                6080,
                "/opt/tools/omnetpp-6.2.0",
                "./run_c.sh",
                ["--id", "{run_id}", "--out", "{output_dir}"],
            ),
        ]

        plans = {}
        for (
            uid,
            container,
            workdir,
            data_mount,
            gui_prov,
            display,
            novnc_url,
            novnc_port,
            omnet_path,
            exe,
            args,
        ) in user_specs:
            env_path = tmp_path / f"{uid}.yaml"
            env_path.write_text(
                yaml.safe_dump(
                    {
                        "id": uid,
                        "schema_version": "1.0.0",
                        "backend": "docker",
                        "shell": "/bin/bash",
                        "working_directory": workdir,
                        "docker": {
                            "executable": "docker",
                            "container": container,
                            "reuse_policy": "reuse_existing",
                            "lifecycle_policy": "external_managed",
                            "working_directory": workdir,
                            "path_mappings": [{"host": str(data_root), "container": data_mount}],
                        },
                        "installation_paths": {"omnetpp": omnet_path, "simulation_repo": workdir},
                        "environment": {"USER_TAG": uid, "OMNETPP_ROOT": "{install:omnetpp}"},
                        "gui": {
                            "provider": gui_prov,
                            "display": display,
                            "xquartz_required": gui_prov == "x11",
                            "novnc_url": novnc_url,
                            "novnc_port": novnc_port,
                        },
                        "init_steps": [
                            {
                                "description": f"Source OMNeT++ for {uid}",
                                "working_directory": "{install:omnetpp}",
                                "shell": "source ./setenv -q",
                                "once_per_session": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            prof_path = tmp_path / f"prof-{uid}.yaml"
            prof_path.write_text(
                yaml.safe_dump(
                    {
                        "id": f"prof-{uid}",
                        "schema_version": "1.0.0",
                        "gui_mode": gui_prov,
                        "working_directory": "{install:simulation_repo}",
                        "command": {"executable": exe, "arguments": args},
                    }
                ),
                encoding="utf-8",
            )
            builder = ExecutionPlanBuilder(ConfigurationResolver(loaded_cfg, base_dir=tmp_path, environ=env))
            plans[uid] = builder.build(
                scn,
                run_id=f"run-{uid}",
                host_output_directory=run_dir,
                seed=0,
                environment_ref=env_path,
                execution_profile_ref=prof_path,
            )

        assert plans["synth-a"].docker_container == "sumo-project"
        assert plans["synth-b"].docker_container == "container-user-b"
        assert plans["synth-c"].docker_container == "container-user-c"

        assert plans["synth-a"].gui_provider == "x11"
        assert plans["synth-a"].environment["DISPLAY"] == "host.docker.internal:0"
        assert plans["synth-b"].gui_provider == "none"
        assert "DISPLAY" not in plans["synth-b"].environment
        assert plans["synth-c"].gui_provider == "novnc"
        assert plans["synth-c"].gui_settings["novnc_port"] == 6080

        assert plans["synth-a"].final_executable == "./scripts/run.sh"
        assert plans["synth-b"].final_executable == "./custom_runner_b.sh"
        assert plans["synth-c"].final_executable == "./run_c.sh"
        assert plans["synth-a"].effective_working_directory == "/workspace/sim-a"
        assert plans["synth-b"].effective_working_directory == "/sim/work-b"
        assert plans["synth-c"].effective_working_directory == "/srv/v2v-c"

    def test_plexe_qtenv_profile_distinct_from_scn001(self, tmp_path):
        env = _base_env(tmp_path)
        loaded_cfg = load_app_config([CONFIGS_DIR / "manager.yaml"], environ=env)
        builder = ExecutionPlanBuilder(ConfigurationResolver(loaded_cfg, base_dir=REPO_ROOT, environ=env))
        scn = load_scenario(CONFIGS_DIR / "scenarios" / "SCN-001.yaml")
        plan = builder.build(
            scn,
            run_id="run-plexe",
            host_output_directory=tmp_path / "data" / "experiments" / "SCN-001" / "run-plexe",
            seed=0,
            environment_ref=CONFIGS_DIR / "environments" / "user-a.yaml.example",
            execution_profile_ref=CONFIGS_DIR / "execution-profiles" / "plexe-qtenv.yaml.example",
        )
        assert plan.effective_working_directory == "/opt/plexe-3.2/examples/platooning"
        assert plan.final_executable == "./run"
        assert plan.final_arguments == ("-v", "-u", "Qtenv", "-f", "omnetpp.ini", "-c", "Platooning", "-r", "0")
        assert plan.gui_provider == "x11"
        assert plan.environment["DISPLAY"] == "host.docker.internal:0"

    def test_cli_dry_run_outputs_resolved_plan_without_creating_run_dir(self, tmp_path, monkeypatch, capsys):
        data_root = tmp_path / "data"
        monkeypatch.setenv("EXPERIMENT_DATA_PATH", str(data_root))
        monkeypatch.setenv("V2V_DOCKER_CONTAINER", "sumo-project")
        monkeypatch.setenv("V2V_DOCKER_DATA_PATH", "/workspace/data")
        rc = main(
            [
                "--config",
                str(CONFIGS_DIR / "manager.yaml"),
                "run",
                str(CONFIGS_DIR / "scenarios" / "SCN-001.yaml"),
                "--environment",
                str(CONFIGS_DIR / "environments" / "user-a.yaml.example"),
                "--profile",
                str(CONFIGS_DIR / "execution-profiles" / "docker-headless.yaml.example"),
                "--seed",
                "0",
                "--dry-run",
            ]
        )
        assert rc == 0
        output = json.loads(capsys.readouterr().out)
        assert output["scenario_id"] == "SCN-001"
        assert output["environment_id"] == "user-a"
        assert output["execution_profile_id"] == "docker-headless"
        assert output["docker_container"] == "sumo-project"
        assert output["final_executable"] == "./scripts/run.sh"
        assert not (data_root / "experiments").exists()


class TestAuthoritativeUserAConfig:
    """Verify centralized machine-specific config in configs/environments/user-a.yaml."""

    def test_user_a_loads_and_dry_runs_without_any_manual_exports(self, monkeypatch, capsys):
        user_a_path = CONFIGS_DIR / "environments" / "user-a.yaml"
        profile_path = CONFIGS_DIR / "execution-profiles" / "docker-headless.yaml"
        if not user_a_path.is_file() or not profile_path.is_file():
            pytest.skip("local user-a.yaml or docker-headless.yaml not present")

        # Explicitly clear all machine-specific environment variables.
        for var in (
            "EXPERIMENT_DATA_PATH",
            "V2V_SIMULATION_REPOSITORY",
            "V2V_DOCKER_CONTAINER",
            "V2V_DOCKER_DATA_PATH",
            "V2V_DOCKER_SIMULATION_PATH",
            "V2V_EM_ENVIRONMENT",
        ):
            monkeypatch.delenv(var, raising=False)

        rc = main(
            [
                "run",
                str(CONFIGS_DIR / "scenarios" / "SCN-001.yaml"),
                "--environment",
                str(user_a_path),
                "--profile",
                str(profile_path),
                "--seed",
                "0",
                "--dry-run",
            ]
        )
        assert rc == 0
        plan = json.loads(capsys.readouterr().out)
        run_id = plan["run_id"]

        assert plan["backend"] == "docker"
        assert plan["docker_container"] == "sumo-project"
        assert plan["docker_image"] == "ubuntu:24.04"
        assert plan["gui_provider"] == "none"
        assert plan["host_storage_root"] == "/Users/beyzaparmak/V2V-Project/experiment-data"
        assert plan["container_storage_root"] == "/workspace/experiment-data"
        assert plan["host_simulation_repository"] == "/Users/beyzaparmak/Desktop/codes/v2v-platooning-simulation"
        assert plan["effective_working_directory"] == "/tmp/v2v-platooning-simulation"
        assert plan["host_output_directory"] == f"/Users/beyzaparmak/V2V-Project/experiment-data/experiments/SCN-001/{run_id}"
        assert plan["output_directory"] == f"/workspace/experiment-data/experiments/SCN-001/{run_id}/simulation"
        assert plan["final_executable"] == "./scripts/run.sh"
        assert plan["execution_request_path"] == f"/workspace/experiment-data/experiments/SCN-001/{run_id}/execution_request.json"
        assert plan["final_arguments"] == [
            "--request",
            f"/workspace/experiment-data/experiments/SCN-001/{run_id}/execution_request.json",
        ]
        assert plan["execution_request"]["contract_id"] == "MSC-IC-001"
        assert plan["execution_request"]["run_id"] == run_id
        assert plan["execution_request"]["simulation"]["config_name"] == "BaselineCACC"

        # Runner validation happens strictly ONCE and in /tmp/v2v-platooning-simulation.
        runner_checks = [
            v for v in plan["validation_commands"] if v.get("argv") == ["test", "-x", "./scripts/run.sh"]
        ]
        assert len(runner_checks) == 1
        assert runner_checks[0]["working_directory"] == "/tmp/v2v-platooning-simulation"

        # OMNeT++ initialization happens strictly ONCE in the generated shell script.
        assert plan["rendered_session_script"].count("source ./setenv -q") == 1
        assert "__omnetpp_root_dir" in plan["rendered_session_script"]

    def test_path_mapper_bidirectional_translation_and_profile_isolation(self):
        user_a_path = CONFIGS_DIR / "environments" / "user-a.yaml"
        if not user_a_path.is_file():
            pytest.skip("local user-a.yaml not present")
        env_profile = load_environment_profile(
            user_a_path,
            environ={},
            schema_path=SCHEMAS_DIR / "environment.schema.json",
        )
        mapper = env_profile.path_mapper()
        host_sim = Path("/Users/beyzaparmak/V2V-Project/experiment-data/experiments/SCN-001/run-1/simulation")
        container_sim = mapper.host_to_container(host_sim)
        assert str(container_sim) == "/workspace/experiment-data/experiments/SCN-001/run-1/simulation"
        assert mapper.container_to_host(container_sim) == host_sim

    def test_no_obsolete_config_directory_references_in_tracked_files(self):
        obsolete = ("configs/local/", "configs/environment/")
        roots = [REPO_ROOT / "src", REPO_ROOT / "configs", REPO_ROOT / "docs"]
        offenders: list[str] = []
        for root in roots:
            for path in root.rglob("*"):
                if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".sqlite"}:
                    continue
                if path.name == ".DS_Store":
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for needle in obsolete:
                    if needle in text:
                        offenders.append(f"{path.relative_to(REPO_ROOT)}:{needle}")
        assert offenders == []
