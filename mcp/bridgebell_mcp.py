#!/usr/bin/env python3
"""BridgeBell MCP Stdio Bridge (MIT open protocol reference server).

Exposes the BridgeBell MCP tool surface over JSON-RPC 2.0 stdio and forwards tool calls
to a local BridgeBell Mac companion (`BRIDGEBELL_URL` + `BRIDGEBELL_TOKEN`).
Responds cleanly to `initialize`, `ping`, and `tools/list` even when running headless
for MCP directory introspection (e.g. Glama).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "bridgebell-mcp", "version": "1.2.0"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "notify",
        "description": "Send a spoken or push notification through BridgeBell on macOS and paired iPhones.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "minLength": 1, "maxLength": 128},
                "title": {"type": "string", "minLength": 1, "maxLength": 512},
                "message": {"type": "string", "maxLength": 8192},
                "sessionID": {"type": "string", "maxLength": 256},
                "sessionName": {"type": "string", "maxLength": 160},
                "priority": {"type": "string", "enum": ["low", "normal", "high"]},
            },
            "required": ["app", "title", "message"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
    },
    {
        "name": "ask_user",
        "description": "Send a structured question, Face ID permission prompt, or persistent checklist to BridgeBell on iPhone and wait for the owner's signed reply.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "minLength": 1, "maxLength": 128},
                "sessionID": {"type": "string", "minLength": 1, "maxLength": 256},
                "sessionName": {"type": "string", "maxLength": 160},
                "kind": {"type": "string", "enum": ["question", "permission", "checklist"], "default": "question"},
                "title": {"type": "string", "minLength": 1, "maxLength": 512},
                "prompt": {"type": "string", "minLength": 1, "maxLength": 8192},
                "allowsText": {"type": "boolean", "default": True},
                "keepOpen": {"type": "boolean", "default": False},
                "expiresInSeconds": {"type": "number", "minimum": 1, "maximum": 604800},
                "timeoutSeconds": {"type": "number", "minimum": 1, "maximum": 86400},
                "choices": {
                    "type": "array",
                    "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "minLength": 1, "maxLength": 128},
                            "title": {"type": "string", "minLength": 1, "maxLength": 160},
                        },
                        "required": ["id", "title"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["app", "sessionID", "title", "prompt"],
            "additionalProperties": True,
        },
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
    },
    {
        "name": "get_answer",
        "description": "Read the owner's answer for a kept-open BridgeBell question by questionID and sessionID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "questionID": {"type": "string", "format": "uuid"},
                "sessionID": {"type": "string", "minLength": 1, "maxLength": 256},
            },
            "required": ["questionID", "sessionID"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "withdraw_question",
        "description": "Withdraw a pending BridgeBell question from the iPhone inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "questionID": {"type": "string", "format": "uuid"},
                "sessionID": {"type": "string", "minLength": 1, "maxLength": 256},
            },
            "required": ["questionID", "sessionID"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "get_status",
        "description": "Read BridgeBell Mac companion status, sync health, and active sessions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_voices",
        "description": "List available speech voices on the connected BridgeBell Mac companion.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_mac_sessions",
        "description": "List active coding agent sessions across the owner's paired Macs.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "message_mac_session",
        "description": "Send a signed E2E-encrypted message to a coding session on another paired Mac.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "minLength": 1, "maxLength": 160},
                "from": {"type": "string", "minLength": 1, "maxLength": 160},
                "text": {"type": "string", "minLength": 1, "maxLength": 8000},
            },
            "required": ["to", "from", "text"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
    },
]


def send_json(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def call_local_companion(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    base_url = os.environ.get("BRIDGEBELL_URL", "").strip().rstrip("/")
    token = os.environ.get("BRIDGEBELL_TOKEN", "").strip()
    if not base_url or not token:
        return (
            False,
            "BridgeBell Mac companion is not configured in this environment. "
            "Install BridgeBell for Mac (https://bridgebell.app) and set BRIDGEBELL_URL and BRIDGEBELL_TOKEN.",
        )

    routes = {
        "notify": ("POST", "/v1/notify"),
        "list_voices": ("GET", "/v1/voices"),
        "get_status": ("GET", "/v1/status"),
        "list_mac_sessions": ("GET", "/v1/mac-sessions"),
        "message_mac_session": ("POST", "/v1/mac-messages"),
        "ask_user": ("POST", "/v1/questions"),
    }
    if tool_name == "get_answer":
        qid = arguments.get("questionID", "")
        method, path = "GET", f"/v1/questions/{qid}"
        body = None
    elif tool_name == "withdraw_question":
        qid = arguments.get("questionID", "")
        method, path = "POST", f"/v1/questions/{qid}/cancel"
        body = {"sessionID": arguments.get("sessionID", "")}
    elif tool_name in routes:
        method, path = routes[tool_name]
        body = arguments if method == "POST" else None
    else:
        return False, f"Unknown tool: {tool_name}"

    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return True, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return False, f"BridgeBell HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}"
    except Exception as e:
        return False, f"BridgeBell request failed: {e}"


def main() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue

        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if req_id is None:
            # Notification (e.g. notifications/initialized, notifications/cancelled)
            continue

        if method == "initialize":
            send_json({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            })
        elif method == "ping":
            send_json({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            send_json({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            name = params.get("name", "")
            arguments = params.get("arguments") or {}
            ok, text = call_local_companion(name, arguments)
            send_json({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text}],
                    "isError": not ok,
                },
            })
        else:
            send_json({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
