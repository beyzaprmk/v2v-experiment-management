import hashlib
import json
from importlib import resources

import pytest
from jsonschema import Draft202012Validator

from tests_support import sample_manifest
from v2v_experiment_manager.contracts import registry
from v2v_experiment_manager.contracts.version import CONTRACT_MAJOR, CONTRACT_VERSION
from v2v_experiment_manager.domain.models import RunResult, RunSpec
from v2v_experiment_manager.errors import ContractError
from v2v_experiment_manager.eventlog.models import SimulationEvent
from v2v_experiment_manager.manifest.models import RunManifest

MODEL_FOR_CONTRACT = {
    "run_request": RunSpec,
    "run_result": RunResult,
    "run_manifest": RunManifest,
    "simulation_event": SimulationEvent,
}


def schema_dir():
    return resources.files("v2v_experiment_manager.contracts") / "schemas" / f"v{CONTRACT_MAJOR}"


def test_schema_directory_contains_exactly_the_registered_contracts():
    names = sorted(p.name.removesuffix(".schema.json") for p in schema_dir().iterdir() if p.name.endswith(".schema.json"))
    assert names == sorted(registry.CONTRACT_NAMES)


@pytest.mark.parametrize("name", registry.CONTRACT_NAMES)
def test_schema_is_valid_draft_2020_12_and_versioned(name):
    schema = registry.load_schema(name)
    Draft202012Validator.check_schema(schema)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == f"urn:v2v-experiment-management:contracts:{CONTRACT_VERSION}:{name}"
    assert schema["x-contract-version"] == CONTRACT_VERSION
    assert schema["description"] and schema["required"]
    if "contract_version" in schema["properties"]:
        assert schema["properties"]["contract_version"] == {"const": CONTRACT_VERSION} or \
            schema["properties"]["contract_version"]["const"] == CONTRACT_VERSION


def test_schema_ids_are_unique():
    ids = [registry.load_schema(n)["$id"] for n in registry.CONTRACT_NAMES]
    assert len(set(ids)) == len(ids)


def test_schema_hashes_are_sha256_of_raw_bytes():
    hashes = registry.schema_sha256()
    for name, digest in hashes.items():
        raw = (schema_dir() / f"{name}.schema.json").read_bytes()
        assert digest == hashlib.sha256(raw).hexdigest()
    assert hashes == registry.schema_sha256()  # stable


@pytest.mark.parametrize("name, model", MODEL_FOR_CONTRACT.items())
def test_model_fields_match_schema_properties(name, model):
    schema = registry.load_schema(name)
    assert set(model.model_fields) == set(schema["properties"])
    required_in_model = {f for f, info in model.model_fields.items() if info.is_required()}
    assert required_in_model <= set(schema["required"])


def test_only_manager_produced_contracts_are_registered():
    # Simulation measurement contracts are deliberately absent until agreed with the simulation
    # repository (docs/architecture/contract_status.md).
    assert set(registry.CONTRACT_NAMES) == {"run_request", "run_result", "run_manifest", "simulation_event"}


def test_manifest_dump_validates_and_references_other_contracts(tmp_path):
    document = sample_manifest(tmp_path).model_dump(mode="json")
    registry.validate("run_manifest", document)
    registry.validate("run_request", document["request"])
    document["request"]["argv"] = "not a list"
    errors = registry.iter_errors("run_manifest", document)
    assert any(e.startswith("request/argv") for e in errors)


def test_event_dump_validates():
    event = SimulationEvent(run_id="run-1", simulation_time=1.5, component="manager", event_type="run.started")
    registry.validate("simulation_event", event.model_dump(mode="json"))


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.update(started_at="2026-01-01T00:00:00+02:00"),  # not UTC 'Z'
        lambda d: d.update(started_at="2026-01-01 00:00:00Z"),
        lambda d: d.update(status="timed_out"),  # timed_out flag false
        lambda d: d.update(return_code=1),  # completed with non-zero code
        lambda d: d.update(extra=1),
        lambda d: d.pop("duration_s"),
    ],
)
def test_run_result_schema_rejects_invalid_documents(tmp_path, mutation):
    document = sample_manifest(tmp_path, finished=True).model_dump(mode="json")["result"]
    registry.validate("run_result", document)
    mutation(document)
    with pytest.raises(ContractError):
        registry.validate("run_result", document)


def test_event_schema_requires_a_timestamp():
    document = {"event_id": "e1", "run_id": "run-1", "component": "c", "event_type": "x", "severity": "info"}
    assert registry.iter_errors("simulation_event", document)
    assert not registry.iter_errors("simulation_event", {**document, "simulation_time": 0.0})
    assert registry.iter_errors("simulation_event", {**document, "simulation_time": None, "wall_time": None})


def test_unknown_contract():
    with pytest.raises(ContractError, match="unknown contract"):
        registry.load_schema("nope")


def test_schemas_are_strict_json():
    for name in registry.CONTRACT_NAMES:
        json.loads((schema_dir() / f"{name}.schema.json").read_text(), parse_constant=lambda c: pytest.fail(c))
