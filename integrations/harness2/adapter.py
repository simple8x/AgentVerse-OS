"""Safe, read-only AgentVerse adapter for the Harness² recursion engine.

No Harness² imports happen at module import time. The HTTP lifecycle can be tested
with a fake AgentVerse client before installing Harness² or connecting to a server.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

TERMINAL = frozenset({"done", "failed", "budget", "timeout", "skipped"})
AGENT_FIELDS = (
    "brief", "provider", "model", "account", "workspace", "mode", "effort",
    "rules", "memory", "remember", "place", "can_mail", "can_routine",
    "memory_budget", "reflect", "skills",
)
READ_ONLY_TOOLS = frozenset({"Read", "Glob", "Grep"})
REQUIRED_DENY = frozenset({"Bash", "Write", "Edit"})
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_HARNESS_CHARS = 30_000
_SKILL_PATH = re.compile(r"^\.agents/skills/([a-z0-9][a-z0-9_-]*)/SKILL\.md$")
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|authorization)\b\s*[:=]\s*([^\s,;]+)"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,})\b"),
)


class AdapterError(RuntimeError):
    """A fail-closed adapter or lifecycle error."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _loopback_base(raw: str, label: str) -> str:
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme != "http" or not parsed.hostname or parsed.username or parsed.password:
        raise AdapterError(f"{label} must be an http:// loopback URL without credentials")
    host = parsed.hostname.lower()
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise AdapterError(f"{label} must resolve to loopback; refusing {host!r}")
        except ValueError as exc:
            raise AdapterError(f"{label} host must be localhost or a loopback IP") from exc
    if parsed.query or parsed.fragment:
        raise AdapterError(f"{label} must not contain a query or fragment")
    return raw.rstrip("/")


class AgentVerseClient:
    """Stdlib-only client. Redirects and environment HTTP proxies are disabled."""

    def __init__(self, agents_url: str, core_url: str, *, request_timeout: int = 30):
        self.agents_url = _loopback_base(agents_url, "AGENTVERSE_AGENTS_URL")
        self.core_url = _loopback_base(core_url, "AGENTVERSE_CORE_URL")
        self.request_timeout = request_timeout
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect()
        )

    def _request(self, base: str, path: str, method: str = "GET",
                 payload: dict[str, Any] | None = None, *, allow_list: bool = False) -> dict[str, Any]:
        if method not in {"GET", "POST", "DELETE"} or not path.startswith("/"):
            raise AdapterError("unsupported local API request")
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.request_timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            body = exc.read(2048).decode("utf-8", "replace")
            raise AdapterError(f"AgentVerse API {method} {path}: HTTP {exc.code}: {body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AdapterError(f"AgentVerse API {method} {path}: {exc}") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise AdapterError(f"AgentVerse API response exceeded {MAX_RESPONSE_BYTES} bytes")
        if not raw:
            return {}
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AdapterError(f"AgentVerse API returned invalid JSON for {path}") from exc
        if isinstance(value, list) and allow_list:
            return {"events": value}
        if not isinstance(value, dict):
            raise AdapterError(f"AgentVerse API returned a non-object for {path}")
        return value

    def get_agent(self, agent_id: str) -> dict[str, Any]:
        result = self._request(self.agents_url, "/agents/api/agents")
        agents = result.get("agents")
        if not isinstance(agents, list):
            raise AdapterError("AgentVerse /agents response has no agents array")
        for agent in agents:
            if isinstance(agent, dict) and agent.get("id") == agent_id:
                return agent
        raise AdapterError(f"AgentVerse agent {agent_id!r} was not found")

    def create_agent(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(self.agents_url, "/agents/api/agents", "POST", payload)

    def create_routine(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(self.agents_url, "/agents/api/routines", "POST", payload)

    def start_routine(self, routine_id: str, prompt: str) -> dict[str, Any]:
        rid = urllib.parse.quote(routine_id, safe="")
        return self._request(
            self.agents_url, f"/agents/api/routines/{rid}/run", "POST", {"prompt": prompt}
        )

    def get_run(self, agent_id: str, run_id: str) -> dict[str, Any] | None:
        query = urllib.parse.urlencode({"agent": agent_id, "limit": 500})
        result = self._request(self.agents_url, f"/agents/api/runs?{query}")
        runs = result.get("runs")
        if not isinstance(runs, list):
            raise AdapterError("AgentVerse /runs response has no runs array")
        return next((r for r in runs if isinstance(r, dict) and r.get("id") == run_id), None)

    def wait_run(self, agent_id: str, run_id: str, *, timeout: int,
                 poll_interval: float = 3.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            current = self.get_run(agent_id, run_id)
            if current is not None:
                last = current
                if current.get("status") in TERMINAL:
                    return current
            time.sleep(poll_interval)
        status = (last or {}).get("status", "unknown")
        raise TimeoutError(f"AgentVerse run {run_id} did not finish in {timeout}s (status={status})")

    def get_events(self, project: str, session: str) -> list[dict[str, Any]]:
        p = urllib.parse.quote(project, safe="")
        s = urllib.parse.quote(session, safe="")
        result = self._request(
            self.core_url, f"/api/projects/{p}/sessions/{s}/events?since=0&limit=400",
            allow_list=True,
        )
        events = result.get("events")
        if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
            raise AdapterError("AgentVerse session journal did not return an event array")
        return events

    def list_skills(self) -> list[dict[str, Any]]:
        result = self._request(self.agents_url, "/agents/api/skills")
        skills = result.get("skills")
        if not isinstance(skills, list):
            raise AdapterError("AgentVerse /skills response has no skills array")
        return [s for s in skills if isinstance(s, dict)]

    def delete_skill(self, name: str) -> None:
        quoted = urllib.parse.quote(name, safe="")
        self._request(self.agents_url, f"/agents/api/skills/{quoted}", "DELETE")

    def delete_agent(self, agent_id: str) -> None:
        quoted = urllib.parse.quote(agent_id, safe="")
        self._request(self.agents_url, f"/agents/api/agents/{quoted}", "DELETE")


def validate_read_only_agent(agent: dict[str, Any], expected_workspace: str) -> None:
    """Require a Claude agent whose tool policy is explicitly read-only."""
    if agent.get("provider") != "claude":
        raise AdapterError("pilot supports Claude agents only; other engines need a separate sandbox adapter")
    if agent.get("workspace") != expected_workspace or not expected_workspace:
        raise AdapterError("agent workspace must exactly match AGENTVERSE_WORKSPACE")
    if agent.get("mode") != "ask":
        raise AdapterError("pilot requires AgentVerse permission mode 'ask'")
    rules = agent.get("rules") if isinstance(agent.get("rules"), dict) else {}
    allow = set(rules.get("allow") or [])
    deny = set(rules.get("deny") or [])
    if allow != READ_ONLY_TOOLS:
        raise AdapterError("agent rules.allow must be exactly Read, Glob and Grep (no additional tools)")
    if not REQUIRED_DENY.issubset(deny):
        raise AdapterError("agent rules.deny must explicitly include Bash, Write and Edit")


def temporary_agent_payload(agent: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Clone only AgentDef fields and isolate service-managed learning state."""
    payload = {key: agent[key] for key in AGENT_FIELDS if key in agent}
    payload.update({
        "name": f"Harness2 probe {hashlib.sha256(run_id.encode()).hexdigest()[:10]}",
        "memory": "",
        "remember": False,
        "reflect": False,
        "skills": [],
        "can_mail": False,
        # The adapter creates exactly one manual routine with notify=never and on_question=deny.
        "can_routine": True,
        "mode": "ask",
    })
    return payload


def _redact(text: str) -> str:
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(
            lambda match: f"{match.group(1) if match.lastindex else 'REDACTED'}=[REDACTED]",
            out,
        )
    return out


def _safe_event(event: dict[str, Any]) -> dict[str, Any]:
    """Keep trajectory evidence while dropping tool arguments and arbitrary raw payloads."""
    row: dict[str, Any] = {
        "seq": event.get("seq"),
        "kind": str(event.get("kind") or "unknown")[:40],
    }
    if isinstance(event.get("subtype"), str):
        row["subtype"] = event["subtype"][:80]
    if isinstance(event.get("is_error"), bool):
        row["is_error"] = event["is_error"]
    text_parts: list[str] = []
    raw_text = event.get("text")
    if isinstance(raw_text, str) and raw_text.strip():
        text_parts.append(raw_text)
    content = event.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                text_parts.append(part["text"])
    if text_parts:
        row["text"] = _redact("\n".join(text_parts))[:50_000]
    tool = event.get("tool") or event.get("name")
    if isinstance(tool, str):
        row["tool"] = tool[:100]
    return row


def _write_private(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)
    os.chmod(path, 0o600)


def _harness_overlay(root: Path) -> str:
    if not root.is_dir():
        raise AdapterError(f"harness directory does not exist: {root}")
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise AdapterError(f"symlinks are not allowed in a harness: {path}")
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if rel != "AGENTS.md" and not _SKILL_PATH.fullmatch(rel):
            raise AdapterError(f"unsupported AgentVerse harness component: {rel}")
        if path.stat().st_size > 16_000:
            raise AdapterError(f"harness file is too large: {rel}")
        files[rel] = path.read_text(encoding="utf-8")
    if not files.get("AGENTS.md", "").strip():
        raise AdapterError("AGENTS.md is required and must not be empty")
    total = sum(len(value) for value in files.values())
    if total > MAX_HARNESS_CHARS:
        raise AdapterError(f"harness exceeds the {MAX_HARNESS_CHARS}-character cap")
    blocks = ["# Candidate harness overlay (user-level guidance only)"]
    for rel, body in files.items():
        blocks.extend([f"\n## {rel}\n", body.rstrip()])
    return "\n".join(blocks)


def _answer_from_events(events: list[dict[str, Any]]) -> str:
    results = [
        e.get("text", "") for e in events
        if e.get("kind") == "result" and isinstance(e.get("text"), str)
    ]
    if results:
        return _redact(results[-1]).strip()
    assistants = [
        e.get("text", "") for e in events
        if e.get("kind") == "assistant" and isinstance(e.get("text"), str)
    ]
    return _redact("\n\n".join(assistants)).strip()


class AgentVerseTaskAdapter:
    """One-task Harness² BenchmarkAdapter backed by a temporary AgentVerse agent."""

    def __init__(self, *, client: AgentVerseClient, agent_id: str, workspace: str,
                 task_file: Path, runs_root: Path, base_harness: Path, timeout: int = 7200,
                 poll_interval: float = 3.0, max_run_usd: float | None = None,
                 surface: Any = None, tree_validator=None):
        self.client = client
        self.agent_id = agent_id
        self.workspace = workspace
        self.task_file = Path(task_file).resolve()
        self.runs_root = Path(runs_root).expanduser().absolute()
        self._base_harness = Path(base_harness).resolve()
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.max_run_usd = max_run_usd
        self._surface = surface
        self._tree_validator = tree_validator
        self.substrate = _AgentVerseSurface(surface)
        self.spec = None

    def preflight(self) -> dict[str, Any]:
        agent = self.client.get_agent(self.agent_id)
        validate_read_only_agent(agent, self.workspace)
        if not self.task_file.is_file() or not self.task_file.read_text(encoding="utf-8").strip():
            raise AdapterError(f"task file missing or empty: {self.task_file}")
        if self.runs_root.is_symlink():
            raise AdapterError("runs root must not be a symlink")
        _harness_overlay(self._base_harness)
        return {
            "agent_id": self.agent_id,
            "workspace": self.workspace,
            "provider": agent.get("provider"),
            "permission_mode": agent.get("mode"),
            "task_file": str(self.task_file),
            "runs_root": str(self.runs_root),
            "mode": "read-only pilot; candidate harness is prompt-injected",
            "agentverse_per_run_budget_usd": self.max_run_usd,
        }

    def tasks(self, split: str = "all") -> list[str]:
        return [self.task_file.stem]

    def domain_of(self, task_id: str) -> str:
        return "general"

    def task_prompt(self, task_id: str) -> str:
        if task_id != self.task_file.stem:
            raise AdapterError(f"unknown task id: {task_id}")
        prompt = self.task_file.read_text(encoding="utf-8").strip()
        if not prompt:
            raise AdapterError("task file is empty")
        return prompt

    def task_files(self, task_id: str):
        return None

    def base_harness(self) -> Path:
        return self._base_harness

    def validate_tree(self, tree: dict[str, str]) -> None:
        if self._tree_validator is None or self._surface is None:
            raise AdapterError("Harness² tree validator was not wired into the adapter")
        for rel in tree:
            if rel != "AGENTS.md" and not _SKILL_PATH.fullmatch(rel):
                raise AdapterError(f"unsupported AgentVerse harness component: {rel}")
        self._tree_validator(self._surface, tree, allow_subagents=False)
        if not tree.get("AGENTS.md", "").strip():
            raise AdapterError("candidate AGENTS.md must not be empty")

    def execute(self, task_id: str, harness_dir: Path | None, run_id: str,
                *, timeout: int | None = None) -> Path:
        if task_id != self.task_file.stem:
            raise AdapterError(f"unknown task id: {task_id}")
        if self.max_run_usd is None or self.max_run_usd <= 0:
            raise AdapterError("live runs require a positive per-run AgentVerse budget (max_run_usd)")
        if self.runs_root.is_symlink():
            raise AdapterError("runs root must not be a symlink")
        self.runs_root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.runs_root, 0o700)
        rollouts_root = self.runs_root / "rollouts"
        if rollouts_root.is_symlink():
            raise AdapterError("rollouts directory must not be a symlink")
        rollouts_root.mkdir(parents=True, exist_ok=True)
        os.chmod(rollouts_root, 0o700)
        root = rollouts_root / hashlib.sha256(run_id.encode()).hexdigest()[:24]
        if root.is_symlink():
            raise AdapterError("rollout directory must not be a symlink")
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        manifest_path = root / "manifest.json"
        if manifest_path.exists():
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            if old.get("status") in TERMINAL and not old.get("cleanup_pending"):
                return root
            raise AdapterError(
                f"rollout {run_id!r} already exists in state {old.get('status')!r}; "
                "refusing to create a duplicate session"
            )

        overlay = _harness_overlay(Path(harness_dir) if harness_dir else self._base_harness)
        prompt = (
            f"{self.task_prompt(task_id)}\n\n{overlay}\n\n"
            "# Safety boundary for this experiment\n"
            "This is a read-only analysis run. Do not modify files, run shell commands, "
            "create additional routines, contact other agents, or access external services. "
            "Return the requested analysis as your final answer."
        )
        base_agent = self.client.get_agent(self.agent_id)
        validate_read_only_agent(base_agent, self.workspace)
        temp_agent = self.client.create_agent(temporary_agent_payload(base_agent, run_id))
        temp_id = str(temp_agent.get("id") or "")
        if not temp_id:
            raise AdapterError("AgentVerse did not return an id for the temporary agent")
        manifest: dict[str, Any] = {
            "harness2_run_id": run_id,
            "task_id": task_id,
            "temporary_agent_id": temp_id,
            "agent_run_id": None,
            "routine_id": None,
            "status": "created",
            "cleanup_pending": True,
        }
        _atomic_json(manifest_path, manifest)
        terminal = False
        try:
            try:
                routine = self.client.create_routine({
                    "name": f"Harness2 probe {hashlib.sha256(run_id.encode()).hexdigest()[:10]}",
                    "agent": temp_id,
                    "prompt": "Harness² controlled read-only experiment",
                    "trigger": {"kind": "manual"},
                    "mode": "ask",
                    "budget": {"run_usd": self.max_run_usd, "day_usd": self.max_run_usd},
                    "notify": "never",
                    "on_question": "deny",
                    "overlap": "skip",
                    "enabled": True,
                    "retries": False,
                })
                routine_id = str(routine.get("id") or "")
                if not routine_id:
                    raise AdapterError("AgentVerse did not return an id for the temporary routine")
                manifest["routine_id"] = routine_id
                _atomic_json(manifest_path, manifest)
            except Exception:
                # No run can start without the routine id. Deleting the temporary agent
                # also removes any routine created before an ambiguous HTTP response.
                self._cleanup_temporary_agent(temp_id)
                manifest["status"] = "start_failed"
                manifest["cleanup_pending"] = False
                _atomic_json(manifest_path, manifest)
                raise
            started = self.client.start_routine(routine_id, prompt).get("run")
            if not isinstance(started, dict) or not started.get("id"):
                raise AdapterError("AgentVerse did not return a run id")
            manifest["agent_run_id"] = str(started["id"])
            manifest["project"] = str(started.get("project") or self.workspace)
            manifest["session"] = started.get("session")
            manifest["status"] = str(started.get("status") or "running")
            _atomic_json(manifest_path, manifest)
            finished = self.client.wait_run(
                temp_id, manifest["agent_run_id"], timeout=int(timeout or self.timeout),
                poll_interval=self.poll_interval,
            )
            manifest["status"] = str(finished.get("status") or "unknown")
            manifest["session"] = finished.get("session") or manifest.get("session")
            manifest["project"] = finished.get("project") or manifest.get("project") or self.workspace
            terminal = manifest["status"] in TERMINAL
            _atomic_json(manifest_path, manifest)
            session = str(manifest.get("session") or "")
            if not session:
                raise AdapterError("completed AgentVerse run has no session id")
            events = self.client.get_events(str(manifest["project"]), session)
            safe_events = [_safe_event(event) for event in events]
            _write_private(
                root / "events.json",
                json.dumps(safe_events, ensure_ascii=False, indent=2) + "\n",
            )
            answer = _answer_from_events(safe_events)
            if answer:
                _write_private(root / "answer.md", answer + "\n")
            manifest["delivered"] = bool(answer) and manifest["status"] == "done"
            _atomic_json(manifest_path, manifest)
        except TimeoutError:
            manifest["status"] = "running"
            manifest["cleanup_pending"] = True
            _atomic_json(manifest_path, manifest)
            raise
        finally:
            if terminal:
                self._cleanup_temporary_agent(temp_id)
                manifest["cleanup_pending"] = False
                _atomic_json(manifest_path, manifest)
        if manifest.get("cleanup_pending"):
            raise AdapterError(f"temporary agent {temp_id} requires manual cleanup")
        return root

    def _cleanup_temporary_agent(self, agent_id: str) -> None:
        # AgentVerse persists proposed skills globally even when agent memory is disabled.
        # Remove only skills owned by this unique temporary agent id.
        owned = [s for s in self.client.list_skills() if s.get("source") == f"agent:{agent_id}"]
        for skill in owned:
            name = str(skill.get("name") or "")
            if name:
                self.client.delete_skill(name)
        self.client.delete_agent(agent_id)

    def delivered(self, run_dir: Path) -> bool:
        try:
            manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
            return manifest.get("delivered") is True and (Path(run_dir) / "answer.md").is_file()
        except (OSError, json.JSONDecodeError):
            return False

    def trajectory(self, run_dir: Path, *, obs_trunc: int) -> str:
        path = Path(run_dir) / "events.json"
        if not path.is_file():
            return "(no trajectory: AgentVerse event journal unavailable)"
        events = json.loads(path.read_text(encoding="utf-8"))
        lines = []
        for event in events:
            kind = str(event.get("kind") or "event").upper()
            tool = f" tool={event['tool']}" if event.get("tool") else ""
            body = str(event.get("text") or "")[:obs_trunc]
            lines.append(f"[{kind}{tool}] {body}".rstrip())
        return "\n".join(lines)

    def deliverable_files(self, run_dir: Path) -> dict[str, str]:
        answer = self.deliverable_text(run_dir)
        return {"answer.md": answer} if answer else {}

    def deliverable_text(self, run_dir: Path) -> str:
        path = Path(run_dir) / "answer.md"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def score(self, run_dir: Path, task_id: str):
        # No ground-truth judge is configured for an arbitrary user task.
        return None


class _AgentVerseSurface:
    def __init__(self, surface):
        self.name = "agentverse"
        self._surface = surface

    def surface(self):
        if self._surface is None:
            raise AdapterError("Harness² surface was not provided")
        return self._surface
