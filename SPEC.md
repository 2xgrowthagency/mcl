# MCL (Meeting Corpus Lookup) Specification Index

Current versioned specification:
- **Human-readable spec:** [`specs/mcl-v1.md`](specs/mcl-v1.md) (`mcl-v1`)
- **Machine-readable contract:** [`specs/mcl-v1.schema.json`](specs/mcl-v1.schema.json)

## Version History

| Schema Version | Status | Spec | Machine Schema | CLI |
|---|---|---|---|---|
| `mcl-v1` | Current (standardised) | [`specs/mcl-v1.md`](specs/mcl-v1.md) | [`specs/mcl-v1.schema.json`](specs/mcl-v1.schema.json) | `mcl` |

## Contract Validation

Every built `agent/` directory (`INDEX.md`, `cards/`, `chunks/`, `index.sqlite`, `manifest.json`) can be verified locally against `specs/mcl-v1.schema.json`:

```bash
./bin/mcl --root <corpus-root> validate --out agent
```

See [`specs/mcl-v1.md`](specs/mcl-v1.md) for the full normative specification.
