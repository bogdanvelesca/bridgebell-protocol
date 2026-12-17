# The BridgeBell Open Protocol (v1)

BridgeBell is an open, end-to-end encrypted protocol for connecting coding agents and terminals on a Mac to a phone companion — without trusting any operator server with your code, prompts, or replies.

Any client, agent adapter, relay, or companion app can implement these specifications:

| Specification | Purpose |
| --- | --- |
| [SECURITY-AND-PAIRING.md](SECURITY-AND-PAIRING.md) | P-256 QR pairing, routine vs. biometric keys, signed actions, sealed records, keyrings, and multi-Mac introductions. |
| [LIVE-PROTOCOL.md](LIVE-PROTOCOL.md) | SIGMA-style P-256 live handshake (`HELM-LIVE-HELLO-v1` / `HELM-LIVE-ACCEPT-v1`), forward-secret AES-GCM framing, LZFSE screen compression, `LiveEndpoints`, and the `wss://` E2E relay wire protocol. |
| [helm-format/SPEC.md](helm-format/SPEC.md) | The `.helm/` project status folder (`status.json`, `board.json`, and `config.json`) for agent status, milestones, custom question types, and phone cards. |
| [helm-format/PROGRESS-SETUP.md](helm-format/PROGRESS-SETUP.md) | Plug-and-play Progress setup for any repo (`ROADMAP.md`, `TODO.md`, Spec Kit, GitHub Issues), installable agent skills, and git-truth drift detection. |
| [helm-format/status.schema.json](helm-format/status.schema.json) | JSON Schema for `.helm/status.json`. |
| [helm-format/board.schema.json](helm-format/board.schema.json) | JSON Schema for `.helm/board.json`. |
| [helm-format/config.schema.json](helm-format/config.schema.json) | JSON Schema for `.helm/config.json`. |
| [adapters/README.md](adapters/README.md) | Dependency-free Python 3 SDK (`bridgebell_client.py`), universal Progress adapter (`bridgebell_progress.py`), and optional Claude Code / Codex hook adapters. |
| [skills/](skills/) | Installable agent skills (`/bridgebell-progress-setup` and `/bridgebell-progress-sync`) for Claude Code, Antigravity, and Codex. |

## Quickstart: Install BridgeBell & Link Any AI Agent (60 seconds)

1. **Install the apps:** [BridgeBell on the iOS App Store](https://apps.apple.com/app/bridgebell/id6842652005) + signed, Apple-notarized Mac app:
   ```sh
   brew install --cask bogdanvelesca/tap/bridgebell
   ```
   *(Or grab the latest DMG from [Releases](https://github.com/bogdanvelesca/bridgebell-protocol/releases/latest) / [bridgebell.app](https://bridgebell.app/).)*
2. **Link your coding agent:** Open **BridgeBell → Setup Assistant** for 1-click deterministic linking (**Claude Code**, **Codex CLI**, **Gemini CLI**, **Antigravity**, **Cursor**) — or paste this prompt into **any** AI agent / custom MCP harness:
   ```text
   Connect this Mac to BridgeBell so you can send me questions, checklists, and notifications on my iPhone.
   1. Run /Applications/BridgeBell.app/Contents/MacOS/voicenotify status to confirm BridgeBell is running.
   2. Detect which AI coding tool I use (Claude Code, Codex CLI, Gemini CLI, Antigravity, Cursor, Windsurf, VS Code, or .mcp.json).
   3. Back up the config file (.bak) and merge MCP server "bridgebell": { "command": "/Applications/BridgeBell.app/Contents/MacOS/voicenotify", "args": ["mcp"] } without altering existing servers or hooks.
   4. Call BridgeBell ask_user once with a quick test question so I can verify it rings my iPhone.
   ```
3. **Optional — Control Mac Screen from iPhone (`More › Mac Screen` or `Open on Mac` links):** Turn on **System Settings → General → Sharing → Screen Sharing**, enable **Control Mac screen** in **BridgeBell → Phone**, then sign in once on iPhone (saved in Face ID Keychain).

## Quickstart: Track any repo in BridgeBell Progress (60 seconds)

Install the universal `bridgebell-progress` CLI and agent skills (Claude Code, Antigravity, Codex):

```sh
curl -fsSL https://raw.githubusercontent.com/bogdanvelesca/bridgebell-protocol/main/install-skills.sh | bash
```

Then either tell your coding agent `/bridgebell-progress-setup` inside any project folder, or run directly:

```sh
bridgebell-progress init --phase build
bridgebell-progress install-hook
bridgebell-progress check --git-audit
```

Works out of the box with `ROADMAP.md`, `MILESTONES.md`, `PLAN.md`, `TODO.md`, Spec Kit (`specs/*/tasks.md`), GitHub Milestones/Issues, or custom Markdown files — see [helm-format/PROGRESS-SETUP.md](helm-format/PROGRESS-SETUP.md).

## Quickstart: Ask your iPhone from any Python script or custom agent (10 lines)

With the free BridgeBell Mac companion running, any local script, CI job, or custom agent can send a structured question or Face ID approval request using the dependency-free `adapters/bridgebell_client.py` SDK:

```python
from adapters.bridgebell_client import BridgeBellClient

client = BridgeBellClient()
result = client.ask(
    app="MyAgent",
    sessionID="build-42",
    title="Deploy v1.1.0 to production?",
    prompt="All tests passed on main. Ready to ship?",
    choices=[{"id": "ship", "title": "Ship it"}, {"id": "hold", "title": "Hold"}],
    timeout=300,
)
answer = result["answer"]
print("Owner chose:", answer.get("choiceID"), answer.get("text"))
```

Want to build a headless Linux / VPS daemon that speaks directly to BridgeBell on iPhone? Implement the P-256 QR pairing + SIGMA live handshake in [SECURITY-AND-PAIRING.md](SECURITY-AND-PAIRING.md) and [LIVE-PROTOCOL.md](LIVE-PROTOCOL.md) over your own Tailscale tailnet or self-hosted [`bridgebell-relay`](https://github.com/bogdanvelesca/bridgebell-relay).

## Design invariants

1. **Zero operator servers**: All state flows either directly between paired devices (LAN / Tailscale), through the user's own private iCloud container (AES-GCM sealed on device), or through a self-hosted zero-knowledge WebSocket relay.
2. **Canonical length-prefixed signing**: Every cryptographic signature signs `canonical(tag, [field_0, ...])` (`UInt32BE(len(tag)) || tag || UInt32BE(count) || (UInt32BE(len(field_i)) || field_i)*`) so fields can never collide or be re-parsed ambiguously.
3. **Least privilege by default**: Every phone-to-Mac power is off by default on the Mac, dangerous actions require a hardware biometric key (`.biometryCurrentSet`), and ordinary question replies never grant tool execution permission.
4. **No remote execution from project files**: Reading `.helm/` files displays status and UI layout only; BridgeBell never executes commands or fetches URLs specified inside a repository's `.helm/` folder.
