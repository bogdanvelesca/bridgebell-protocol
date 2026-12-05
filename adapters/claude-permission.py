#!/usr/bin/env python3
"""Claude Code PermissionRequest hook. Human answer only; native fallback on failure.

No settings files are changed. Stdout is reserved for Claude's hook decision.
The token is read locally and is never logged. Each POST is sent once.
"""
import argparse
import hashlib
import json
import os
import signal
import sys
import time
import uuid
from bridgebell_client import BridgeBellClient
from sensitive_input import contains_sensitive_input
from claude_session_state import NativePromptWatch


class HookCancelled(Exception):
    pass


def last_assistant_intent(transcript_path):
    """Fallback reason when Claude omits tool_input.description: latest short assistant text line."""
    if not isinstance(transcript_path, str) or not transcript_path or not os.path.isfile(transcript_path):
        return ""
    try:
        size = os.path.getsize(transcript_path)
        with open(transcript_path, "rb") as fh:
            if size > 24576:
                fh.seek(size - 24576)
            tail = fh.read().decode("utf-8", errors="replace")
        for raw in reversed(tail.splitlines()[-40:]):
            raw = raw.strip()
            if not raw.startswith("{"):
                continue
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            msg = obj.get("message") if isinstance(obj, dict) else None
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                continue
            content = msg.get("content")
            texts = []
            if isinstance(content, str) and content.strip():
                texts.append(content.strip())
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        t = str(part.get("text") or "").strip()
                        if t:
                            texts.append(t)
            if texts:
                joined = " ".join(" ".join(texts).split())
                if joined:
                    return joined[:240] + ("…" if len(joined) > 240 else "")
    except Exception:
        pass
    return ""


def request_target(tool_name, tool_input):
    """The one thing the request acts on, shortened for the card: a command, a file, an address or a query."""
    for key in {"Bash": ["command"], "Monitor": ["command"], "WebFetch": ["url"], "WebSearch": ["query"]}.get(tool_name, []) \
            + ["file_path", "notebook_path", "path", "url", "command", "pattern"]:
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            text = value.strip()
            lines = text.splitlines()
            short = lines[0][:400] + (" …" if len(lines) > 1 or len(lines[0]) > 400 else "")
            return short
    return ""


def run(timeout):
    question_id = None
    session_id = None
    answered = False
    client = None

    def cancelled(_signum, _frame):
        raise HookCancelled("The requesting Claude process cancelled its hook.")

    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise RuntimeError("Hook input exceeds the adapter limit; use the native permission dialog.")
        event = json.loads(raw)
        if event.get("hook_event_name") != "PermissionRequest":
            return 0
        session_id = event.get("session_id")
        tool_name = event.get("tool_name")
        tool_input = event.get("tool_input")
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
            raise RuntimeError("Missing originating Claude session.")
        if not isinstance(tool_name, str) or not tool_name or len(tool_name) > 128 or not isinstance(tool_input, dict):
            raise RuntimeError("Invalid Claude tool request.")
        if contains_sensitive_input(tool_input):
            raise RuntimeError("Sensitive tool input remains in Claude's native permission flow.")
        input_text = json.dumps(tool_input, ensure_ascii=False, indent=2, sort_keys=True)
        description = tool_input.get("description", event.get("description"))
        if contains_sensitive_input(description):
            raise RuntimeError("Sensitive request descriptions remain in Claude's native permission flow.")
        if not (isinstance(description, str) and description.strip()):
            fallback_intent = last_assistant_intent(event.get("transcript_path"))
            if fallback_intent and not contains_sensitive_input(fallback_intent):
                description = fallback_intent
        is_agy = bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID")) or os.environ.get("STUDIO_ENGINE", "").lower() == "agy"
        app_label = "Antigravity" if is_agy else "Claude"
        # What it is for, then what exactly runs, in the card itself: "run Bash" alone said nothing (owner, 7 November).
        prompt = ""
        if isinstance(description, str) and description.strip():
            prompt = " ".join(description.split())[:280].rstrip(".") + ".\n\n"
        prompt += app_label + " wants to run " + tool_name
        target = request_target(tool_name, tool_input)
        prompt += (":\n" + target) if target else "."
        choices = [{"id": "allow_once", "title": "Allow once"}, {"id": "deny", "title": "Deny"}]
        evidence = [{"id": "tool-input", "title": "Exact tool input supplied by " + app_label, "kind": "text", "text": input_text}]
        session_suggestions = {}
        # Session grants are offered only when Claude itself supplies an explicit
        # session-scoped allow-rule suggestion. Never convert persisted grants or
        # permission-mode changes into an invented session choice.
        suggestions = event.get("permission_suggestions", [])
        if isinstance(suggestions, list):
            for suggestion in suggestions:
                if len(session_suggestions) >= 6 or not isinstance(suggestion, dict):
                    continue
                rules = suggestion.get("rules")
                if (suggestion.get("type") != "addRules" or suggestion.get("behavior") != "allow"
                        or suggestion.get("destination") != "session" or not isinstance(rules, list)
                        or not rules or any(not isinstance(rule, dict) or rule.get("toolName") != tool_name for rule in rules)):
                    continue
                if contains_sensitive_input(suggestion):
                    raise RuntimeError("Sensitive session rules remain in Claude's native permission flow.")
                key = "allow_session_" + str(len(session_suggestions) + 1)
                session_suggestions[key] = suggestion
                choices.append({"id": key, "title": "Allow suggested session rule " + str(len(session_suggestions))})
                evidence.append({"id": key, "title": "Scope of session rule " + str(len(session_suggestions)), "kind": "text",
                                 "text": json.dumps(suggestion, ensure_ascii=False, indent=2, sort_keys=True)})
        origin = {"session_id": session_id, "tool_name": tool_name, "tool_input": tool_input,
                  "session_rules": list(session_suggestions.values())}
        digest = hashlib.sha256(json.dumps(origin, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        context = {"workingOn": str(event.get("cwd", "")), "blockedReason": app_label + " is waiting for a permission decision.",
                   "whyNeeded": "Your answer authorizes or rejects this exact tool invocation.",
                   "details": "Session: " + session_id + "\nRequest SHA-256: " + digest,
                   "evidence": evidence}
        context_bytes = sum(len(context[key].encode("utf-8")) for key in
                            ["workingOn", "blockedReason", "whyNeeded", "details"])
        context_bytes += sum(len(item["text"].encode("utf-8")) for item in evidence)
        if context_bytes > 16384:
            raise RuntimeError("Full permission context is too large; use the native permission dialog.")
        request = {"app": app_label, "sessionID": session_id, "title": "Permission requested: " + tool_name,
                   "prompt": prompt, "choices": choices, "allowsText": False, "kind": "permission",
                   "expiresInSeconds": min(timeout + 30, 86400),
                   "context": context}
        if contains_sensitive_input(request):
            raise RuntimeError("Sensitive permission context remains in Claude's native permission flow.")
        watch = NativePromptWatch(session_id)
        client = BridgeBellClient()
        created = client.request_question(request)
        question_id = str(uuid.UUID(created["id"]))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if watch.settled_elsewhere():
                # Answered at the Mac (or the session ended): withdraw the phone
                # copy in `finally` and emit no decision.
                return 0
            question = client.read_question(question_id)
            bound_request = question.get("request", {})
            if (str(question.get("id", "")).lower() != question_id.lower()
                    or any(bound_request.get(key) != request[key] for key in request)):
                raise RuntimeError("The permission question no longer matches its originating request.")
            status = question.get("status")
            if status == "answered":
                # A blocking read can finish after the native hook's deadline.
                # Such an answer must not become a late approval.
                if time.monotonic() >= deadline:
                    raise RuntimeError("Permission question timed out without an answer.")
                answer = question.get("answer", {})
                if answer.get("sessionID") != session_id or answer.get("text") is not None:
                    raise RuntimeError("Invalid permission answer binding.")
                choice_id = answer.get("choiceID")
                if choice_id == "allow_once":
                    decision = {"behavior": "allow"}
                elif choice_id == "deny":
                    decision = {"behavior": "deny", "message": "The user denied this request in BridgeBell."}
                elif choice_id in session_suggestions:
                    decision = {"behavior": "allow", "updatedPermissions": [session_suggestions[choice_id]]}
                else:
                    raise RuntimeError("Unknown permission choice; no decision was emitted.")
                answered = True
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))
                return 0
            if status != "pending":
                raise RuntimeError("Permission question ended without an answer.")
            time.sleep(0.4)
        raise RuntimeError("Permission question timed out without an answer.")
    except (Exception, KeyboardInterrupt):
        print("BridgeBell: Permission handoff unavailable. Claude's native permission flow remains available.", file=sys.stderr)
        # Empty stdout means no hook decision; it never becomes an implicit allow.
        return 0
    finally:
        if question_id is not None and not answered:
            try:
                client.cancel_question(question_id, session_id)
            except Exception:
                pass  # One cancellation attempt; no automatic retries.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=120)
    options = parser.parse_args()
    if not 1 <= options.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    sys.exit(run(options.timeout))
