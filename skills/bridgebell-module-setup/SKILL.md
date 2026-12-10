---
name: bridgebell-module-setup
description: Add any custom telemetry, subscription quota, or credit balance module card to BridgeBell's iPhone Modules screen by writing a local collector that outputs `~/.bridgebell/modules/<id>.json` (`bridgebell.module.v1`). Use when the user asks to "add a BridgeBell module", "show ElevenLabs / Meshy / Stripe / Cloudflare / OpenAI usage in BridgeBell", or invokes `/bridgebell-module-setup`.
---

# BridgeBell Module Setup (`bridgebell.module.v1`)

BridgeBell renders custom plug-in cards natively on iPhone from any valid JSON file in `~/.bridgebell/modules/*.json` on any paired Mac. **API keys never leave the Mac** — only the rendered numbers, meters, stats, and labels are E2E-encrypted and synced.

## Schema (`bridgebell.module.v1`)

Write atomically (`*.tmp` -> `rename`, mode `0600`) to `~/.bridgebell/modules/<id>.json`:

```json
{
  "schema": "bridgebell.module.v1",
  "id": "elevenlabs",
  "title": "ElevenLabs",
  "subtitle": "Creator Plan · Voice & Music",
  "icon": "waveform",
  "accent": "teal",
  "category": "usage",
  "order": 10,
  "updatedAt": "2026-12-10T14:00:00Z",
  "staleAfterSeconds": 3600,
  "badge": { "label": "Active", "tone": "good" },
  "meters": [
    { "id": "chars", "label": "Monthly characters", "used": 42100, "limit": 100000, "unit": "chars", "resetsAt": "2027-01-01T00:00:00Z" }
  ],
  "stats": [
    { "id": "remaining", "label": "Remaining", "value": "57,900", "detail": "chars left" }
  ],
  "rows": [
    { "label": "Tier", "value": "Creator" }
  ]
}
```

### Limits & Rules
- `id`: lowercase slug `^[a-z0-9][a-z0-9._-]{0,47}$`
- `accent`: `signal | teal | blue | purple | green | orange | red | gray`
- `badge.tone`: `good | warn | bad | neutral`
- `meters` (up to 6): `percent` is auto-computed from `used / limit` if omitted; `status` (`ok | warn | critical`) auto-derives from `percent` (`>= 90` critical, `>= 75` warn).
- `stats` (up to 4), `rows` (up to 8), max file size `16 KiB`.
- Never write API keys, tokens, or credentials into the JSON file. Read secrets from macOS Keychain (`security find-generic-password -s <service> -w`) or environment variables inside the local collector script.

## Procedure
1. Identify the service's read-only balance/quota/usage API (or local state file) and where its API key is stored locally.
2. Add or reuse a collector script (see `adapters/bridgebell_modules.py` for built-in ElevenLabs, Meshy, and Studio Quota Router collectors).
3. Run the collector once and verify the output file exists at `~/.bridgebell/modules/<id>.json` and contains zero secrets.
4. Optionally install a lightweight `LaunchAgent` (`StartInterval: 900` — every 15 minutes) so the module refreshes automatically in the background.
5. BridgeBell on Mac detects the file within 30 seconds and E2E-syncs it to iPhone automatically.
