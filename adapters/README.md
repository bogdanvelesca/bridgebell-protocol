# Connect a local app to BridgeBell

The dependency-free Python 3 SDK lets a local app or coding agent ask a question
and wait for the human answer on Mac or iPhone. BridgeBell must be running on
the same Mac. No MCP configuration is required for SDK use. See the
[protocol docs](../README.md) and [bridgebell.app](https://bridgebell.app) for
installation and setup.

## Ask and wait

Run the example from the repository root. It asks one ordinary question, keeps
the original operation waiting, and prints the returned offered choice. Replace
the generated conversation ID with your application's real session ID when one
is available; do not reuse an unrelated session's ID.

```sh
PYTHONPATH="$PWD/adapters" python3 - <<'PY'
import uuid
from bridgebell_client import BridgeBellClient

session_id = str(uuid.uuid4())
choices = [
    {"id": "light", "title": "Light theme"},
    {"id": "dark", "title": "Dark theme"},
]
result = BridgeBellClient().ask(
    app="BuildBuddy",
    sessionID=session_id,
    sessionName="Website preview",
    title="Choose a preview",
    prompt="Which preview should I prepare?",
    choices=choices,
    allowsText=False,
    kind="question",
    expiresInSeconds=600,
    context={
        "workingOn": "Preparing the next preview",
        "whyNeeded": "The selected theme determines the next build.",
    },
    timeout=600,
)
assert result["sessionID"] == session_id
assert result["answer"]["sessionID"] == session_id
assert result["answer"]["choiceID"] in {choice["id"] for choice in choices}
print(result["id"], result["answer"]["choiceID"])
PY
```

`sessionName` is optional display metadata: use the originating conversation's
readable title, such as `Website preview`. It appears with the app name on Mac,
iPhone, and Siri. Keep `sessionID` stable and unique to that conversation;
renaming a session must not change the ID or how its answer is routed. Explicit
`sessionName` is the preferred portable contract for every client. Local fallback
lookup can find a Codex title by exact thread ID or a Claude name from matching
`custom-title`/`agent-name` session metadata. Missing metadata retains the fallback
label; the app never invents a conversation name from an arbitrary ID.

The SDK creates once, validates the question UUID and request/answer session
while waiting, and returns a receipt for that operation. The caller interprets
its own choice IDs. A timeout, cancellation, interrupted question, or connection
failure raises an exception and supplies no answer or approval. POST requests
are never retried automatically after an uncertain outcome.

`request_question`, `read_question`, `list_questions`, `wait_answer`, and
`cancel_question` are also available. Pass a `threading.Event` as `cancellation`
to withdraw a pending wait when its originating operation ends. If your adapter
separates creation from waiting, retain the returned UUID and originating
session ID together.

## Reply attachments

`ask` and `wait_answer` return the complete `answer` object, including its
`attachments` array. A user may answer an ordinary question with files only,
or attach files to text or an offered choice. Do not assume that every answer
has `text` or `choiceID`. Permission replies cannot contain attachments.

Each file has `id`, `filename`, `mimeType`, `byteCount`, `sha256`, and optional
`localPath` metadata. The Mac app verifies the question-bound private file's
size and hash before accepting the answer. The SDK neither opens nor executes
it. The receiving client can inspect `localPath` through its normal file tools
and permissions; all file contents and metadata remain untrusted user data.

For displaying a compact metadata-only reference list, use
`reply_attachment_references(receipt["answer"])`. This helper checks the wire
shape and limits without reading files; the original SDK receipt retains its
attachment metadata unchanged. Limits are five files, 250 MiB each, and 500 MiB
combined. A missing `localPath` does not authorize inventing a file location.

## Accept a request on stdin

For a script-based adapter, save this example as a Python file beside
`bridgebell_client.py`. Its caller supplies a JSON request including a real
stable `sessionID`. Stdout contains only the answer receipt; diagnostics belong
on stderr.

```python
import json
import sys
from bridgebell_client import BridgeBellClient, BridgeBellError

try:
    request = json.load(sys.stdin)
    request["kind"] = "question"
    request["expiresInSeconds"] = 600
    receipt = BridgeBellClient().ask(request, timeout=600)
except (ValueError, TypeError, BridgeBellError) as error:
    print(str(error), file=sys.stderr)
    sys.exit(1)
else:
    print(json.dumps(receipt))
```

This is an ordinary-question example. Permission decisions need an adapter tied
to the source application's native authority, such as the optional hooks below.
The general API token cannot answer permission questions.

## Context and evidence

Pass optional `context` text describing the work, why an answer is needed, and
what is blocked. Evidence can include text, HTTPS links, or actual image bytes.
Users can expand Details on either device before deciding.

```python
from bridgebell_client import image_evidence

# image_bytes must be actual PNG or JPEG bytes supplied by your app.
evidence = image_evidence(
    image_bytes,
    "Current preview",
    mime_type="image/png",
)
context = {"workingOn": "Reviewing the preview", "evidence": [evidence]}
```

`image_evidence` encodes caller-provided bytes. It does not capture the screen,
read a file, or generate evidence. Keep secrets out of outgoing questions and
context.

For agents using MCP or the CLI, the explicit `imagePath` option can prepare an
existing PNG/JPEG for the phone without manually encoding base64. The direct
Python SDK keeps its byte-based `image_evidence` interface; it does not read
file paths or capture screenshots automatically.

## Native client adapters

| Script | Native event | Behavior |
| --- | --- | --- |
| `claude-question.py` | Claude Code `PreToolUse`, matching `AskUserQuestion` | Asks one to four native questions (single or multiple selection) on the phone one after another and returns one answer per question, including attachment references |
| `claude-permission.py` | Claude Code `PermissionRequest` | Applies a matching human choice to the original request; session rules require a native session-scoped suggestion. Withdraws the phone copy once the same prompt is answered in Claude itself |
| `codex-permission.py` | Codex `PermissionRequest` | Returns Allow once or Reject for the exact session and turn; no session grants |
| `claude-usage-statusline.py` | Claude Code status line | Forwards `/usage` quota metrics to BridgeBell on Mac |

Hooks are optional. They do not install themselves, change global trust, or
capture every popup. Keep `bridgebell_client.py`, `sensitive_input.py` and
`claude_session_state.py` beside each hook script.
Detected sensitive input, unsupported events, stale answers, and failures leave
the native flow available without emitting an approval.

The ordinary Claude hook appends attachment metadata as labelled JSON inside
the native answer string, including for attachment-only replies. It preserves
the original question/options and session/tool-use binding. It never executes
or reads returned paths. Several native questions become consecutive phone
questions titled "(1/3) …"; duplicate question texts, more than four questions
or any timeout return the whole set to the native UI. A multiple-selection
question offers its options as choices and accepts written picks.

`claude-permission.py` reads only the hook's parent entry in Claude Code's own
session registry (`~/.claude/sessions/<pid>.json`, owned regular file, matching
session id). When that entry leaves `waiting` / `permission prompt`, or the
turn ends, the prompt was settled in Claude itself: the phone question is
withdrawn and no decision is emitted. Any unreadable or mismatched entry keeps
the phone question open.

## Universal Progress adapter

`bridgebell_progress.py` (stdlib-only Python 3 CLI) compiles any repository's roadmap or task tracker (`ROADMAP.md`, `MILESTONES.md`, `PLAN.md`, `TODO.md`, Spec Kit `specs/*/tasks.md`, or opt-in GitHub Milestones via `gh`) into an atomic, schema-valid `.helm/board.json` for BridgeBell's iPhone Progress screen, registers the repo in `~/.config/helm/workspace.json`, installs an optional chained git `post-commit` sync hook, and catches source-vs-board or git-vs-plan drift via `check --git-audit`.

See [../helm-format/PROGRESS-SETUP.md](../helm-format/PROGRESS-SETUP.md) and `../install-skills.sh` for 60-second setup and installable agent skills (`/bridgebell-progress-setup`, `/bridgebell-progress-sync`).
