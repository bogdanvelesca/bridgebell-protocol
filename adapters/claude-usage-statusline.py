#!/usr/bin/python3 -I
"""Claude Code status line that hands the /usage limits to Helm.

Claude Code runs this after each turn with the session's JSON on stdin. Its `rate_limits` holds what /usage
shows: the 5-hour session and the weekly limit, each a used percentage and a reset time (Unix seconds). This
writes them to ~/Library/Application Support/VoiceNotify/ClaudeUsage/usage.json, where Helm's ClaudeUsageMonitor
picks them up for the Mac and the phone, and prints one short line under the prompt.

Installed as `statusLine` in ~/.claude/settings.json (owner, 2026-11-07: "how the /usage command is in claude
i want those stats in helm"). Standard library only; never fails the status line.
"""
import json
import os
import sys
import tempfile
import time

FOLDER = os.path.expanduser("~/Library/Application Support/VoiceNotify/ClaudeUsage")


def limit(value):
    if not isinstance(value, dict) or not isinstance(value.get("used_percentage"), (int, float)):
        return None
    out = {"usedPercent": float(value["used_percentage"])}
    if isinstance(value.get("resets_at"), (int, float)):
        out["resetsAt"] = float(value["resets_at"])
    return out


def save(usage):
    os.makedirs(FOLDER, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=FOLDER, suffix=".tmp")
    with os.fdopen(handle, "w") as file:
        json.dump(usage, file)
    os.replace(temp, os.path.join(FOLDER, "usage.json"))


def main():
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    limits = data.get("rate_limits") or {}
    session, week = limit(limits.get("five_hour")), limit(limits.get("seven_day"))
    parts = []
    if session or week:
        usage = {"updatedAt": time.time(), "model": (data.get("model") or {}).get("display_name")}
        if session:
            usage["session"] = session
            parts.append(f"5h {session['usedPercent']:.0f}%")
        if week:
            usage["week"] = week
            parts.append(f"week {week['usedPercent']:.0f}%")
        try:
            save(usage)
        except OSError:
            pass
    name = (data.get("model") or {}).get("display_name")
    print(" · ".join(([name] if name else []) + parts))


if __name__ == "__main__":
    main()
