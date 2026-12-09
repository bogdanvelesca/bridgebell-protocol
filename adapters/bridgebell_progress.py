#!/usr/bin/env python3
"""Universal BridgeBell Progress adapter, sync engine, and drift checker.

Zero third-party dependencies (Python 3.9+ stdlib only). Works on any repository
regardless of roadmap format:
  - Markdown milestones / roadmaps / plans / TODOs (ROADMAP.md, MILESTONES.md,
    docs/plan/PLAN.md, PLAN.md, TODO.md, TASKS.md, or custom files)
  - Spec Kit repositories (specs/*/tasks.md + specs/*/spec.md)
  - GitHub Milestones & Issues (opt-in via `gh` CLI)
  - Custom JSON / agent-maintained `.helm/board.json`

Reads the repo's real source-of-truth files, compiles an atomic schema-valid
`.helm/board.json` (Helm format v1), registers the project in
`~/.config/helm/workspace.json` so BridgeBell on Mac publishes it to iPhone,
and catches both source-vs-board drift and git-vs-plan truth drift.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HELM_VERSION = 1
MAX_BOARD_BYTES = 1024 * 1024
MAX_TITLE_LEN = 120
MAX_TEXT_LEN = 300
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")

VALID_STATUSES = {
    "todo",
    "doing",
    "waiting-owner",
    "blocked",
    "parked",
    "done",
    "dropped",
}
VALID_RAG = {"green", "amber", "red"}
DEFAULT_LADDER = ["concept", "prototype", "build", "beta", "live"]

STATUS_SYNONYMS = {
    "todo": "todo",
    "to-do": "todo",
    "open": "todo",
    "planned": "todo",
    "pending": "todo",
    "queued": "todo",
    "next": "todo",
    "doing": "doing",
    "running": "doing",
    "in-progress": "doing",
    "in_progress": "doing",
    "in progress": "doing",
    "active": "doing",
    "started": "doing",
    "wip": "doing",
    "review": "doing",
    "in-review": "doing",
    "waiting-owner": "waiting-owner",
    "waiting_owner": "waiting-owner",
    "waiting": "waiting-owner",
    "needs-owner": "waiting-owner",
    "blocked": "blocked",
    "parked": "parked",
    "deferred": "parked",
    "paused": "parked",
    "later": "parked",
    "done": "done",
    "complete": "done",
    "completed": "done",
    "finished": "done",
    "shipped": "done",
    "landed": "done",
    "verified": "done",
    "accepted": "done",
    "closed": "done",
    "dropped": "dropped",
    "cancelled": "dropped",
    "canceled": "dropped",
    "superseded": "dropped",
    "wontfix": "dropped",
}

WELL_KNOWN_MARKDOWN = [
    ("milestones", "docs/MILESTONES.md"),
    ("milestones", "MILESTONES.md"),
    ("roadmap", "docs/ROADMAP.md"),
    ("roadmap", "ROADMAP.md"),
    ("plan", "docs/plan/PLAN.md"),
    ("plan", "PLAN.md"),
    ("todo", "TODO.md"),
    ("todo", "docs/TODO.md"),
    ("tasks", "TASKS.md"),
    ("tasks", "docs/TASKS.md"),
]

HOOK_MARKER_START = "# >>> bridgebell-progress-sync >>>"
HOOK_MARKER_END = "# <<< bridgebell-progress-sync <<<"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(text: str, limit: int = MAX_TEXT_LEN) -> str:
    """Strip basic Markdown/ANSI formatting and clamp length per Helm v1 spec."""
    s = re.sub(r"\x1b\[[0-9;]*m", "", text or "")
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_]+)__", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = " ".join(s.split()).strip()
    if len(s) > limit:
        return s[: max(1, limit - 1)].rstrip() + "…"
    return s


def slug_id(raw: str, fallback: str = "item") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (raw or "").strip()).strip("-.")
    if not cleaned:
        cleaned = fallback
    return cleaned[:64]


def unique_id(base: str, used: set[str]) -> str:
    candidate = slug_id(base)
    if candidate not in used:
        used.add(candidate)
        return candidate
    idx = 2
    while True:
        suffix = f"-{idx}"
        trimmed = candidate[: 64 - len(suffix)] + suffix
        if trimmed not in used:
            used.add(trimmed)
            return trimmed
        idx += 1


def normalize_status(word: str | None) -> tuple[str, str | None]:
    """Map status word to Helm v1 status enum + optional note ('next'/'planned')."""
    if not word:
        return "todo", None
    raw = word.strip().lower().strip("[]():;.,")
    if raw in ("next", "planned"):
        return "todo", raw
    if raw == "review":
        return "doing", "in review"
    return STATUS_SYNONYMS.get(raw, "todo"), None


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def run_git(repo: Path, args: list[str], timeout: float = 15.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def detect_sources(repo: Path) -> list[dict[str, Any]]:
    """Auto-detect roadmap/milestone/task sources inside `repo`."""
    detected: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for role, rel in WELL_KNOWN_MARKDOWN:
        candidate = repo / rel
        if candidate.is_file() and rel not in seen_paths:
            seen_paths.add(rel)
            detected.append({"type": "markdown", "path": rel, "role": role})

    spec_tasks = sorted(
        str(Path(p).relative_to(repo))
        for p in glob.glob(str(repo / "specs" / "*" / "tasks.md"))
        if Path(p).is_file()
    )
    if spec_tasks:
        detected.append({"type": "speckit", "glob": "specs/*/tasks.md", "matches": spec_tasks})

    return detected


def _parse_status_hint(text: str) -> tuple[str | None, str | None, str]:
    """Extract explicit status badge/suffix from a heading or task title."""
    # Match trailing [status] or (status) or — status
    m = re.search(r"\[([A-Za-z_ -]{2,20})\]\s*$", text)
    if m:
        key = m.group(1).strip().lower()
        if key in STATUS_SYNONYMS:
            st, note = normalize_status(key)
            return st, note, text[: m.start()].strip()
    m = re.search(r"(?:\s+[—–-]\s+|\s+·\s+)([A-Za-z_-]{2,20})\s*$", text)
    if m:
        key = m.group(1).strip().lower()
        if key in STATUS_SYNONYMS:
            st, note = normalize_status(key)
            return st, note, text[: m.start()].strip()
    return None, None, text


def _extract_task_id(text: str) -> tuple[str | None, str]:
    """Extract leading task ID like 'AB-01 · Title', 'T012: Title', or '#42 Title'."""
    m = re.match(
        r"^(?:`?)([A-Z][A-Z0-9]{0,8}[-_]\d+[A-Za-z0-9-]*|[Tt]\d{2,5}|#\d+)(?:`?)\s*(?:[·:—–-]\s*|\s+)(.+)$",
        text.strip(),
    )
    if m:
        return m.group(1).lstrip("#"), m.group(2).strip()
    return None, text.strip()


def _rollup_status(children: list[dict[str, Any]], explicit: str | None = None) -> str:
    if explicit and explicit in VALID_STATUSES:
        # If every non-dropped child is done, honour completion even if heading lagged.
        active = [c for c in children if c["status"] != "dropped"]
        if active and all(c["status"] == "done" for c in active):
            return "done"
        return explicit
    active = [c for c in children if c["status"] != "dropped"]
    if not active:
        return "done" if children else "todo"
    statuses = {c["status"] for c in active}
    if statuses == {"done"}:
        return "done"
    if "waiting-owner" in statuses:
        return "waiting-owner"
    if "blocked" in statuses:
        return "blocked"
    if "doing" in statuses or ("done" in statuses and ("todo" in statuses or "parked" in statuses)):
        return "doing"
    if statuses == {"parked"}:
        return "parked"
    return "todo"


def parse_markdown_file(path: Path, rel_path: str) -> dict[str, Any]:
    """Parse any Markdown checklist / milestone / roadmap / table file into Helm plan items."""
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    milestones: list[dict[str, Any]] = []
    current_group: dict[str, Any] | None = None
    last_item: dict[str, Any] | None = None
    in_fence = False
    used_group_ids: set[str] = set()
    used_child_ids: set[str] = set()
    summary: str | None = None
    now_lines: list[str] = []

    def ensure_default_group() -> dict[str, Any]:
        nonlocal current_group
        if current_group is None:
            stem = Path(rel_path).stem.replace("-", " ").replace("_", " ").title()
            gid = unique_id(f"M-{stem}", used_group_ids)
            current_group = {
                "id": gid,
                "title": clean_text(stem, MAX_TITLE_LEN),
                "kind": "milestone",
                "status": "todo",
                "_explicit_status": None,
                "children": [],
            }
            milestones.append(current_group)
        return current_group

    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            idx += 1
            continue
        if in_fence:
            idx += 1
            continue

        # Capture optional metadata lines (`Now: ...`, `Summary: ...`)
        m_meta = re.match(r"^(?:\*\*)?(Now|Summary)(?:\*\*)?:\s*(.+)$", stripped, re.IGNORECASE)
        if m_meta:
            k = m_meta.group(1).lower()
            v = clean_text(m_meta.group(2), MAX_TEXT_LEN)
            if k == "now" and v:
                now_lines.append(v)
            elif k == "summary" and v and not summary:
                summary = v
            idx += 1
            continue

        # Capture `Why:` / `Done when:` lines for the active milestone or task
        m_reason = re.match(r"^(?:[-*+]\s*)?(?:\*\*)?(Why|Done\s+when)(?:\*\*)?:\s*(.+)$", stripped, re.IGNORECASE)
        if m_reason and last_item is not None:
            rk = m_reason.group(1).lower()
            rv = clean_text(m_reason.group(2), MAX_TEXT_LEN)
            if rv:
                field = "why" if rk == "why" else "done_when"
                if field not in last_item:
                    last_item[field] = rv
            idx += 1
            continue

        # Headings (## or ###)
        m_head = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if m_head:
            level = len(m_head.group(1))
            htext = m_head.group(2).strip()
            if level == 1:
                idx += 1
                continue
            status_hint, note_hint, rest = _parse_status_hint(htext)
            tid, title_text = _extract_task_id(rest)
            # Check if next non-empty line is `Status: <word>`
            look = idx + 1
            while look < len(lines) and not lines[look].strip():
                look += 1
            if look < len(lines):
                m_st = re.match(r"^(?:[-*]\s*)?(?:\*\*)?Status(?:\*\*)?:\s*([A-Za-z_-]+)", lines[look].strip(), re.IGNORECASE)
                if m_st and not status_hint:
                    status_hint, note_hint = normalize_status(m_st.group(1))

            # If this is a task-ID heading (e.g. `### GS-04 · Foo`) and a parent milestone exists, attach as child
            if tid and level >= 3 and current_group is not None:
                cid = unique_id(tid, used_child_ids)
                item: dict[str, Any] = {
                    "id": cid,
                    "title": clean_text(title_text, MAX_TITLE_LEN),
                    "kind": "task",
                    "status": status_hint or "todo",
                }
                if note_hint:
                    item["note"] = note_hint
                current_group["children"].append(item)
                last_item = item
            else:
                gid = unique_id(tid or f"M-{len(milestones) + 1}-{title_text[:28]}", used_group_ids)
                grp: dict[str, Any] = {
                    "id": gid,
                    "title": clean_text(title_text, MAX_TITLE_LEN),
                    "kind": "milestone",
                    "status": status_hint or "todo",
                    "_explicit_status": status_hint,
                    "children": [],
                }
                if note_hint:
                    grp["note"] = note_hint
                milestones.append(grp)
                current_group = grp
                last_item = grp
            idx += 1
            continue

        # Checkbox list items: `- [x] ...`, `- [ ] ...`, `- [~] ...`, `- [?] ...`, `* [x] ...`, `1. [x] ...`
        m_cb = re.match(r"^(?:[-*+]|\d+\.)\s+\[([ xX~?!/-])\]\s+(.+)$", stripped)
        if m_cb:
            box = m_cb.group(1).lower()
            body = m_cb.group(2).strip()
            box_status = {
                "x": "done",
                "~": "doing",
                "/": "doing",
                "?": "waiting-owner",
                "!": "blocked",
                "-": "dropped",
                " ": "todo",
            }.get(box, "todo")
            status_hint, note_hint, rest = _parse_status_hint(body)
            tid, title_text = _extract_task_id(rest)
            grp = ensure_default_group()
            cid = unique_id(tid or f"{grp['id']}-{len(grp['children']) + 1}", used_child_ids)
            item = {
                "id": cid,
                "title": clean_text(title_text, MAX_TITLE_LEN),
                "kind": "task",
                "status": status_hint if (box == " " and status_hint) else box_status,
            }
            if note_hint:
                item["note"] = note_hint
            grp["children"].append(item)
            last_item = item
            idx += 1
            continue

        # Markdown status tables (`| ID | Title | Status |`)
        if stripped.startswith("|") and idx + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|?$", lines[idx + 1].strip()):
            headers = [c.strip().lower() for c in stripped.strip("|").split("|")]
            status_col = next((i for i, h in enumerate(headers) if "status" in h or "state" in h), None)
            if status_col is not None and len(headers) >= 2:
                id_col = next((i for i, h in enumerate(headers) if h in ("id", "task", "key", "item")), 0)
                title_col = next((i for i, h in enumerate(headers) if i not in (id_col, status_col) and any(w in h for w in ("title", "name", "desc", "work", "summary", "feature"))), None)
                if title_col is None:
                    title_col = 1 if id_col == 0 and status_col != 1 else (0 if status_col != 0 else 1)
                idx += 2
                grp = ensure_default_group()
                while idx < len(lines) and lines[idx].strip().startswith("|"):
                    cells = [c.strip() for c in lines[idx].strip().strip("|").split("|")]
                    if len(cells) > max(id_col, title_col, status_col):
                        raw_id = clean_text(cells[id_col], 64)
                        raw_title = clean_text(cells[title_col], MAX_TITLE_LEN)
                        st, note_hint = normalize_status(clean_text(cells[status_col], 32))
                        if raw_title and raw_title != "---":
                            cid = unique_id(raw_id or f"{grp['id']}-{len(grp['children']) + 1}", used_child_ids)
                            row_item: dict[str, Any] = {
                                "id": cid,
                                "title": raw_title,
                                "kind": "task",
                                "status": st,
                            }
                            if note_hint:
                                row_item["note"] = note_hint
                            grp["children"].append(row_item)
                    idx += 1
                continue

        idx += 1

    # Drop empty decorative headings (e.g. "## Overview" with no tasks and no explicit status)
    cleaned: list[dict[str, Any]] = []
    for m in milestones:
        explicit = m.pop("_explicit_status", None)
        if not m["children"] and explicit is None:
            continue
        m["status"] = _rollup_status(m["children"], explicit)
        if not m["children"]:
            m.pop("children", None)
        cleaned.append(m)

    return {"plan": cleaned, "summary": summary, "now": now_lines}


def parse_speckit(repo: Path, pattern: str = "specs/*/tasks.md") -> dict[str, Any]:
    """Parse Spec Kit feature folders (`specs/<feature>/tasks.md`) into milestones."""
    plan: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for match in sorted(glob.glob(str(repo / pattern))):
        task_file = Path(match)
        if not task_file.is_file():
            continue
        feature_dir = task_file.parent
        feature_name = feature_dir.name
        title = feature_name.replace("-", " ").replace("_", " ").strip()
        spec_file = feature_dir / "spec.md"
        if spec_file.is_file():
            for line in spec_file.read_text(encoding="utf-8", errors="replace").splitlines()[:10]:
                m = re.match(r"^#\s+(?:Feature Specification:\s*)?(.+)$", line.strip())
                if m:
                    title = clean_text(m.group(1), MAX_TITLE_LEN)
                    break

        parsed = parse_markdown_file(task_file, str(task_file.relative_to(repo)))
        children: list[dict[str, Any]] = []
        for node in parsed["plan"]:
            if node.get("children"):
                children.extend(node["children"])
            else:
                children.append(node)
        if not children:
            continue
        mid = unique_id(f"spec-{feature_name}", used_ids)
        plan.append(
            {
                "id": mid,
                "title": clean_text(title, MAX_TITLE_LEN),
                "kind": "milestone",
                "status": _rollup_status(children),
                "children": children,
            }
        )
    return {"plan": plan, "summary": None, "now": []}


def parse_github_milestones(repo: Path) -> dict[str, Any]:
    """Optional adapter: fetch GitHub Milestones + Issues using local `gh` CLI."""
    try:
        proc = subprocess.run(
            [
                "gh",
                "issue",
                "list",
                "--state",
                "all",
                "--limit",
                "200",
                "--json",
                "number,title,state,milestone,labels",
            ],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode != 0:
            return {"plan": [], "summary": None, "now": [], "warning": f"gh issue list failed: {proc.stderr.strip()[:160]}"}
        issues = json.loads(proc.stdout or "[]")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {"plan": [], "summary": None, "now": [], "warning": f"gh adapter error: {exc}"}

    by_milestone: dict[str, list[dict[str, Any]]] = {}
    for issue in issues:
        ms = (issue.get("milestone") or {}).get("title") or "Backlog"
        labels = {str(lb.get("name", "")).lower() for lb in (issue.get("labels") or [])}
        if str(issue.get("state", "")).upper() == "CLOSED":
            st = "done"
        elif "blocked" in labels:
            st = "blocked"
        elif "in-progress" in labels or "doing" in labels or "wip" in labels:
            st = "doing"
        else:
            st = "todo"
        by_milestone.setdefault(ms, []).append(
            {
                "id": f"GH-{issue['number']}",
                "title": clean_text(str(issue.get("title", "")), MAX_TITLE_LEN),
                "kind": "task",
                "status": st,
            }
        )

    used_ids: set[str] = set()
    plan: list[dict[str, Any]] = []
    for ms_title, children in by_milestone.items():
        plan.append(
            {
                "id": unique_id(f"ms-{ms_title}", used_ids),
                "title": clean_text(ms_title, MAX_TITLE_LEN),
                "kind": "milestone",
                "status": _rollup_status(children),
                "children": children,
            }
        )
    return {"plan": plan, "summary": None, "now": []}


def compute_sources_digest(repo: Path, sources: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Stable SHA-256 digest over all local source files used to build board.json."""
    h = hashlib.sha256()
    tracked_files: list[str] = []
    for src in sources:
        stype = src.get("type")
        if stype == "markdown" and src.get("path"):
            p = repo / src["path"]
            tracked_files.append(src["path"])
            h.update(f"md:{src['path']}\0".encode("utf-8"))
            if p.is_file():
                h.update(p.read_bytes())
        elif stype == "speckit":
            pattern = src.get("glob", "specs/*/tasks.md")
            for match in sorted(glob.glob(str(repo / pattern))):
                rel = str(Path(match).relative_to(repo))
                tracked_files.append(rel)
                h.update(f"spec:{rel}\0".encode("utf-8"))
                h.update(Path(match).read_bytes())
        elif stype == "github-milestones":
            h.update(b"gh:milestones\0")
    return h.hexdigest()[:16], sorted(set(tracked_files))


def iter_leaf_tasks(plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    leaves: list[dict[str, Any]] = []
    for node in plan:
        children = node.get("children") or []
        if children:
            leaves.extend(iter_leaf_tasks(children))
        else:
            leaves.append(node)
    return leaves


def plan_completion(plan: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Return (done, open_total, percent) matching BridgeBell iPhone PhoneProgressView math."""
    done = doing = todo = 0
    for item in iter_leaf_tasks(plan):
        st = item.get("status", "todo")
        note = item.get("note")
        if st == "dropped" or (st == "todo" and note == "planned"):
            continue
        if st == "done":
            done += 1
        elif st in ("doing", "blocked", "waiting-owner"):
            doing += 1
        elif st == "todo":
            todo += 1
    total = done + doing + todo
    pct = int(round((done / total) * 100.0)) if total > 0 else 0
    return done, total, pct


def git_truth_audit(
    repo: Path,
    plan: list[dict[str, Any]],
    tracked_files: list[str],
    stale_commits: int = 10,
) -> list[str]:
    """Detect drift between git history and the roadmap/board."""
    if not (repo / ".git").exists():
        return []
    warnings: list[str] = []

    # 1. Check for open tasks whose explicit task ID already appears in recent commit subjects.
    rc, log_out = run_git(repo, ["log", "-n", "120", "--no-merges", "--format=%h\t%s"])
    if rc == 0 and log_out.strip():
        commits = [line.split("\t", 1) for line in log_out.splitlines() if "\t" in line]
        # Only audit explicit task-like IDs (e.g. GS-14, T012, GH-42), not synthetic M-1-1 IDs
        explicit_id_re = re.compile(r"^(?:[A-Z]{2,8}[-_]\d+[A-Za-z0-9-]*|[Tt]\d{2,5})$")
        for item in iter_leaf_tasks(plan):
            if item.get("status") not in ("todo", "doing"):
                continue
            tid = str(item.get("id", ""))
            if not explicit_id_re.match(tid):
                continue
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(tid)}(?![A-Za-z0-9])")
            hit = next((sha for sha, subj in commits if pat.search(subj)), None)
            if hit:
                warnings.append(
                    f"Possible drift: {tid} ('{item.get('title', '')[:60]}') is '{item.get('status')}' "
                    f"but commit {hit} references {tid}."
                )

    # 2. Check if many commits landed after the last roadmap/board edit.
    check_paths = [p for p in tracked_files if (repo / p).exists()]
    if (repo / ".helm" / "board.json").exists():
        check_paths.append(".helm/board.json")
    if check_paths and stale_commits > 0:
        rc_last, last_sha = run_git(repo, ["log", "-n", "1", "--format=%H", "--", *check_paths])
        last_sha = last_sha.strip()
        if rc_last == 0 and last_sha:
            rc_cnt, cnt_out = run_git(repo, ["rev-list", "--count", "--no-merges", f"{last_sha}..HEAD"])
            if rc_cnt == 0 and cnt_out.strip().isdigit():
                ahead = int(cnt_out.strip())
                if ahead >= stale_commits:
                    warnings.append(
                        f"Roadmap may be stale: {ahead} commits landed since progress files were last updated."
                    )

    return warnings[:15]


def validate_board(board: dict[str, Any], raw_bytes: int | None = None) -> list[str]:
    """Validate `.helm/board.json` against Helm format v1 rules."""
    errors: list[str] = []
    if raw_bytes is not None and raw_bytes > MAX_BOARD_BYTES:
        errors.append(f"board.json exceeds 1 MB limit ({raw_bytes} bytes)")
    if board.get("helm") != HELM_VERSION:
        errors.append(f"helm must be {HELM_VERSION}, got {board.get('helm')!r}")
    for req in ("id", "title", "updated"):
        if not isinstance(board.get(req), str) or not board[req].strip():
            errors.append(f"missing or empty required string '{req}'")
    if isinstance(board.get("id"), str) and not ID_RE.match(board["id"]):
        errors.append(f"id '{board['id']}' does not match {ID_RE.pattern}")
    if isinstance(board.get("updated"), str) and not TIME_RE.match(board["updated"]):
        errors.append(f"updated '{board['updated']}' is not RFC 3339 UTC with Z suffix")

    phase = board.get("phase")
    if not isinstance(phase, dict):
        errors.append("phase object is required for BridgeBell Progress rendering")
    else:
        ladder = phase.get("ladder")
        current = phase.get("current")
        if not isinstance(ladder, list) or not ladder:
            errors.append("phase.ladder must be a non-empty array of strings")
        if not isinstance(current, str) or not current:
            errors.append("phase.current must be a non-empty string")
        elif isinstance(ladder, list) and current not in ladder:
            errors.append(f"phase.current '{current}' is not in phase.ladder {ladder}")

    health = board.get("health")
    if health is not None:
        if not isinstance(health, dict) or health.get("state") not in VALID_RAG:
            errors.append(f"health.state must be one of {sorted(VALID_RAG)}")

    def check_items(items: Any, path: str) -> None:
        if not isinstance(items, list):
            errors.append(f"{path} must be an array")
            return
        seen: set[str] = set()
        for i, item in enumerate(items):
            p = f"{path}[{i}]"
            if not isinstance(item, dict):
                errors.append(f"{p} must be an object")
                continue
            iid = item.get("id")
            if not isinstance(iid, str) or not ID_RE.match(iid):
                errors.append(f"{p}.id invalid: {iid!r}")
            elif iid in seen:
                errors.append(f"{p}.id duplicate sibling '{iid}'")
            else:
                seen.add(iid)
            if not isinstance(item.get("title"), str) or not item["title"].strip():
                errors.append(f"{p}.title must be non-empty")
            if item.get("status") not in VALID_STATUSES:
                errors.append(f"{p}.status '{item.get('status')}' not in {sorted(VALID_STATUSES)}")
            if "children" in item:
                check_items(item["children"], f"{p}.children")

    if "plan" in board:
        check_items(board["plan"], "plan")

    return errors


def register_in_workspace(repo: Path, workspace_file: Path | None = None) -> tuple[bool, Path]:
    """Add `repo` to ~/.config/helm/workspace.json watchedFolders so BridgeBell Mac sees it."""
    cfg_path = workspace_file or (Path.home() / ".config" / "helm" / "workspace.json")
    data: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    watched = list(data.get("watchedFolders") or [])
    resolved = str(repo.resolve())
    normalized_existing = {str(Path(os.path.expanduser(p)).resolve()) for p in watched}
    changed = False
    if resolved not in normalized_existing:
        watched.append(resolved)
        data["watchedFolders"] = watched
        changed = True
    if "enableRoadmapMonitor" not in data:
        data["enableRoadmapMonitor"] = True
        changed = True
    if changed or not cfg_path.exists():
        atomic_write_json(cfg_path, data)
    return changed, cfg_path


def load_config(repo: Path) -> dict[str, Any]:
    cfg_path = repo / ".helm" / "progress-sources.json"
    if cfg_path.is_file():
        return json.loads(cfg_path.read_text(encoding="utf-8"))
    return {
        "version": 1,
        "id": slug_id(repo.name.lower()),
        "title": repo.name,
        "phase": {"current": "build", "ladder": DEFAULT_LADDER},
        "sources": detect_sources(repo),
        "stale_commits": 10,
    }


def build_board(
    repo: Path,
    cfg: dict[str, Any],
    existing_board: dict[str, Any] | None = None,
    run_git_audit: bool = True,
) -> tuple[dict[str, Any], list[str], str]:
    sources = cfg.get("sources") or []
    plan: list[dict[str, Any]] = []
    summary: str | None = cfg.get("summary")
    now_lines: list[str] = []
    adapter_warnings: list[str] = []

    for src in sources:
        stype = src.get("type")
        if stype == "markdown" and src.get("path"):
            p = repo / src["path"]
            if p.is_file():
                res = parse_markdown_file(p, src["path"])
                plan.extend(res["plan"])
                if not summary and res.get("summary"):
                    summary = res["summary"]
                now_lines.extend(res.get("now") or [])
            else:
                adapter_warnings.append(f"Configured markdown source missing: {src['path']}")
        elif stype == "speckit":
            res = parse_speckit(repo, src.get("glob", "specs/*/tasks.md"))
            plan.extend(res["plan"])
        elif stype == "github-milestones":
            res = parse_github_milestones(repo)
            plan.extend(res["plan"])
            if res.get("warning"):
                adapter_warnings.append(res["warning"])

    # Deduplicate top-level milestone IDs across multiple sources
    seen_top: set[str] = set()
    for node in plan:
        node["id"] = unique_id(node["id"], seen_top)

    digest, tracked_files = compute_sources_digest(repo, sources)
    drift_warnings = (
        git_truth_audit(repo, plan, tracked_files, stale_commits=int(cfg.get("stale_commits", 10)))
        if run_git_audit
        else []
    )

    existing = existing_board or {}
    phase = cfg.get("phase") or existing.get("phase") or {"current": "build", "ladder": DEFAULT_LADDER}
    now_str = utc_now()

    board: dict[str, Any] = {
        "helm": HELM_VERSION,
        "id": slug_id(cfg.get("id") or existing.get("id") or repo.name.lower()),
        "title": clean_text(cfg.get("title") or existing.get("title") or repo.name, MAX_TITLE_LEN),
        "updated": now_str,
    }
    if summary or existing.get("summary"):
        board["summary"] = clean_text(summary or existing["summary"], MAX_TEXT_LEN)
    board["phase"] = phase
    if cfg.get("health") or existing.get("health"):
        board["health"] = cfg.get("health") or existing["health"]
    board["plan"] = plan

    for passthrough in ("tracks", "decisions", "risks"):
        if passthrough in existing and existing[passthrough]:
            board[passthrough] = existing[passthrough]

    if now_lines:
        nnl = dict(existing.get("now_next_later") or {})
        nnl["now"] = now_lines[:5]
        board["now_next_later"] = nnl
    elif existing.get("now_next_later"):
        board["now_next_later"] = existing["now_next_later"]

    all_notes = adapter_warnings + drift_warnings
    if all_notes:
        board["notes"] = [clean_text(n, MAX_TEXT_LEN) for n in all_notes[:20]]

    board["x-sync"] = {
        "tool": "bridgebell_progress.py",
        "sourcesDigest": digest,
        "trackedFiles": tracked_files,
    }
    return board, all_notes, digest


def cmd_detect(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    detected = detect_sources(repo)
    print(json.dumps({"repo": str(repo), "detected": detected}, indent=2))
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    cfg_path = repo / ".helm" / "progress-sources.json"
    board_path = repo / ".helm" / "board.json"

    if cfg_path.is_file() and not args.force:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    else:
        sources = detect_sources(repo)
        if args.source:
            for sp in args.source:
                sources.append({"type": "markdown", "path": sp, "role": "custom"})
        if args.github:
            sources.append({"type": "github-milestones"})
        cfg = {
            "version": 1,
            "id": slug_id(args.id or repo.name.lower()),
            "title": args.title or repo.name,
            "phase": {"current": args.phase, "ladder": DEFAULT_LADDER},
            "sources": sources,
            "stale_commits": 10,
        }
        atomic_write_json(cfg_path, cfg)

    existing = json.loads(board_path.read_text(encoding="utf-8")) if board_path.is_file() else None
    board, warnings, _ = build_board(repo, cfg, existing_board=existing, run_git_audit=True)
    errors = validate_board(board)
    if errors:
        for e in errors:
            print(f"SCHEMA ERROR: {e}", file=sys.stderr)
        return 1

    atomic_write_json(board_path, board)
    done, total, pct = plan_completion(board.get("plan", []))
    print(f"Wrote {board_path.relative_to(repo)} ({done}/{total} tasks done · {pct}%)")

    if not args.no_register:
        added, ws_path = register_in_workspace(repo)
        verb = "Registered" if added else "Already registered"
        print(f"{verb} in {ws_path}")

    for w in warnings:
        print(f"WARNING: {w}")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    cfg = load_config(repo)
    board_path = repo / ".helm" / "board.json"
    existing = json.loads(board_path.read_text(encoding="utf-8")) if board_path.is_file() else None

    if args.if_changed and existing:
        digest, _ = compute_sources_digest(repo, cfg.get("sources") or [])
        prev_digest = (existing.get("x-sync") or {}).get("sourcesDigest")
        if digest == prev_digest:
            return 0

    board, warnings, _ = build_board(repo, cfg, existing_board=existing, run_git_audit=not args.no_git_audit)
    errors = validate_board(board)
    if errors:
        for e in errors:
            print(f"SCHEMA ERROR: {e}", file=sys.stderr)
        return 1

    atomic_write_json(board_path, board)
    done, total, pct = plan_completion(board.get("plan", []))
    print(f"Synced {board_path.relative_to(repo)} ({done}/{total} tasks done · {pct}%)")
    for w in warnings:
        print(f"NOTE: {w}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    board_path = repo / ".helm" / "board.json"
    if not board_path.is_file():
        print("FAIL: .helm/board.json does not exist (run 'init')", file=sys.stderr)
        return 1

    raw = board_path.read_bytes()
    try:
        board = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"FAIL: .helm/board.json invalid JSON: {exc}", file=sys.stderr)
        return 1

    issues = validate_board(board, raw_bytes=len(raw))

    cfg_path = repo / ".helm" / "progress-sources.json"
    cfg = load_config(repo)
    if cfg_path.is_file():
        digest, tracked_files = compute_sources_digest(repo, cfg.get("sources") or [])
        prev_digest = (board.get("x-sync") or {}).get("sourcesDigest")
        if prev_digest and prev_digest != digest:
            issues.append("source files changed since last sync — run 'bridgebell-progress sync'")
    else:
        _, tracked_files = compute_sources_digest(repo, cfg.get("sources") or [])

    if args.git_audit:
        drift = git_truth_audit(
            repo,
            board.get("plan") or [],
            tracked_files,
            stale_commits=int(cfg.get("stale_commits", 10)),
        )
        issues.extend(drift)

    if issues:
        for item in issues:
            print(f"DRIFT/ERROR: {item}", file=sys.stderr)
        return 1

    done, total, pct = plan_completion(board.get("plan", []))
    print(f"OK: .helm/board.json valid & in sync ({done}/{total} tasks done · {pct}%)")
    return 0


def cmd_install_hook(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    git_dir = repo / ".git"
    if not git_dir.exists():
        print("ERROR: not a git repository", file=sys.stderr)
        return 1

    rc, hooks_dir_out = run_git(repo, ["rev-parse", "--git-path", "hooks"])
    if rc != 0 or not hooks_dir_out.strip():
        print("ERROR: could not resolve git hooks directory", file=sys.stderr)
        return 1
    hooks_dir = Path(hooks_dir_out.strip())
    if not hooks_dir.is_absolute():
        hooks_dir = (repo / hooks_dir).resolve()
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "post-commit"

    script_ref = args.cli or "bridgebell-progress"
    snippet = "\n".join(
        [
            HOOK_MARKER_START,
            f'if command -v {script_ref} >/dev/null 2>&1; then',
            f'  {script_ref} sync --if-changed --no-git-audit >/dev/null 2>&1 || true',
            "fi",
            HOOK_MARKER_END,
        ]
    )

    if hook_path.is_file():
        existing = hook_path.read_text(encoding="utf-8", errors="replace")
        if HOOK_MARKER_START in existing and HOOK_MARKER_END in existing:
            updated = re.sub(
                rf"{re.escape(HOOK_MARKER_START)}.*?{re.escape(HOOK_MARKER_END)}",
                snippet,
                existing,
                flags=re.DOTALL,
            )
        else:
            updated = existing.rstrip() + "\n\n" + snippet + "\n"
    else:
        updated = "#!/usr/bin/env bash\nset -e\n\n" + snippet + "\n"

    hook_path.write_text(updated, encoding="utf-8")
    hook_path.chmod(0o755)
    print(f"Installed post-commit sync hook in {hook_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bridgebell-progress",
        description="Sync any repository's roadmap/milestones into BridgeBell .helm/board.json.",
    )
    parser.add_argument("--repo", default=".", help="Path to repository root (default: current directory)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_detect = sub.add_parser("detect", help="Auto-detect roadmap/plan/Spec Kit sources in repo")
    p_detect.set_defaults(func=cmd_detect)

    p_init = sub.add_parser("init", help="Initialize .helm/progress-sources.json, board.json, and Mac registration")
    p_init.add_argument("--id", help="Project identifier (default: repo folder name)")
    p_init.add_argument("--title", help="Display title (default: repo folder name)")
    p_init.add_argument("--phase", default="build", help="Initial phase (default: build)")
    p_init.add_argument("--source", action="append", help="Extra Markdown source path relative to repo root")
    p_init.add_argument("--github", action="store_true", help="Include GitHub Milestones/Issues via gh CLI")
    p_init.add_argument("--no-register", action="store_true", help="Do not add repo to ~/.config/helm/workspace.json")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing .helm/progress-sources.json")
    p_init.set_defaults(func=cmd_init)

    p_sync = sub.add_parser("sync", help="Regenerate .helm/board.json atomically from configured sources")
    p_sync.add_argument("--if-changed", action="store_true", help="Skip write if source digest is unchanged")
    p_sync.add_argument("--no-git-audit", action="store_true", help="Skip git history truth audit")
    p_sync.set_defaults(func=cmd_sync)

    p_check = sub.add_parser("check", help="Validate .helm/board.json and check for source or git drift")
    p_check.add_argument("--git-audit", action="store_true", help="Fail if open tasks look shipped or roadmap is stale")
    p_check.set_defaults(func=cmd_check)

    p_hook = sub.add_parser("install-hook", help="Install a chained git post-commit hook for automatic sync")
    p_hook.add_argument("--cli", default="bridgebell-progress", help="CLI executable name or path")
    p_hook.set_defaults(func=cmd_install_hook)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
