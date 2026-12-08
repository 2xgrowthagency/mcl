"""QML (Quick Meeting Lookup) — public package alias backed by `mcf`."""

from mcf import COMPATIBLE_SCHEMA_VERSIONS, SCHEMA_VERSION, SPEC_PATH, __version__
from mcf.builder import build_corpus
from mcf.schema import validate_output_contract
from mcf.search import CorpusIndex, LocalOnlyViolationError, assert_loopback_url

__all__ = [
    "COMPATIBLE_SCHEMA_VERSIONS",
    "SCHEMA_VERSION",
    "SPEC_PATH",
    "__version__",
    "build_corpus",
    "validate_output_contract",
    "CorpusIndex",
    "LocalOnlyViolationError",
    "assert_loopback_url",
]
