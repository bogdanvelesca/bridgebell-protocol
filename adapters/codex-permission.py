#!/usr/bin/env python3
"""Opt-in Codex PermissionRequest command hook using VoiceNotify's local SDK.

Only an exact user answer produces allow/deny. Failure leaves native approval
available. This script never installs hooks, changes rules, or grants a session.
"""
import argparse
import hashlib
import json
import signal
import sys
import time
import uuid
from voicenotify_client import VoiceNotifyClient
from sensitive_input import contains_sensitive_input


class HookCancelled(Exception):
    pass


def run(timeout):
    client = None
    question_id = None
    session_id = None
    answered = False

    def cancelled(_signum, _frame):
        raise HookCancelled("Codex cancelled its pending permission hook.")

    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise RuntimeError("Hook input exceeds the adapter limit; use the native approval prompt.")
        event = json.loads(raw)
        if not isinstance(event, dict) or event.get("hook_event_name") != "PermissionRequest":
            return 0
        session_id = event.get("session_id")
        turn_id = event.get("turn_id")
        tool_name = event.get("tool_name")
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
            raise RuntimeError("Missing originating Codex session.")
        if not isinstance(turn_id, str) or not turn_id.strip() or len(turn_id) > 256:
            raise RuntimeError("Missing originating Codex turn.")
        if not isinstance(tool_name, str) or not tool_name or len(tool_name) > 128 or "tool_input" not in event:
            raise RuntimeError("Invalid Codex tool request.")
        tool_input = event["tool_input"]  # Codex documents this as a JSON value, not only an object.
        if contains_sensitive_input(tool_input):
            raise RuntimeError("Sensitive tool input remains in Codex's native approval flow.")
        input_text = json.dumps(tool_input, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        description = tool_input.get("description") if isinstance(tool_input, dict) else None
        if not isinstance(description, str):
            description = event.get("description")
        if contains_sensitive_input(description):
            raise RuntimeError("Sensitive request descriptions remain in Codex's native approval flow.")
        prompt = "Codex requests permission to run " + tool_name + "."
        if isinstance(description, str) and description.strip():
            prompt += " " + " ".join(description.split())[:280]
        origin = {"session_id": session_id, "turn_id": turn_id, "tool_name": tool_name, "tool_input": tool_input}
        digest = hashlib.sha256(json.dumps(origin, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                          allow_nan=False).encode("utf-8")).hexdigest()
        scope = "This answer applies to one tool invocation.\nSession: " + session_id + "\nTurn: " + turn_id + "\nRequest SHA-256: " + digest
        choices = [{"id": "allow_once", "title": "Allow once"}, {"id": "reject", "title": "Reject"}]
        if not isinstance(description, str):
            description = "Codex requires your approval before this exact tool invocation."
        context = {"workingOn": str(event.get("cwd", "")), "blockedReason": "Codex is waiting for a permission decision.",
                   "whyNeeded": description, "details": scope,
                   "evidence": [{"id": "tool-input", "title": "Exact tool input supplied by Codex", "kind": "text", "text": input_text}]}
        context_bytes = sum(len(value.encode("utf-8")) for value in [context["workingOn"], context["blockedReason"],
                            context["whyNeeded"], context["details"], input_text])
        if context_bytes > 16384:
            raise RuntimeError("The full request context is too large; use the native approval prompt.")
        request = {"app": "Codex", "sessionID": session_id, "title": "Permission requested: " + tool_name,
                   "prompt": prompt, "choices": choices, "allowsText": False, "kind": "permission",
                   "expiresInSeconds": min(timeout + 30, 86400), "context": context}
        if contains_sensitive_input(request):
            raise RuntimeError("Sensitive permission context remains in Codex's native approval flow.")
        client = VoiceNotifyClient()
        created = client.request_question(request)
        question_id = str(uuid.UUID(created["id"]))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            question = client.read_question(question_id)
            bound_request = question.get("request", {})
            if (str(question.get("id", "")).lower() != question_id.lower()
                    or any(bound_request.get(key) != request[key] for key in request)):
                raise RuntimeError("The question no longer matches its originating Codex invocation.")
            status = question.get("status")
            if status == "answered":
                # A blocking read can finish after the native hook's deadline.
                # Such an answer must not become a late approval.
                if time.monotonic() >= deadline:
                    raise RuntimeError("The permission question timed out without an answer.")
                answer = question.get("answer", {})
                if answer.get("sessionID") != session_id or answer.get("text") is not None:
                    raise RuntimeError("Invalid Codex permission answer binding.")
                choice_id = answer.get("choiceID")
                if choice_id == "allow_once":
                    decision = {"behavior": "allow"}
                elif choice_id == "reject":
                    decision = {"behavior": "deny", "message": "The user rejected this exact request in VoiceNotify."}
                else:
                    raise RuntimeError("Unknown choice; no approval decision was emitted.")
                # Codex PermissionRequest reserves updatedInput/updatedPermissions/
                # interrupt. Never emit them or invent an unsupported session grant.
                answered = True
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))
                return 0
            if status != "pending":
                raise RuntimeError("The permission question ended without an answer.")
            time.sleep(0.4)
        raise RuntimeError("The permission question timed out without an answer.")
    except (Exception, KeyboardInterrupt):
        print("VoiceNotify: Permission handoff unavailable. Codex's native approval flow remains available.", file=sys.stderr)
        return 0  # Empty stdout carries no hook decision and never implies permission.
    finally:
        if question_id is not None and not answered:
            try:
                client.cancel_question(question_id, session_id)
            except Exception:
                pass  # One withdrawal attempt only; ambiguous POST outcomes are not retried.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=120)
    options = parser.parse_args()
    if not 1 <= options.timeout <= 3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    sys.exit(run(options.timeout))
