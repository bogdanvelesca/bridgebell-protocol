#!/usr/bin/env python3
"""BridgeBell Plug-in Module Collectors (`bridgebell.module.v1`).

Writes validated JSON module cards into `~/.bridgebell/modules/*.json` so BridgeBell on Mac
E2E-encrypts and displays them natively on iPhone. API keys stay strictly on this Mac
(read from environment variables or macOS Keychain, never logged or written to module JSON).

Usage:
  python3 adapters/bridgebell_modules.py                 # collect all available providers
  python3 adapters/bridgebell_modules.py elevenlabs meshy quota
  python3 adapters/bridgebell_modules.py --dir /tmp/mods quota
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DIR = Path.home() / ".bridgebell" / "modules"


def iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_from_unix(ts: float | int | None) -> str | None:
    if not ts or ts <= 0:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def keychain_secret(services: list[str], env_vars: list[str]) -> str | None:
    for var in env_vars:
        val = os.environ.get(var, "").strip()
        if val:
            return val
    for svc in services:
        try:
            r = subprocess.run(
                ["security", "find-generic-password", "-s", svc, "-w"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
    return None


def http_get_json(url: str, headers: dict[str, str], timeout: int = 12) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def write_module(out_dir: Path, mod: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{mod['id']}.json"
    tmp = out_dir / f".{mod['id']}.json.tmp"
    tmp.write_text(json.dumps(mod, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


def collect_elevenlabs(out_dir: Path) -> bool:
    key = keychain_secret(
        services=["elevenlabs-api", "elevenlabs", "herald-elevenlabs", "com.velesca.herald.elevenlabs"],
        env_vars=["ELEVENLABS_API_KEY", "XI_API_KEY"],
    )
    if not key:
        return False
    data = http_get_json(
        "https://api.elevenlabs.io/v1/user/subscription",
        headers={"xi-api-key": key, "Accept": "application/json"},
    )
    used = float(data.get("character_count") or 0)
    limit = float(data.get("character_limit") or 0)
    remaining = max(0, int(limit - used))
    pct = round((used / limit) * 100.0, 1) if limit > 0 else 0.0
    tier = str(data.get("tier") or "Subscription").replace("_", " ").title()
    status = str(data.get("status") or "active").lower()
    resets = iso_from_unix(data.get("next_character_count_reset_unix"))

    tone = "bad" if pct >= 90 else ("warn" if pct >= 75 else "good")
    badge_label = "Low credits" if pct >= 90 else (tier if status == "active" else status.title())

    meter: dict[str, Any] = {
        "id": "chars",
        "label": "Monthly characters",
        "used": int(used),
        "limit": int(limit),
        "unit": "chars",
        "percent": min(100.0, max(0.0, pct)),
        "status": "critical" if pct >= 90 else ("warn" if pct >= 75 else "ok"),
    }
    if resets:
        meter["resetsAt"] = resets

    rows = [{"label": "Tier", "value": tier}]
    if data.get("voice_limit") is not None:
        rows.append({"label": "Voice slots", "value": f"{data.get('voice_slots_used', 0)} / {data['voice_limit']}"})
    if data.get("currency"):
        rows.append({"label": "Status", "value": status.title()})

    mod = {
        "schema": "bridgebell.module.v1",
        "id": "elevenlabs",
        "title": "ElevenLabs",
        "subtitle": f"{tier} · Voice & Music",
        "icon": "waveform",
        "accent": "teal",
        "category": "usage",
        "order": 10,
        "updatedAt": iso_now(),
        "staleAfterSeconds": 3600,
        "badge": {"label": badge_label[:28], "tone": tone},
        "meters": [meter],
        "stats": [
            {"id": "remaining", "label": "Remaining", "value": f"{remaining:,}", "detail": "chars left"}
        ],
        "rows": rows[:8],
    }
    write_module(out_dir, mod)
    print(f"[ok] elevenlabs: {int(used):,}/{int(limit):,} chars ({pct}%)")
    return True


def collect_meshy(out_dir: Path) -> bool:
    key = keychain_secret(
        services=["meshy-api", "meshy"],
        env_vars=["MESHY_API_KEY"],
    )
    if not key:
        return False
    base = os.environ.get("MESHY_API_BASE", "https://api.meshy.ai").rstrip("/")
    data = http_get_json(
        f"{base}/openapi/v1/balance",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    balance = int(data.get("balance") or 0)
    tone = "bad" if balance < 25 else ("warn" if balance < 100 else "good")
    badge_label = "Low credits" if balance < 25 else ("Running low" if balance < 100 else "Ready")

    mod = {
        "schema": "bridgebell.module.v1",
        "id": "meshy",
        "title": "Meshy 3D",
        "subtitle": "3D Mesh & Texture Credits",
        "icon": "cube.transparent",
        "accent": "purple",
        "category": "credits",
        "order": 20,
        "updatedAt": iso_now(),
        "staleAfterSeconds": 3600,
        "badge": {"label": badge_label, "tone": tone},
        "stats": [
            {"id": "balance", "label": "Credits", "value": f"{balance:,}", "detail": "available"}
        ],
        "rows": [
            {"label": "Endpoint", "value": "api.meshy.ai"},
            {"label": "Status", "value": badge_label},
        ],
    }
    write_module(out_dir, mod)
    print(f"[ok] meshy: {balance:,} credits")
    return True


def collect_studio_quota(out_dir: Path) -> bool:
    state_path = Path.home() / ".studio-quota-state.json"
    if not state_path.is_file():
        return False
    doc = json.loads(state_path.read_text(encoding="utf-8"))
    buckets = doc.get("buckets") or {}
    if not buckets:
        return False

    now_ts = datetime.now(timezone.utc).timestamp()
    ready_count = 0
    rows: list[dict[str, str]] = []
    for name, info in sorted(buckets.items()):
        if not isinstance(info, dict):
            continue
        until = info.get("cooldown_until") or info.get("exhausted_until") or 0
        try:
            until_ts = float(until)
        except (TypeError, ValueError):
            until_ts = 0.0
        if until_ts > now_ts:
            mins = max(1, int((until_ts - now_ts) / 60))
            state_str = f"Cooldown ({mins}m)"
        else:
            ready_count += 1
            state_str = "Ready"
        rows.append({"label": str(name)[:40], "value": state_str})

    total = len(rows)
    if total == 0:
        return False
    pct = round(((total - ready_count) / total) * 100.0, 1)
    tone = "bad" if ready_count == 0 else ("warn" if ready_count < total else "good")

    mod = {
        "schema": "bridgebell.module.v1",
        "id": "studio-quota",
        "title": "Model Buckets",
        "subtitle": "Studio Quota Router",
        "icon": "dial.medium",
        "accent": "signal",
        "category": "quota",
        "order": 30,
        "updatedAt": iso_now(),
        "staleAfterSeconds": 1800,
        "badge": {"label": f"{ready_count}/{total} ready", "tone": tone},
        "stats": [
            {"id": "ready", "label": "Available", "value": f"{ready_count}/{total}", "detail": "model buckets"}
        ],
        "rows": rows[:8],
    }
    write_module(out_dir, mod)
    print(f"[ok] studio-quota: {ready_count}/{total} ready ({pct}% cooled down)")
    return True


COLLECTORS = {
    "elevenlabs": collect_elevenlabs,
    "meshy": collect_meshy,
    "quota": collect_studio_quota,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect live subscription/quota modules for BridgeBell.")
    parser.add_argument("targets", nargs="*", help=f"Subset of {list(COLLECTORS.keys())} (default: all)")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR, help="Output directory (default: ~/.bridgebell/modules)")
    args = parser.parse_args()

    selected = args.targets or list(COLLECTORS.keys())
    ran = 0
    for name in selected:
        fn = COLLECTORS.get(name)
        if not fn:
            print(f"[warn] unknown collector: {name}", file=sys.stderr)
            continue
        try:
            if fn(args.dir):
                ran += 1
            else:
                print(f"[skip] {name}: credentials or local state not present on this Mac")
        except Exception as e:
            print(f"[err] {name}: {e}", file=sys.stderr)
    print(f"Updated {ran} module(s) in {args.dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
