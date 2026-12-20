"""The single source of truth for the contract version.

Bump this (and add ``schemas/v<MAJOR>/`` for breaking changes) whenever any schema in
``schemas/`` changes. ``tests/test_contracts.py`` checks that every schema declares it.
"""

CONTRACT_VERSION = "1.1.0"
CONTRACT_MAJOR = CONTRACT_VERSION.split(".", 1)[0]
