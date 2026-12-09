# The `.helm` folder, version 1

A project tells BridgeBell what is happening in it by keeping a folder named `.helm` at its root. BridgeBell reads the folder and
never writes to it. Anything can write it: an agent, a script, a CI job, a person.

```
.helm/
  status.json    what is happening now: agents, what needs you, checks
  board.json     where the project stands: phase, plan, decisions, risks
```

A workspace that coordinates several projects keeps `status.json` at its own root and lists its projects. Each listed
project keeps its own `board.json`; the workspace may keep one too, for work that spans projects.

## Principles

- **The writer decides what matters.** BridgeBell does not interpret a project's internal process. A writer that wants the
  owner to act says so in `needs`, in plain words; everything else is shown, never alerted on.
- **Facts, not guesses.** States are what is true now. Shares and percentages are computed by BridgeBell from counts, never
  stored.
- **BridgeBell runs nothing.** BridgeBell never executes a command, follows a URL or reads a file outside the project because of
  something in `.helm`. A cloned repository cannot make BridgeBell do anything but display it.
- **Small and plain.** Two files, JSON, UTF-8. A writer in any language needs a JSON encoder and an atomic rename.

## Writing

- Write each file whole and atomically: write a temporary file in the same `.helm` folder, then rename it over the
  old one. BridgeBell may read at any moment.
- Times are RFC 3339 in UTC with a `Z` suffix: `2026-11-14T09:30:05Z`. Fractional seconds are allowed.
- Identifiers match `[A-Za-z0-9._-]{1,64}` and stay stable for the life of the thing they name. BridgeBell uses them to tell
  "the same need, still open" from "a new need". An id is unique among its siblings; the same plan item may appear
  under two parents.
- Text is plain: no Markdown, no ANSI codes. Titles fit in 120 characters, other text in 300; BridgeBell truncates beyond.
- Both files carry `"helm": 1`. A file with a higher major version is shown as unsupported, not guessed at.
- Do not put secrets in `.helm`. BridgeBell sends its contents to the owner's other devices.

## Reading

BridgeBell reads leniently so that one bad entry never hides the rest:

- Unknown keys are ignored. Writers may add their own under a key that starts with `x-`.
- An unknown value in a closed set (a state, a level) reads as `unknown`.
- An entry in a list that fails to read is dropped alone; the rest of the list stays. BridgeBell reports the dropped entry
  to the writer (see [Notes](#notes)).
- A file larger than its limit (status 512 KB, board 1 MB) is refused whole, and BridgeBell says so.

## status.json

One writer owns a `status.json`, and it describes the computer it runs on. A workspace spread over two computers keeps
a writer on each; BridgeBell shows each computer on its own.

```json
{
  "helm": 1,
  "updated": "2026-11-14T09:30:05Z",
  "refresh": 5,
  "agents": [],
  "needs": [],
  "checks": [],
  "projects": []
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `updated` | time, required | When this file was written. |
| `refresh` | seconds, required | How often the writer rewrites the file, even when nothing changed. |
| `agents` | list | Agents running now. |
| `needs` | list | What only the owner can do. |
| `checks` | list | The writer's own health checks, for the details screen. |
| `projects` | list | A workspace's projects. Omit in a single project. |

### Freshness

BridgeBell treats the file as stale when `updated` is older than three times `refresh`, and never sooner than 60 seconds.
While stale, BridgeBell shows when the writer was last heard from and does not trust the agents' states. Rewrite the file
every `refresh` seconds even when nothing changed; that is how BridgeBell knows the writer is alive.

### agents

```json
{ "id": "atlas-AT-31", "name": "AT-31", "project": "atlas", "state": "working",
  "since": "2026-11-14T09:12:40Z", "task": "Offline maps for saved places" }
```

| Key | Type | Meaning |
| --- | --- | --- |
| `id` | id, required | Stable for the session's life. |
| `name` | text, required | Short, as the owner knows it. |
| `state` | required | `working`, `idle`, `input-required` (stopped until a person answers it on the computer) or `offline`. |
| `since` | time, required | When `state` last changed. |
| `project` | id | A project from `projects`, in a workspace. |
| `role` | | `lead` for the agent that hands work to the others. At most one. |
| `task` | text | What it is doing, in words the owner understands. |
| `stage` | text | The writer's word for the step it is on, such as `review`. Shown, not interpreted. |

List only sessions that exist. A session that ended is removed, not left `idle`.

### needs

```json
{ "id": "test-phone-locked", "level": "action", "title": "The test iPhone is locked",
  "action": "Unlock the test iPhone so the run can go on.", "since": "2026-11-14T09:20:00Z" }
```

| Key | Type | Meaning |
| --- | --- | --- |
| `id` | id, required | Stable while the need is open. |
| `level` | required | `action`: the owner has something to do. `broken`: something is down and the owner should look. |
| `title` | text, required | What is wrong, as a headline. |
| `action` | text, required | What to do, as one instruction. |
| `since` | time, required | When the need arose. |
| `project` | id | The project it concerns. |

Every entry in `needs` reaches the owner. Keep it to what only the owner can do, in words that need no knowledge of
the project's internals. Remove an entry as soon as it is resolved.

### checks

```json
{ "id": "build-queue", "group": "Builds", "title": "Build queue", "state": "warn",
  "detail": "2 waiting, the oldest for 34 minutes", "since": "2026-11-14T08:56:00Z" }
```

`state` is `ok`, `warn`, `fail` or `unknown`. `group` and `detail` are optional. Checks appear on the details screen
in the writer's order and never alert. A check that needs the owner belongs in `needs` as well.

### projects

```json
{ "id": "atlas", "title": "Atlas", "path": "../atlas" }
```

`path` is relative to the folder that holds `.helm`, names a folder whose `.helm/board.json` BridgeBell should read, and is
resolved once: BridgeBell refuses a path that is absolute, or that escapes the user's chosen folders after following links.

## What BridgeBell concludes

BridgeBell adds exactly these conclusions of its own. Nothing else in the files raises an alert.

| Condition | Owner sees | Alert |
| --- | --- | --- |
| A need is open | Its title and action | After it has been open 60 seconds |
| An agent is `input-required` | "*name* is waiting for your OK on the computer" | After 10 minutes |
| `status.json` is stale | "No update from the workspace for *n* minutes" | After it has been stale 60 seconds |
| The `lead` agent has been `idle` 20 minutes and no other agent is `working` or `input-required` | "*name* is idle and nothing is being built" | After 60 seconds |

An alert clears once its condition has been false for five minutes.

## board.json

```json
{
  "helm": 1,
  "id": "atlas",
  "title": "Atlas",
  "updated": "2026-11-14T08:40:00Z",
  "summary": "A field guide to tide pools for iPhone.",
  "phase": {},
  "health": {},
  "plan": [],
  "tracks": [],
  "now_next_later": {},
  "decisions": [],
  "risks": [],
  "notes": []
}
```

Only `helm`, `id`, `title` and `updated` are required.

### phase

```json
{ "current": "build",
  "ladder": ["concept", "prototype", "build", "beta", "live"],
  "checks": [
    { "phase": "prototype", "title": "The owner signs off the first screen", "state": "waiting-owner", "by": "owner" }
  ] }
```

`ladder` is the project's own sequence of phases, in order, and `current` is one of them. `checks` are the exit
checks of the current phase, plus any still open from an earlier one. A check's `state` is a [status](#status); `by`
is `owner`, `lead` or `agent`; `note` is optional.

### health

`{ "state": "amber", "reason": "Map scrolling still stutters on older phones.", "written": "2026-11-12T18:00:00Z" }`,
where `state` is `green`, `amber` or `red`. Health is the lead's judgement, written, never computed. `written` says
when it was last judged; BridgeBell shows its age, so a judgement nobody revisited reads as old rather than current.

### plan

A tree of the work: milestones, tasks and their parts, in order.

```json
{ "id": "M2", "title": "Works offline", "kind": "milestone", "status": "doing",
  "children": [ { "id": "AT-27", "title": "Store tiles for saved places", "kind": "task", "status": "done" } ] }
```

| Key | Type | Meaning |
| --- | --- | --- |
| `id`, `title` | required | |
| `status` | required | A [status](#status). |
| `kind` | text | The writer's word for the level of the tree: `milestone`, `task`, `pass`. Shown, not interpreted. |
| `started`, `ended` | time | When work began and finished. |
| `project` | id | For a workspace board whose items concern other projects. |
| `agent` | id | The agent in `status.json` working on it now. |
| `counts` | list | A breakdown BridgeBell draws as a bar: `[{ "label": "used", "count": 41 }, …]`, in the writer's order. |
| `why` | text | Why this milestone or task matters, in plain words (maps to a roadmap's `Why:` line). |
| `done_when` | text | The observable result that closes this milestone or task (maps to a roadmap's `Done when:` line). |
| `note` | text | |
| `children` | list | The same shape, any depth. |

### Status

One set of words for every state of work:

| Status | Meaning |
| --- | --- |
| `todo` | Not started. |
| `doing` | In progress, including review. |
| `waiting-owner` | Stopped until the owner decides or acts. |
| `blocked` | Stopped by something other than the owner; the `note` says what. |
| `parked` | Set aside on purpose, to come back to. |
| `done` | Finished. |
| `dropped` | Not going to happen. Work that was replaced is `dropped` with a `note` naming what replaced it. |

### tracks

Features grouped by area, with a priority:

```json
{ "id": "maps", "title": "Maps", "items": [
  { "title": "Find a saved place offline", "priority": "must", "status": "done" } ] }
```

`priority` is `must` (blocks the release), `should`, `could` or `wont` (not this release).

### now_next_later

`{ "now": ["…"], "next": ["…"], "later": ["…"] }`: short lines of plain text. Confidence, not dates.

### decisions

Open questions for the owner or the lead:

```json
{ "id": "D-AT-04", "question": "Which look for the place card?", "options": ["Paper", "Glass", "Ink"],
  "by": "owner", "status": "waiting" }
```

`by` is `owner` or `lead`. `status` is `waiting` (in front of them now) or `to-ask` (not yet asked). Remove a decision
once it is answered.

### risks

`{ "title": "Frame time on older phones", "state": "amber", "mitigation": "Profile on the oldest test phone weekly." }`

### Notes

`notes` is a list of plain lines for the lead agent about the board itself: a check that failed, an entry that does
not add up. BridgeBell shows them under "Notes for *lead*", never to the owner as a problem. BridgeBell adds its own notes here
for entries it could not read.

## Changes to this format

A new optional key or value keeps version 1. Removing or changing the meaning of anything makes version 2; BridgeBell will
read version 1 for at least a year after version 2 ships.
