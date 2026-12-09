---
name: bridgebell-progress-setup
description: One-command setup for BridgeBell's iPhone Progress screen on any repository (ROADMAP.md, MILESTONES.md, TODO.md, PLAN.md, Spec Kit, GitHub Milestones, or custom formats). Use when the user asks to "set up BridgeBell progress", "connect this repo to BridgeBell", "add .helm/board.json", "track this project in BridgeBell", or invokes `/bridgebell-progress-setup`.
---

# BridgeBell Progress Setup

Connect any repository to BridgeBell's **Progress** screen on iPhone with accurate, drift-resistant percentages and milestones — regardless of how the repo tracks work.

## Core rule: truth over stale docs

Never blindly copy stale checkboxes into `.helm/board.json`. Before the first sync, verify what is actually shipped in git history and code so the Progress screen starts at the true completion percentage.

## Procedure

### 1. Ensure the CLI is available
Check whether `bridgebell-progress` is on `PATH` (typically `~/.local/bin/bridgebell-progress`).
- If missing, run the public installer or invoke `adapters/bridgebell_progress.py` directly if present in the workspace:
  ```sh
  curl -fsSL https://raw.githubusercontent.com/bogdanvelesca/bridgebell-protocol/main/install-skills.sh | bash
  ```

### 2. Inspect the repository's real tracking sources
Run:
```sh
bridgebell-progress detect
```
Also check the repo root and `docs/` for non-standard planning files (`docs/plan/PLAN.md`, `CHANGELOG.md`, `specs/*/tasks.md`, Notion/Linear exports, or GitHub Milestones via `gh issue list --state all --limit 20`).

- **Standard Markdown or Spec Kit detected**: proceed directly with those sources.
- **Custom Markdown file(s)** not auto-detected: pass `--source <relative/path.md>` to `init`.
- **GitHub Milestones & Issues** are the source of truth: pass `--github` to `init`.
- **No roadmap exists yet**: inspect `README.md`, package manifests, and `git log -n 30 --oneline`, then create a concise, factual `docs/MILESTONES.md` (with `Summary:`, `Now:`, milestone `##` sections, and `- [x]`/`- [ ]` tasks reflecting actual shipped vs remaining work).

### 3. Reconcile reality vs docs before initializing
Check `git log -n 40 --oneline` and the actual source tree against the detected roadmap:
- If tasks marked `todo` or `doing` are clearly shipped in code/commits, update the repo's **real source-of-truth file** (never fake `.helm/board.json` while leaving `ROADMAP.md` or `MILESTONES.md` stale).
- Pick the honest current `phase` from `["concept", "prototype", "build", "beta", "live"]` (or customize `phase.ladder` in `.helm/progress-sources.json`).

### 4. Initialize, register, and audit
Run:
```sh
bridgebell-progress init --phase <phase>
bridgebell-progress check --git-audit
```
This creates:
- `.helm/progress-sources.json` — declarative source map and drift threshold.
- `.helm/board.json` — atomic, schema-valid Helm v1 board read by BridgeBell on Mac.
- Registers the repo root in `~/.config/helm/workspace.json` (`watchedFolders`) so BridgeBell on Mac publishes it to iPhone within 60 seconds.

If `check --git-audit` reports drift warnings (tasks whose IDs already appear in git commits), resolve them in the source file and re-run `bridgebell-progress sync && bridgebell-progress check --git-audit`.

### 5. Keep it synced automatically
Ask (or apply if the user requested full setup):
1. **Git post-commit hook** (re-syncs `.helm/board.json` automatically whenever a roadmap file is committed):
   ```sh
   bridgebell-progress install-hook
   ```
2. **Agent instruction rule**: add a short note to the repo's `AGENTS.md` or `CLAUDE.md`:
   ```md
   ## BridgeBell Progress
   After shipping a milestone or closing roadmap tasks, update the source roadmap and run `bridgebell-progress sync && bridgebell-progress check --git-audit` (or `/bridgebell-progress-sync`).
   ```

### 6. Verify and report
Confirm:
- `.helm/board.json` validates (`bridgebell-progress check --git-audit` exits `0`).
- Repo path is listed in `~/.config/helm/workspace.json` (`watchedFolders`) and `enableRoadmapMonitor` is `true`.
- Report the exact detected sources, milestone count, task completion (`done/total · %`), and remind the user that BridgeBell on Mac picks up the board automatically (Settings › Phone › Boards & monitors).
