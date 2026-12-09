#!/usr/bin/env python3
"""Unit tests for adapters/bridgebell_progress.py (stdlib unittest only)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import bridgebell_progress as bp


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)


def _commit(repo: Path, msg: str) -> None:
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True)


class BridgeBellProgressTests(unittest.TestCase):
    def test_detect_and_parse_markdown_formats(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "docs").mkdir()
            (repo / "docs" / "MILESTONES.md").write_text(
                "# Demo\n"
                "Summary: A tiny demo app.\n"
                "Now: Shipping offline sync.\n\n"
                "## M1 · Core Launch\n"
                "Why: Users need a reliable first release.\n"
                "Done when: Auth and onboarding pass end-to-end.\n"
                "- [x] AB-01 · Build auth\n"
                "  - Why: Keep sessions private.\n"
                "  - Done when: Sign-in flow passes on device.\n"
                "- [x] AB-02 · Add onboarding\n\n"
                "## M2 · Sync [doing]\n"
                "- [x] AB-03 · Local cache\n"
                "- [~] AB-04 · Conflict resolver\n"
                "- [?] AB-05 · Approve pricing tier\n"
                "- [ ] AB-06 · Background refresh\n",
                encoding="utf-8",
            )
            (repo / "TODO.md").write_text(
                "## Ops Table\n"
                "| ID | Title | Status |\n"
                "| --- | --- | --- |\n"
                "| OP-01 | CI pipeline | done |\n"
                "| OP-02 | Nightly backups | todo |\n",
                encoding="utf-8",
            )
            detected = bp.detect_sources(repo)
            paths = [d["path"] for d in detected if d["type"] == "markdown"]
            self.assertEqual(paths, ["docs/MILESTONES.md", "TODO.md"])

            rc = bp.main(["--repo", str(repo), "init", "--no-register"])
            self.assertEqual(rc, 0)

            board = json.loads((repo / ".helm" / "board.json").read_text(encoding="utf-8"))
            self.assertEqual(board["helm"], 1)
            self.assertEqual(board["summary"], "A tiny demo app.")
            self.assertEqual(board["now_next_later"]["now"], ["Shipping offline sync."])
            self.assertEqual(board["plan"][0]["why"], "Users need a reliable first release.")
            self.assertEqual(board["plan"][0]["done_when"], "Auth and onboarding pass end-to-end.")
            self.assertEqual(board["plan"][0]["children"][0]["why"], "Keep sessions private.")
            self.assertEqual(board["plan"][0]["children"][0]["done_when"], "Sign-in flow passes on device.")
            self.assertEqual(bp.validate_board(board), [])

            done, total, pct = bp.plan_completion(board["plan"])
            # 4 done out of 8 total (AB-01, AB-02, AB-03, OP-01)
            self.assertEqual((done, total, pct), (4, 8, 50))

            # Clean check passes
            self.assertEqual(bp.main(["--repo", str(repo), "check"]), 0)

            # Mutating source triggers drift check failure until sync runs
            (repo / "TODO.md").write_text(
                "## Ops Table\n"
                "| ID | Title | Status |\n"
                "| --- | --- | --- |\n"
                "| OP-01 | CI pipeline | done |\n"
                "| OP-02 | Nightly backups | done |\n",
                encoding="utf-8",
            )
            self.assertEqual(bp.main(["--repo", str(repo), "check"]), 1)
            self.assertEqual(bp.main(["--repo", str(repo), "sync"]), 0)
            self.assertEqual(bp.main(["--repo", str(repo), "check"]), 0)

            board2 = json.loads((repo / ".helm" / "board.json").read_text(encoding="utf-8"))
            self.assertEqual(bp.plan_completion(board2["plan"]), (5, 8, 62))

    def test_speckit_detection_and_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            spec_dir = repo / "specs" / "001-dark-mode"
            spec_dir.mkdir(parents=True)
            (spec_dir / "spec.md").write_text("# Feature Specification: Dark Mode\n", encoding="utf-8")
            (spec_dir / "tasks.md").write_text(
                "## Phase 1\n"
                "- [x] T001 Define color tokens\n"
                "- [x] T002 Update SwiftUI theme\n"
                "- [ ] T003 Add snapshot tests\n",
                encoding="utf-8",
            )
            rc = bp.main(["--repo", str(repo), "init", "--no-register"])
            self.assertEqual(rc, 0)
            board = json.loads((repo / ".helm" / "board.json").read_text(encoding="utf-8"))
            self.assertEqual(len(board["plan"]), 1)
            self.assertEqual(board["plan"][0]["title"], "Dark Mode")
            self.assertEqual(board["plan"][0]["status"], "doing")
            self.assertEqual(bp.plan_completion(board["plan"]), (2, 3, 67))

    def test_preserves_lead_fields_on_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / "ROADMAP.md").write_text("## M1\n- [ ] TK-01 Build MVP\n", encoding="utf-8")
            self.assertEqual(bp.main(["--repo", str(repo), "init", "--no-register"]), 0)

            board_path = repo / ".helm" / "board.json"
            board = json.loads(board_path.read_text(encoding="utf-8"))
            board["health"] = {"state": "green", "reason": "On track", "written": "2026-12-09T10:00:00Z"}
            board["decisions"] = [{"id": "D-1", "question": "Ship beta Friday?", "by": "owner", "status": "waiting"}]
            board_path.write_text(json.dumps(board, indent=2), encoding="utf-8")

            (repo / "ROADMAP.md").write_text("## M1\n- [x] TK-01 Build MVP\n", encoding="utf-8")
            self.assertEqual(bp.main(["--repo", str(repo), "sync"]), 0)

            synced = json.loads(board_path.read_text(encoding="utf-8"))
            self.assertEqual(synced["health"]["state"], "green")
            self.assertEqual(synced["decisions"][0]["id"], "D-1")
            self.assertEqual(bp.plan_completion(synced["plan"]), (1, 1, 100))

    def test_git_truth_audit_catches_shipped_task_and_staleness(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_git(repo)
            (repo / "ROADMAP.md").write_text(
                "## M1\n"
                "- [ ] GS-14 Ship audio engine\n"
                "- [ ] GS-15 Polish menus\n",
                encoding="utf-8",
            )
            self.assertEqual(bp.main(["--repo", str(repo), "init", "--no-register"]), 0)
            _commit(repo, "Initial roadmap")

            # Land a commit referencing GS-14 while ROADMAP.md still says todo
            (repo / "audio.swift").write_text("// audio\n", encoding="utf-8")
            _commit(repo, "GS-14: Implement audio engine")

            # --git-audit must flag GS-14 drift
            self.assertEqual(bp.main(["--repo", str(repo), "check", "--git-audit"]), 1)

            # Fix ROADMAP.md and re-sync -> passes git audit
            (repo / "ROADMAP.md").write_text(
                "## M1\n"
                "- [x] GS-14 Ship audio engine\n"
                "- [ ] GS-15 Polish menus\n",
                encoding="utf-8",
            )
            self.assertEqual(bp.main(["--repo", str(repo), "sync"]), 0)
            _commit(repo, "Mark GS-14 done")
            self.assertEqual(bp.main(["--repo", str(repo), "check", "--git-audit"]), 0)

            # Land 10 commits without updating progress -> stale roadmap drift caught
            for i in range(10):
                (repo / f"f{i}.txt").write_text(f"{i}\n", encoding="utf-8")
                _commit(repo, f"Feature work {i}")
            self.assertEqual(bp.main(["--repo", str(repo), "check", "--git-audit"]), 1)

    def test_workspace_registration_and_hook_install(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "demo-app"
            repo.mkdir()
            _init_git(repo)
            ws = Path(td) / "workspace.json"

            added, _ = bp.register_in_workspace(repo, workspace_file=ws)
            self.assertTrue(added)
            added2, _ = bp.register_in_workspace(repo, workspace_file=ws)
            self.assertFalse(added2)
            saved = json.loads(ws.read_text(encoding="utf-8"))
            self.assertEqual(saved["watchedFolders"], [str(repo.resolve())])
            self.assertTrue(saved["enableRoadmapMonitor"])

            # Existing hook preserved and chained idempotently
            hook = repo / ".git" / "hooks" / "post-commit"
            hook.write_text("#!/usr/bin/env bash\necho existing\n", encoding="utf-8")
            self.assertEqual(bp.main(["--repo", str(repo), "install-hook"]), 0)
            self.assertEqual(bp.main(["--repo", str(repo), "install-hook"]), 0)
            content = hook.read_text(encoding="utf-8")
            self.assertIn("echo existing", content)
            self.assertEqual(content.count(bp.HOOK_MARKER_START), 1)
            self.assertTrue(os.access(hook, os.X_OK))


if __name__ == "__main__":
    unittest.main()
