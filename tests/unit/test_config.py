from pathlib import Path

import pytest

from conftest import base_config
from v2v_experiment_manager.config.loader import load_app_config
from v2v_experiment_manager.domain.enums import BackendName
from v2v_experiment_manager.errors import ConfigurationError
from v2v_experiment_manager.storage.layout import StorageLayout


def test_valid_config_resolves_storage_paths(write_config, tmp_path):
    loaded = load_app_config([write_config()], environ={})
    layout = StorageLayout.from_config(loaded.config.storage)
    assert layout.database_path == tmp_path / "data" / "database" / "experiments.sqlite"
    assert layout.backups_dir == tmp_path / "data" / "backups"
    assert loaded.config.execution.backend is BackendName.LOCAL
    assert len(loaded.sources) == 1 and len(loaded.effective_sha256) == 64


def test_repository_manager_yaml_is_valid_with_env(tmp_path):
    repo_config = Path(__file__).resolve().parents[2] / "configs" / "manager.yaml"
    loaded = load_app_config([repo_config], environ={"EXPERIMENT_DATA_PATH": str(tmp_path)})
    assert loaded.config.storage.root == tmp_path
    assert loaded.config.simulation.repository_path is None  # ${V2V_SIMULATION_REPOSITORY:-} -> unset
    assert loaded.config.execution.command is None
    assert loaded.config.provenance.expected_versions["sumo"] == "1.22.0"


def test_repository_docker_overlay_requires_its_variables(tmp_path):
    configs = Path(__file__).resolve().parents[2] / "configs"
    with pytest.raises(ConfigurationError, match="V2V_DOCKER_CONTAINER is not set"):
        load_app_config([configs / "manager.yaml", configs / "environment" / "docker.yaml"],
                        environ={"EXPERIMENT_DATA_PATH": str(tmp_path)})
    env = {
        "EXPERIMENT_DATA_PATH": str(tmp_path / "data"),
        "V2V_SIMULATION_REPOSITORY": str(tmp_path / "sim"),
        "V2V_DOCKER_CONTAINER": "any-container",
        "V2V_DOCKER_DATA_PATH": "/data",
        "V2V_DOCKER_SIMULATION_PATH": "/sim",
    }
    loaded = load_app_config([configs / "manager.yaml", configs / "environment" / "docker.yaml"], environ=env)
    assert loaded.config.execution.backend is BackendName.DOCKER
    assert loaded.config.execution.docker.container == "any-container"


def test_missing_file(tmp_path):
    with pytest.raises(ConfigurationError, match="configuration file not found"):
        load_app_config([tmp_path / "absent.yaml"], environ={})


def test_invalid_yaml_reports_location(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("storage:\n  root: [unclosed\n")
    with pytest.raises(ConfigurationError, match=r"invalid YAML in .*line \d+, column \d+"):
        load_app_config([path], environ={})


@pytest.mark.parametrize("content, message", [("", "is empty"), ("- a\n- b\n", "must be a mapping")])
def test_empty_or_non_mapping(tmp_path, content, message):
    path = tmp_path / "c.yaml"
    path.write_text(content)
    with pytest.raises(ConfigurationError, match=message):
        load_app_config([path], environ={})


def test_missing_required_section(write_config, tmp_path):
    document = base_config(tmp_path / "data")
    del document["execution"]
    with pytest.raises(ConfigurationError, match=r"execution: Field required"):
        load_app_config([write_config(document)], environ={})


def test_unknown_key_rejected(write_config, tmp_path):
    document = base_config(tmp_path / "data", execution={"timeuot_s": 5})
    with pytest.raises(ConfigurationError, match=r"execution.timeuot_s: Extra inputs are not permitted"):
        load_app_config([write_config(document)], environ={})


def test_unset_environment_variable_and_default(write_config, tmp_path):
    document = base_config(tmp_path / "data")
    document["storage"]["root"] = "${DATA_ROOT}"
    path = write_config(document)
    with pytest.raises(ConfigurationError, match="storage.root: environment variable DATA_ROOT is not set"):
        load_app_config([path], environ={})
    document["storage"]["root"] = "${DATA_ROOT:-" + str(tmp_path / "fallback") + "}"
    loaded = load_app_config([write_config(document)], environ={})
    assert loaded.config.storage.root == tmp_path / "fallback"


@pytest.mark.parametrize(
    "mutation, message",
    [
        (lambda d: d["storage"].update(root="relative/path"), "storage.root must be an absolute path"),
        (lambda d: d["storage"]["backups"].update(path="../outside"), "may not contain '..'"),
        (lambda d: d["execution"].update(backend="kubernetes"), "execution.backend: Input should be 'local' or 'docker'"),
        (lambda d: d["execution"].update(timeout_s=0), "execution.timeout_s: Input should be greater than 0"),
        (lambda d: d["execution"].update(timeout_s="soon"), "execution.timeout_s: Input should be a valid number"),
        (lambda d: d["execution"].update(backend="docker"), "execution.docker is not configured"),
        (lambda d: d["execution"].update(environment_allowlist=["GITHUB_TOKEN"]), "looks like a secret"),
        (lambda d: d["execution"].update(command=["sim", "{seeed}"]), "unknown placeholder"),
        (lambda d: d["simulation"].update(repository_path="sim"), "repository_path must be absolute"),
        (lambda d: d.update(defaults={"seed": -1}), "defaults.seed: Input should be greater than or equal to 0"),
    ],
)
def test_invalid_values(write_config, tmp_path, mutation, message):
    document = base_config(tmp_path / "data", simulation={})
    mutation(document)
    with pytest.raises(ConfigurationError, match=message):
        load_app_config([write_config(document)], environ={})


def test_overlay_merges_key_by_key(write_config, tmp_path):
    base = write_config(base_config(tmp_path / "data"), name="base.yaml")
    overlay = write_config({"execution": {"timeout_s": 99}}, name="overlay.yaml")
    loaded = load_app_config([base, overlay], environ={})
    assert loaded.config.execution.timeout_s == 99
    assert loaded.config.execution.backend is BackendName.LOCAL  # kept from base
    assert [s.path.name for s in loaded.sources] == ["base.yaml", "overlay.yaml"]


def test_storage_inside_repository_is_rejected(write_config, tmp_path):
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    path = write_config(base_config(repo / "data"))
    with pytest.raises(ConfigurationError, match="must be stored outside Git repositories"):
        load_app_config([path], environ={}, forbidden_storage_parent=repo)
    document = base_config(tmp_path / "outside")
    document["storage"]["archives"] = {"path": str(repo / "archives")}  # absolute sub-path inside the repo
    with pytest.raises(ConfigurationError, match=r"storage.archives .* is inside the repository"):
        load_app_config([write_config(document)], environ={}, forbidden_storage_parent=repo)


def test_effective_hash_is_independent_of_environment_values(write_config, tmp_path):
    document = base_config(tmp_path / "data")
    document["storage"]["root"] = "${ROOT}"
    path = write_config(document)
    a = load_app_config([path], environ={"ROOT": str(tmp_path / "a")})
    b = load_app_config([path], environ={"ROOT": str(tmp_path / "b")})
    assert a.effective_sha256 == b.effective_sha256
    assert a.config.storage.root != b.config.storage.root
