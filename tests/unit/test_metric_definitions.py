import pytest
import yaml

from v2v_experiment_manager.errors import ConfigurationError
from v2v_experiment_manager.metrics.definitions import load_metric_catalog

DEFINITION = {
    "metric_id": "pdr",
    "name": "Packet delivery ratio",
    "description": "d",
    "unit": "1",
    "status": "draft",
    "inputs": ["network_measurement.message_id"],
    "calculation_method": "c",
    "aggregation_window": "w",
    "validity_conditions": ["v"],
    "missing_data_behavior": "m",
}


def write(tmp_path, metrics, version="0.1.0"):
    path = tmp_path / "defs.yaml"
    path.write_text(yaml.safe_dump({"definitions_version": version, "metrics": metrics}))
    return path


def test_shipped_catalog_is_valid_and_defines_nothing_computable():
    catalog = load_metric_catalog()
    assert all(not m.computable for m in catalog.metrics)


def test_inputs_must_resolve_to_an_agreed_measurement_contract(tmp_path):
    # No measurement contract is agreed yet, so any input reference is rejected.
    with pytest.raises(ConfigurationError, match="is not a field of a measurement contract"):
        load_metric_catalog(write(tmp_path, [DEFINITION]))


@pytest.mark.parametrize(
    "metrics, version, message",
    [
        ([{**DEFINITION, "status": "approved", "open_questions": ["?"]}], "0.1.0", "approved but still has open questions"),
        ([{**DEFINITION, "missing_data_behavior": ""}], "0.1.0", "missing_data_behavior"),
        ([{**DEFINITION, "unit": None}], "0.1.0", "unit"),
        ([], "one", "definitions_version"),
    ],
)
def test_incomplete_definitions_rejected(tmp_path, metrics, version, message):
    with pytest.raises(ConfigurationError, match=message):
        load_metric_catalog(write(tmp_path, metrics, version))
