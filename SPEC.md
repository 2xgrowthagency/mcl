# QML (Quick Meeting Lookup) Specification Index

Current versioned specification:
- **Human-readable spec:** [`specs/qml-v1.md`](specs/qml-v1.md) (`qml-v1`)
- **Machine-readable contract:** [`specs/qml-v1.schema.json`](specs/qml-v1.schema.json)

## Version History

| Schema Version | Status | Spec | Machine Schema | CLI |
|---|---|---|---|---|
| `qml-v1` | Current (standardised) | [`specs/qml-v1.md`](specs/qml-v1.md) | [`specs/qml-v1.schema.json`](specs/qml-v1.schema.json) | `qml` (alias: `mcf`) |
| `mcf-v1` | Legacy (read-compatible) | Superseded by `qml-v1` | — | `mcf` |

## Contract Validation

Every built `agent/` directory (`INDEX.md`, `cards/`, `chunks/`, `index.sqlite`, `manifest.json`) can be verified locally against `specs/qml-v1.schema.json`:

```bash
./bin/qml --root <corpus-root> validate --out agent
```

See [`specs/qml-v1.md`](specs/qml-v1.md) for the full normative specification.
