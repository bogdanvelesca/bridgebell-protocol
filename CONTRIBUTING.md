# Contributing to BridgeBell Protocol & Adapters

Contributions, bug reports, adapter improvements, and protocol reviews are welcome!

## Principles

1. **Zero operator servers & zero telemetry**: Never add analytics, crash SDKs, or remote services that receive user data.
2. **Preserve cryptographic boundaries**: Every phone-to-Mac action must remain signed, nonce-checked, and audit-logged. Ordinary question answers never grant tool permissions.
3. **Verify before opening a PR**: Validate JSON schemas and Python adapter syntax locally.

```sh
python3 -m py_compile adapters/*.py
python3 -c 'import glob, json; [json.load(open(p)) for p in sorted(glob.glob("helm-format/*.schema.json"))]'
```

## Pull requests

* Keep PRs focused on one coherent change.
* Never commit personal paths, Apple Team IDs, signing identities, or local tokens.
