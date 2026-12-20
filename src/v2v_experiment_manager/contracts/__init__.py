"""Versioned JSON Schema (Draft 2020-12) contracts.

Kept import-light: ``contracts.version`` is imported by the domain models; the jsonschema
machinery lives in ``contracts.registry``.
"""

from v2v_experiment_manager.contracts.version import CONTRACT_VERSION

__all__ = ["CONTRACT_VERSION"]
