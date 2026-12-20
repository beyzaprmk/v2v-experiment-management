import json

import pytest
from pydantic import ValidationError

from tests_support import sample_manifest
from v2v_experiment_manager.domain.enums import RunStatus
from v2v_experiment_manager.errors import ContractError, StorageError
from v2v_experiment_manager.manifest.models import RunManifest
from v2v_experiment_manager.manifest.writer import read_manifest, replace_manifest, write_initial_manifest


def test_initial_write_then_atomic_replace_roundtrip(tmp_path):
    path = tmp_path / "run_manifest.json"
    initial = sample_manifest(tmp_path)
    write_initial_manifest(path, initial)
    assert read_manifest(path) == initial

    with pytest.raises(StorageError, match="refusing to overwrite"):
        write_initial_manifest(path, initial)

    final = sample_manifest(tmp_path, finished=True)
    replace_manifest(path, final)
    loaded = read_manifest(path)
    assert loaded == final and loaded.status is RunStatus.COMPLETED
    assert sorted(p.name for p in tmp_path.iterdir()) == ["run_manifest.json"]  # no temp files left


def test_replace_requires_existing_manifest(tmp_path):
    with pytest.raises(ContractError, match="does not exist"):
        replace_manifest(tmp_path / "run_manifest.json", sample_manifest(tmp_path))


def test_status_and_result_must_agree(tmp_path):
    fields = {name: getattr(sample_manifest(tmp_path), name) for name in RunManifest.model_fields}
    with pytest.raises(ValidationError, match="result is required exactly when"):
        RunManifest(**{**fields, "status": RunStatus.COMPLETED})
    finished = sample_manifest(tmp_path, finished=True)
    with pytest.raises(ValidationError, match="result status"):
        RunManifest(**{**{n: getattr(finished, n) for n in RunManifest.model_fields}, "status": RunStatus.FAILED})


def test_request_identity_must_match(tmp_path):
    fields = {name: getattr(sample_manifest(tmp_path), name) for name in RunManifest.model_fields}
    with pytest.raises(ValidationError, match="request run_id/scenario_id/seed"):
        RunManifest(**{**fields, "seed": 8})


def test_reading_a_tampered_manifest_fails(tmp_path):
    path = tmp_path / "run_manifest.json"
    write_initial_manifest(path, sample_manifest(tmp_path))
    document = json.loads(path.read_text())
    document["status"] = "exploded"
    path.write_text(json.dumps(document))
    with pytest.raises(ContractError, match="status"):
        read_manifest(path)
    path.write_text("{not json")
    with pytest.raises(ContractError, match="not valid JSON"):
        read_manifest(path)


def test_manifest_contains_no_secret_environment(tmp_path):
    text = json.dumps(sample_manifest(tmp_path).model_dump(mode="json"))
    assert "environment_variables" not in text  # only the allowlisted request.environment is stored
