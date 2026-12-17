import json
import tempfile
import unittest
from pathlib import Path

from adapter import (
    AdapterError,
    AgentVerseTaskAdapter,
    _harness_overlay,
    _loopback_base,
    _safe_event,
    temporary_agent_payload,
    validate_read_only_agent,
)


AGENT = {
    "id": "base-agent",
    "name": "Read-only reviewer",
    "brief": "Review code without changing it.",
    "provider": "claude",
    "workspace": "audit",
    "mode": "ask",
    "rules": {
        "allow": ["Read", "Glob", "Grep"],
        "deny": ["Bash", "Write", "Edit"],
    },
    "remember": True,
    "reflect": True,
    "memory": "old memory",
    "skills": ["old-skill"],
    "can_mail": True,
    "can_routine": True,
}


class FakeClient:
    def __init__(self):
        self.created = []
        self.deleted_agents = []
        self.deleted_skills = []
        self.started = []
        self.routines_created = []
        self.agent = dict(AGENT)

    def get_agent(self, agent_id):
        return dict(self.agent)

    def create_agent(self, payload):
        self.created.append(payload)
        return {"id": "temporary-agent"}

    def create_routine(self, payload):
        self.routines_created.append(payload)
        return {"id": "routine-1"}

    def start_routine(self, routine_id, prompt):
        self.started.append((routine_id, prompt))
        return {"run": {"id": "run-1", "project": "audit", "session": "session-1", "status": "running"}}

    def wait_run(self, agent_id, run_id, *, timeout, poll_interval):
        return {"id": run_id, "project": "audit", "session": "session-1", "status": "done"}

    def get_events(self, project, session):
        return [
            {"seq": 1, "kind": "assistant", "content": [{"type": "text", "text": "Read-only review complete."}]},
            {"seq": 2, "kind": "result", "is_error": False, "subtype": "success", "text": "Read-only review complete."},
        ]

    def list_skills(self):
        return [{"name": "temporary-skill", "source": "agent:temporary-agent"}]

    def delete_skill(self, name):
        self.deleted_skills.append(name)

    def delete_agent(self, agent_id):
        self.deleted_agents.append(agent_id)


class AdapterTests(unittest.TestCase):
    def test_only_loopback_urls_are_accepted(self):
        self.assertEqual(_loopback_base("http://127.0.0.1:7300/", "test"), "http://127.0.0.1:7300")
        self.assertEqual(_loopback_base("http://localhost:7100", "test"), "http://localhost:7100")
        for value in ("https://127.0.0.1:7300", "http://example.com:7300", "http://127.0.0.1:7300?x=1"):
            with self.subTest(value=value), self.assertRaises(AdapterError):
                _loopback_base(value, "test")

    def test_temporary_agent_has_no_persistent_learning_or_delegation(self):
        clone = temporary_agent_payload(AGENT, "agentverse-av-agg1/task/base1")
        self.assertEqual(clone["workspace"], "audit")
        self.assertFalse(clone["remember"])
        self.assertFalse(clone["reflect"])
        self.assertEqual(clone["memory"], "")
        self.assertEqual(clone["skills"], [])
        self.assertFalse(clone["can_mail"])
        self.assertTrue(clone["can_routine"])
        self.assertEqual(clone["mode"], "ask")
        self.assertNotIn("id", clone)

    def test_read_only_policy_is_mandatory(self):
        validate_read_only_agent(AGENT, "audit")
        unsafe = dict(AGENT)
        unsafe["rules"] = {"allow": ["Read", "Glob", "Grep"], "deny": ["Write", "Edit"]}
        with self.assertRaises(AdapterError):
            validate_read_only_agent(unsafe, "audit")
        extra = dict(AGENT)
        extra["rules"] = {"allow": ["Read", "Glob", "Grep", "Bash"], "deny": ["Bash", "Write", "Edit"]}
        with self.assertRaises(AdapterError):
            validate_read_only_agent(extra, "audit")

    def test_harness_overlay_rejects_scripts_and_requires_agents_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("Do not modify files.", encoding="utf-8")
            (root / ".agents/skills/review").mkdir(parents=True)
            (root / ".agents/skills/review/SKILL.md").write_text(
                "---\nname: review\ndescription: review files\n---\nUse read-only tools.",
                encoding="utf-8",
            )
            self.assertIn(".agents/skills/review/SKILL.md", _harness_overlay(root))
            (root / "scripts").mkdir()
            (root / "scripts/change.py").write_text("print('no')", encoding="utf-8")
            with self.assertRaises(AdapterError):
                _harness_overlay(root)

    def test_event_redaction_drops_secrets_and_tool_arguments(self):
        safe = _safe_event({
            "seq": 3,
            "kind": "tool_call",
            "name": "Read",
            "input": {"path": "/tmp/secret"},
            "text": "API_KEY=sk-abcdefghijklmnopqrstuvwxyz123456",
        })
        self.assertEqual(safe["tool"], "Read")
        self.assertNotIn("input", safe)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz123456", safe["text"])

    def test_live_execute_requires_explicit_run_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base"
            base.mkdir()
            (base / "AGENTS.md").write_text("Read only.", encoding="utf-8")
            task = root / "task.md"
            task.write_text("Inspect.", encoding="utf-8")
            client = FakeClient()
            adapter = AgentVerseTaskAdapter(
                client=client, agent_id="base-agent", workspace="audit",
                task_file=task, runs_root=root / "runs", base_harness=base,
            )
            with self.assertRaises(AdapterError):
                adapter.execute(task.stem, None, "missing-budget")
            self.assertEqual(client.created, [])

    def test_timeout_keeps_temporary_agent_for_safe_recovery(self):
        class SlowClient(FakeClient):
            def wait_run(self, agent_id, run_id, *, timeout, poll_interval):
                raise TimeoutError("still running")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base"
            base.mkdir()
            (base / "AGENTS.md").write_text("Read only.", encoding="utf-8")
            task = root / "task.md"
            task.write_text("Inspect.", encoding="utf-8")
            client = SlowClient()
            adapter = AgentVerseTaskAdapter(
                client=client, agent_id="base-agent", workspace="audit",
                task_file=task, runs_root=root / "runs", base_harness=base,
                timeout=1, poll_interval=0, max_run_usd=0.25,
            )
            with self.assertRaises(TimeoutError):
                adapter.execute(task.stem, None, "timeout-case")
            self.assertEqual(client.deleted_agents, [])
            manifest = next((root / "runs" / "rollouts").glob("*/manifest.json"))
            state = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertTrue(state["cleanup_pending"])
            self.assertEqual(state["status"], "running")

    def test_e2e_mock_run_cleans_temporary_agent_and_generated_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base"
            base.mkdir()
            (base / "AGENTS.md").write_text("Do not modify files.", encoding="utf-8")
            task = root / "task.md"
            task.write_text("Inspect the repository and report risks.", encoding="utf-8")
            client = FakeClient()
            adapter = AgentVerseTaskAdapter(
                client=client,
                agent_id="base-agent",
                workspace="audit",
                task_file=task,
                runs_root=root / "runs",
                base_harness=base,
                timeout=10,
                poll_interval=0,
                max_run_usd=0.25,
            )
            run_dir = adapter.execute(task.stem, None, "agentverse-av-seq1/task/base1")
            self.assertTrue(adapter.delivered(run_dir))
            self.assertIn("Read-only review complete", adapter.deliverable_text(run_dir))
            self.assertEqual(client.deleted_skills, ["temporary-skill"])
            self.assertEqual(client.deleted_agents, ["temporary-agent"])
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["cleanup_pending"])
            self.assertFalse(client.created[0]["remember"])
            self.assertTrue(client.created[0]["can_routine"])
            self.assertEqual(client.routines_created[0]["budget"], {"run_usd": 0.25, "day_usd": 0.25})
            self.assertEqual(client.routines_created[0]["notify"], "never")
            self.assertEqual(client.routines_created[0]["on_question"], "deny")
            self.assertIn("read-only analysis run", client.started[0][1])


if __name__ == "__main__":
    unittest.main()
