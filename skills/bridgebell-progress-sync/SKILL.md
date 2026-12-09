---
name: bridgebell-progress-sync
description: Truth-sync and drift reconciliation for BridgeBell's iPhone Progress screen. Audits git history and actual code against the repository's roadmap/milestones, fixes stale tasks in the real source of truth, and regenerates `.helm/board.json`. Use when the user asks to "sync BridgeBell progress", "update the progress board", "fix stale progress percentages", "check roadmap drift", or invokes `/bridgebell-progress-sync`.
---

# BridgeBell Progress Sync

Keep a repository's roadmap and BridgeBell's iPhone **Progress** screen 100% honest with shipped code — zero stale percentages, zero manual bookkeeping drift.

## Core rule: fix the source of truth first

Never hand-edit percentages or mark tasks `done` only inside `.helm/board.json` while leaving `ROADMAP.md`, `MILESTONES.md`, `PLAN.md`, or `specs/*/tasks.md` behind. Always update the repository's real source file first, then compile `.helm/board.json` deterministically via `bridgebell-progress sync`.

## Procedure

### 1. Run the drift & schema audit
```sh
bridgebell-progress check --git-audit
```
If `.helm/board.json` does not exist yet, switch to `/bridgebell-progress-setup`.

### 2. Audit git commits vs open roadmap tasks
Inspect commits since the last roadmap/board update:
```sh
git log -n 40 --no-merges --oneline
```
Compare shipped commits and current files on disk against every `todo` / `doing` task in the configured source files (listed in `.helm/progress-sources.json`):
- **Task actually shipped & verified**: check it off (`[x]` / `done`) in the source file.
- **Task actively in flight**: mark `[~]` / `doing`.
- **Task waiting on a human decision**: mark `[?]` / `waiting-owner` (and add it to `decisions` in `.helm/board.json` if it needs a choice).
- **Task superseded or cancelled**: mark `dropped` with a brief note naming what replaced it so it leaves the denominator cleanly.
- **New unrecorded work**: add it briefly under the right milestone if still open.

### 3. Update lead judgement fields (when changed)
In `.helm/progress-sources.json` (or preserved fields in `.helm/board.json`), verify:
- `phase.current` still matches reality (`concept` → `prototype` → `build` → `beta` → `live`).
- `health` (`green` / `amber` / `red`, short plain-language `reason`, fresh UTC `written` timestamp) reflects real risk — never leave an old `red` or stale `green`.
- `now_next_later` reflects what is actually happening today.
- Remove answered items from `decisions`.

### 4. Recompile and verify zero drift
```sh
bridgebell-progress sync
bridgebell-progress check --git-audit
```
Both commands must exit `0`.

### 5. Report concisely
State:
- Before → after completion (`done/total · %`).
- Which source file items were reconciled against git/code.
- Any open blockers or `waiting-owner` items left for the user.
