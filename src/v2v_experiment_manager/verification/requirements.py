"""Loading requirement and verification-test definitions from YAML."""

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from v2v_experiment_manager.config.loader import read_yaml_mapping
from v2v_experiment_manager.errors import ConfigurationError
from v2v_experiment_manager.verification.models import Requirement, VerificationTest


class _CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirements: tuple[Requirement, ...]
    verification_tests: tuple[VerificationTest, ...] = ()


@dataclass(frozen=True)
class VerificationCatalog:
    requirements: tuple[Requirement, ...]
    tests: tuple[VerificationTest, ...]


def load_verification_catalog(path: Path) -> VerificationCatalog:
    try:
        data = _CatalogFile.model_validate(read_yaml_mapping(path))
    except ValidationError as exc:
        raise ConfigurationError(f"invalid verification catalog {path}: {exc}") from None
    requirement_ids = [r.requirement_id for r in data.requirements]
    test_ids = [t.test_id for t in data.verification_tests]
    for label, ids in (("requirement", requirement_ids), ("test", test_ids)):
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ConfigurationError(f"{path}: duplicate {label} ids: {duplicates}")
    known = set(requirement_ids)
    for test in data.verification_tests:
        unknown = sorted(set(test.requirement_ids) - known)
        if unknown:
            raise ConfigurationError(f"{path}: test {test.test_id} references unknown requirements {unknown}")
    return VerificationCatalog(requirements=data.requirements, tests=data.verification_tests)
