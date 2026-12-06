"""Multi-agent capture tests for learning-watcher (Claude Code + Codex + Antigravity)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LW = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(LW))

FAKE_KEY = "sk_" + "live_" + "9xY28ZqLyjWDarjtT1zdp7ab"
SECRET_NAME = "Zephyrine"


def write_jsonl(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


class MultiAgentCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lw-multi-")
        self.lw_home = os.path.join(self.tmp, "learning")
        self.claude_dir = os.path.join(self.tmp, "claude-projects")
        self.codex_dir = os.path.join(self.tmp, "codex-sessions")
        self.ag_dir = os.path.join(self.tmp, "ag-brain")
        os.makedirs(self.claude_dir)
        os.makedirs(self.codex_dir)
        os.makedirs(self.ag_dir)
        self.terms = os.path.join(self.tmp, "private-terms.txt")
        with open(self.terms, "w", encoding="utf-8") as fh:
            fh.write(f"[always]\n{SECRET_NAME}\n")
        self.env = dict(
            os.environ,
            LW_HOME=self.lw_home,
            LW_PROJECTS_DIR=self.claude_dir,
            LW_CODEX_SESSIONS_DIR=self.codex_dir,
            LW_ANTIGRAVITY_BRAIN_DIR=self.ag_dir,
            LW_PRIVATE_TERMS=self.terms,
            LW_RECIPES=os.path.join(REPO, "recipes", "recipes.json"),
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_capture(self, *args):
        return subprocess.run(
            [sys.executable, os.path.join(LW, "capture.py"),
             "--idle-minutes", "0", "--backfill-hours", "1000000", *args],
            env=self.env, capture_output=True, text=True, check=True,
        )

    def load_events(self):
        events = []
        edir = os.path.join(self.lw_home, "events")
        if not os.path.isdir(edir):
            return events
        for name in sorted(os.listdir(edir)):
            with open(os.path.join(edir, name), encoding="utf-8") as fh:
                events += [json.loads(line) for line in fh if line.strip()]
        return events

    def test_codex_session_captured_and_redacted(self):
        t = lambda m: f"2099-04-01T10:{m:02d}:00.000Z"
        codex_file = os.path.join(self.codex_dir, "2099", "04", "01", "rollout-2099-04-01-abc12345.jsonl")
        write_jsonl(codex_file, [
            {"type": "session_meta", "timestamp": t(0),
             "payload": {"session_id": "codex-sess-0001", "cwd": "/work/projects/webshop", "git_branch": "feat/seo"}},
            {"type": "response_item", "timestamp": t(1),
             "payload": {"type": "message", "role": "user",
                         "content": [{"type": "input_text", "text": f"Fix SEO redirect bug for {SECRET_NAME}"}]}},
            {"type": "response_item", "timestamp": t(2),
             "payload": {"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": "Recipe: bug-fix — /fix → red test → /validate"}]}},
            {"type": "response_item", "timestamp": t(3),
             "payload": {"type": "custom_tool_call", "call_id": "c1", "name": "exec",
                         "input": json.dumps({"cmd": "pnpm test seo"})}},
            {"type": "response_item", "timestamp": t(4),
             "payload": {"type": "custom_tool_call_output", "call_id": "c1",
                         "output": f"Exit code 1\nFAIL seo.spec.ts API_KEY={FAKE_KEY}"}},
            {"type": "response_item", "timestamp": t(5),
             "payload": {"type": "custom_tool_call", "call_id": "c2", "name": "apply_patch",
                         "input": "*** Update File: /work/projects/webshop/src/seo.ts\n@@\n+ok"}},
            {"type": "response_item", "timestamp": t(6),
             "payload": {"type": "custom_tool_call", "call_id": "c3", "name": "exec",
                         "input": json.dumps({"cmd": "pnpm test seo"})}},
            {"type": "response_item", "timestamp": t(7),
             "payload": {"type": "custom_tool_call_output", "call_id": "c3", "output": "Tests: 5 passed"}},
            {"type": "response_item", "timestamp": t(8),
             "payload": {"type": "message", "role": "user",
                         "content": [{"type": "input_text", "text": "no, don't push yet"}]}},
        ])

        self.run_capture("--sources", "codex")
        evs = self.load_events()
        self.assertEqual(len(evs), 1)
        ev = evs[0]
        self.assertEqual(ev["source"], "codex")
        self.assertEqual(ev["project"], "webshop")
        self.assertTrue(ev["id"].startswith("W-codex-"))
        self.assertEqual(ev["errors_total"], 1)
        self.assertIn("typescript", ev["stack"])
        self.assertEqual(ev["recipe_announced"].get("bug-fix"), 1)
        self.assertEqual(len(ev["green_after_red"]), 1)
        self.assertEqual(len(ev["corrections"]), 1)

        with open(os.path.join(self.lw_home, "journal", "webshop.md"), encoding="utf-8") as fh:
            journal = fh.read()
        self.assertIn("agent=codex", journal)
        self.assertNotIn(FAKE_KEY, journal)
        self.assertNotIn(SECRET_NAME, journal)

        # Idempotent on second run
        self.run_capture("--sources", "codex")
        self.assertEqual(len(self.load_events()), 1)

    def test_antigravity_transcript_captured_and_infers_dp_recipe(self):
        t = lambda m: f"2099-05-01T11:{m:02d}:00Z"
        ag_file = os.path.join(
            self.ag_dir, "conv-98765432", ".system_generated", "logs", "transcript.jsonl"
        )
        write_jsonl(ag_file, [
            {"type": "USER_INPUT", "created_at": t(1),
             "content": f"<USER_REQUEST>\nFix failing check in {SECRET_NAME}\n</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "created_at": t(2),
             "content": "Recipe: bug-fix — dp-fix → red test → dp-validate",
             "tool_calls": [
                 {"name": "read_file", "args": {"Path": "/opt/plugins/dev-pipeline/skills/dp-fix/SKILL.md"}},
                 {"name": "edit_file", "args": {"Path": "/work/projects/backendapp/src/app.py"}},
                 {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}},
             ]},
            {"type": "GENERIC", "created_at": t(2), "status": "DONE", "content": "ok"},
            {"type": "GENERIC", "created_at": t(2), "status": "DONE", "content": "edited"},
            {"type": "GENERIC", "created_at": t(3), "status": "DONE",
             "content": f"Command exited with code 1\nAssertionError TOKEN={FAKE_KEY}"},
            {"type": "PLANNER_RESPONSE", "created_at": t(4), "content": "",
             "tool_calls": [
                 {"name": "run_command", "args": {"CommandLine": "pytest tests/test_app.py"}},
                 {"name": "invoke_subagent", "args": {"TypeName": "validator", "Role": "QA Validator"}},
             ]},
            {"type": "GENERIC", "created_at": t(4), "status": "DONE", "content": "Command exited with code 0\n4 passed"},
            {"type": "GENERIC", "created_at": t(5), "status": "DONE", "content": "Overall: PASS"},
            {"type": "USER_INPUT", "created_at": t(6), "content": "great, thanks"},
        ])

        self.run_capture("--sources", "antigravity")
        evs = self.load_events()
        self.assertEqual(len(evs), 1)
        ev = evs[0]
        self.assertEqual(ev["source"], "antigravity")
        self.assertEqual(ev["project"], "backendapp")
        self.assertTrue(ev["id"].startswith("W-antigravity-"))
        self.assertEqual(ev["skills"].get("dp-fix"), 1)
        self.assertEqual(ev["agents"].get("validator"), 1)
        self.assertEqual(ev["recipe_inferred"], "bug-fix")
        self.assertEqual(ev["errors_total"], 1)
        self.assertEqual(len(ev["green_after_red"]), 1)
        self.assertIn("python", ev["stack"])

        with open(os.path.join(self.lw_home, "journal", "backendapp.md"), encoding="utf-8") as fh:
            journal = fh.read()
        self.assertIn("agent=antigravity", journal)
        self.assertNotIn(FAKE_KEY, journal)
        self.assertNotIn(SECRET_NAME, journal)

    def test_codex_rollout_ids_do_not_collide_and_content_block_errors_decode(self):
        t = lambda m: f"2099-06-01T12:{m:02d}:00.000Z"
        for idx in (1, 2):
            f = os.path.join(self.codex_dir, "2099", "06", "01", f"rollout-2099-06-01-session{idx}.jsonl")
            write_jsonl(f, [
                {"type": "session_meta", "timestamp": t(0),
                 "payload": {"id": f"unique-codex-{idx}", "cwd": f"/work/projects/app{idx}"}},
                {"type": "response_item", "timestamp": t(1),
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": f"Run tests for app{idx}"}]}},
                {"type": "response_item", "timestamp": t(2),
                 "payload": {"type": "custom_tool_call", "call_id": f"c{idx}", "name": "exec",
                             "input": json.dumps({"cmd": "pytest tests/test_core.py"})}},
                {"type": "response_item", "timestamp": t(3),
                 "payload": {"type": "custom_tool_call_output", "call_id": f"c{idx}",
                             "output": [{"type": "input_text", "text": json.dumps({"exit_code": 1, "output": "FAIL"})}]}},
            ])
        self.run_capture("--sources", "codex")
        evs = self.load_events()
        self.assertEqual(len(evs), 2, "both rollout files must produce distinct events")
        self.assertNotEqual(evs[0]["id"], evs[1]["id"])
        for ev in evs:
            self.assertEqual(ev["errors_total"], 1)


if __name__ == "__main__":
    unittest.main()
