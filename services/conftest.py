"""Loaded by pytest before tests/conftest.py. The existing suites test every module, so the test default is the
whole product switched on (core.release "all", payments activated). Tests of the launch manifest set
AGORA_FEATURES_ENABLED=launch themselves (tests/release/), and any folder can be run against the launch manifest
with `AGORA_FEATURES_ENABLED=launch pytest tests/<folder>` (docs/RELEASE.md)."""
import os

os.environ.setdefault("AGORA_FEATURES_ENABLED", "all")
os.environ.setdefault("AGORA_PAYMENTS_ACTIVATED", "1")
