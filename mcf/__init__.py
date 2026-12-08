"""QML (Quick Meeting Lookup) — deterministic local meeting layer, CLI, and evals.

Formerly named `mcf` (meeting-corpus-format); `mcf` remains supported as an alias.
"""

__version__ = "0.2.0"
SCHEMA_VERSION = "qml-v1"
SPEC_PATH = "specs/qml-v1.schema.json"
COMPATIBLE_SCHEMA_VERSIONS = frozenset({"qml-v1", "mcf-v1"})
