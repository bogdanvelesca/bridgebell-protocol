# BridgeBell Progress Setup — Any Repo, Zero Drift

BridgeBell's **Progress** screen shows every project's real completion %, active milestone, blockers waiting on you, and recent commits right on your iPhone — read directly from `.helm/board.json` on your Mac with zero cloud servers.

This guide works for **any** repository layout: `ROADMAP.md`, `MILESTONES.md`, `TODO.md`, `docs/plan/PLAN.md`, Spec Kit (`specs/*/tasks.md`), GitHub Milestones/Issues, or custom Markdown files.

---

## 60-second setup (Vibe-coders & agent workflows)

### 1. Install the BridgeBell skills + CLI once on your Mac
Works with **Claude Code**, **Antigravity**, and **Codex**:

```sh
curl -fsSL https://raw.githubusercontent.com/bogdanvelesca/bridgebell-protocol/main/install-skills.sh | bash
```

This installs:
- `~/.local/bin/bridgebell-progress` (zero-dependency Python 3 CLI)
- `/bridgebell-progress-setup` skill in `~/.claude/skills/` and `~/.agents/skills/`
- `/bridgebell-progress-sync` skill in `~/.claude/skills/` and `~/.agents/skills/`

### 2. Run `/bridgebell-progress-setup` inside any project
Open your coding agent in any repository and say:

> `/bridgebell-progress-setup`

Your agent will:
1. Auto-detect your roadmap/plan/Spec Kit/GitHub sources (or create a clean `docs/MILESTONES.md` if you don't have one yet).
2. Audit `git log` against open checkboxes so shipped code doesn't start at a stale percentage.
3. Generate `.helm/progress-sources.json` + atomic `.helm/board.json`.
4. Register the repo in `~/.config/helm/workspace.json` so BridgeBell on Mac publishes it to iPhone within 60 seconds.
5. Optionally install a chained `.git/hooks/post-commit` hook so `.helm/board.json` stays updated automatically after every commit.

---

## Direct CLI setup (Advanced developers & CI)

From any repository root:

```sh
# 1. See what roadmap sources are auto-detected
bridgebell-progress detect

# 2. Initialize .helm/progress-sources.json + .helm/board.json + register on Mac
bridgebell-progress init --phase build

# 3. Auto-sync after every commit that edits a tracked roadmap file
bridgebell-progress install-hook

# 4. Run schema + source-drift + git-truth audit (exit 1 on drift — CI-ready!)
bridgebell-progress check --git-audit
```

### Supported source formats

| Format | Auto-detected path(s) | How to opt in explicitly |
| --- | --- | --- |
| Milestones / Roadmap / Plan / TODO | `docs/MILESTONES.md`, `MILESTONES.md`, `docs/ROADMAP.md`, `ROADMAP.md`, `docs/plan/PLAN.md`, `PLAN.md`, `TODO.md`, `TASKS.md` | Automatic, or `--source path/to/file.md` |
| Spec Kit | `specs/*/tasks.md` (+ `specs/*/spec.md` titles) | Automatic |
| Markdown status tables | Any `\| ID \| Title \| Status \|` table inside a Markdown source | Automatic |
| GitHub Milestones & Issues | Uses local `gh` CLI (`gh issue list --state all`) | `bridgebell-progress init --github` |
| Custom / multi-source | Mix any combination in `.helm/progress-sources.json` | Edit `.helm/progress-sources.json` |

### Supported checkbox & status syntax

Inside any Markdown source file:
- `- [x]` → `done`
- `- [ ]` → `todo`
- `- [~]` or `- [/]` → `doing`
- `- [?]` → `waiting-owner` (surfaces under **Waiting on you** on iPhone)
- `- [!]` → `blocked`
- `- [-]` → `dropped` (removed from the `%` denominator)
- Heading or item suffixes: `[done]`, `[doing]`, `[blocked]`, `[waiting-owner]`, `[parked]`, `[dropped]`, `— done`, or a `Status: doing` line right under a heading.
- Optional top lines: `Summary: One-line description` and `Now: What is being built today`.

---

## How drift is prevented

Stale Progress percentages happen for two reasons:
1. **Source-to-board drift**: someone edits `ROADMAP.md` or `specs/*/tasks.md` and forgets to regenerate `.helm/board.json`.
   - **Solved by**: `bridgebell-progress install-hook` (runs `sync --if-changed` on `post-commit`) + SHA-256 `sourcesDigest` verified by `bridgebell-progress check`.
2. **Code-to-roadmap truth drift**: code ships in `git`, while old checkboxes stay `[ ]` in `ROADMAP.md`.
   - **Solved by**: `bridgebell-progress check --git-audit` flags:
     - Open tasks whose explicit ID (`AB-14`, `T012`, `GH-42`) already landed in `git log`.
     - Repositories where `>= stale_commits` (default `10`) commits landed without updating any roadmap/board file.
   - Any drift notes are also written to `board.json`'s `notes` array for the lead agent (never cluttering the owner's view), and running `/bridgebell-progress-sync` reconciles the real source file against git history before re-syncing `.helm/board.json`.

### Preserved lead fields

Running `bridgebell-progress sync` only recompiles `plan`, `updated`, `notes`, and `x-sync`. It preserves human/lead-maintained fields in `.helm/board.json` (`phase`, `health`, `tracks`, `decisions`, `risks`, and `now_next_later` unless overridden by `Now:` lines).

---

## Example `.helm/progress-sources.json`

```json
{
  "version": 1,
  "id": "my-app",
  "title": "My App",
  "phase": {
    "current": "build",
    "ladder": ["concept", "prototype", "build", "beta", "live"]
  },
  "sources": [
    { "type": "markdown", "path": "docs/MILESTONES.md", "role": "milestones" },
    { "type": "speckit", "glob": "specs/*/tasks.md" }
  ],
  "stale_commits": 10
}
```

See [SPEC.md](SPEC.md) and [board.schema.json](board.schema.json) for the full Helm v1 board schema.
