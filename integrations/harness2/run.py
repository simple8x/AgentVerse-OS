"""Run one Harness² task through a read-only AgentVerse agent."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .adapter import AdapterError, AgentVerseClient, AgentVerseTaskAdapter


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--task-file", type=Path, required=True)
    p.add_argument("--agent-id", default=os.getenv("AGENTVERSE_AGENT_ID", ""))
    p.add_argument("--workspace", default=os.getenv("AGENTVERSE_WORKSPACE", ""))
    p.add_argument("--agents-url", default=os.getenv("AGENTVERSE_AGENTS_URL", "http://127.0.0.1:7300"))
    p.add_argument("--core-url", default=os.getenv("AGENTVERSE_CORE_URL", "http://127.0.0.1:7100"))
    p.add_argument("--proposer-model", default=os.getenv("HARNESS2_IMPROVER_MODEL", ""))
    p.add_argument("--runs-root", type=Path, default=Path("./runs"))
    p.add_argument("--base-harness", type=Path, default=Path(__file__).parent / "base_harness")
    p.add_argument("--mode", choices=("parallel", "sequential"), default="sequential")
    p.add_argument("--k", type=int, default=1)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--tag", default="agentverse-pilot")
    p.add_argument("--run-timeout", type=int, default=7200)
    p.add_argument("--poll-interval", type=float, default=3.0)
    p.add_argument("--proposer-timeout", type=int, default=3600)
    p.add_argument("--agentverse-run-budget-usd", type=float, default=os.getenv("AGENTVERSE_RUN_BUDGET_USD"))
    p.add_argument("--effort", default="high")
    p.add_argument("--preflight-only", action="store_true")
    p.add_argument("--confirm-disposable-workspace", action="store_true")
    return p


def _check_runtime(args) -> AgentVerseTaskAdapter:
    if sys.version_info < (3, 12) or sys.version_info >= (3, 14):
        raise AdapterError("Harness² requires Python 3.12 or 3.13")
    if not args.agent_id:
        raise AdapterError("set AGENTVERSE_AGENT_ID or pass --agent-id")
    if not args.workspace:
        raise AdapterError("set AGENTVERSE_WORKSPACE or pass --workspace")
    if not args.task_file.is_file():
        raise AdapterError(f"task file does not exist: {args.task_file}")
    if not args.base_harness.is_dir():
        raise AdapterError(f"base harness directory does not exist: {args.base_harness}")
    client = AgentVerseClient(args.agents_url, args.core_url)
    return AgentVerseTaskAdapter(
        client=client,
        agent_id=args.agent_id,
        workspace=args.workspace,
        task_file=args.task_file,
        runs_root=args.runs_root,
        base_harness=args.base_harness,
        timeout=args.run_timeout,
        poll_interval=args.poll_interval,
        max_run_usd=args.agentverse_run_budget_usd,
    )


def _make_proposer(channel, audit_dir: Path):
    from harness2 import config
    from harness2.core.proposer import Proposer, _opencode_cost, _opencode_stdout

    class ProposerUsingInstalledOpenCode(Proposer):
        def env(self) -> dict[str, str]:
            # Do not forward the host's general environment to the model process.
            provider_keys = config.provider_keys(self.spec.model)
            keep = set(provider_keys or ())
            if self.spec.model.startswith("openrouter/"):
                keep.add("OPENROUTER_API_KEY")
            safe = {
                "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP",
                "TERM", "NO_COLOR", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS",
            }
            out = {key: value for key, value in os.environ.items() if key in safe or key in keep}
            return out

        def _opencode(self, cwd: Path, mission: str, system: str, wall: int):
            cli = shutil.which("opencode")
            if not cli:
                return "", 0.0, "opencode CLI not found on PATH; install it in the isolated pilot environment"
            (cwd / "MISSION.md").write_text(
                (f"{system}\n\n---\n\n" if system else "") + mission, encoding="utf-8"
            )
            output = cwd / "output"
            output.mkdir(exist_ok=True)
            env = self.env()
            isolated_home = cwd / ".home"
            isolated_home.mkdir(exist_ok=True)
            env["HOME"] = str(isolated_home)
            env["OPENCODE_PERMISSION"] = json.dumps({
                "external_directory": {"*": "deny", str(cwd): "allow", f"{cwd}/**": "allow"},
                "bash": "deny",
            })
            env["XDG_CONFIG_HOME"] = str(cwd / ".occonfig")
            env["XDG_DATA_HOME"] = str(cwd / ".ocdata")
            env["XDG_STATE_HOME"] = str(cwd / ".ocstate")
            prompt = (
                "Read MISSION.md first. Do what it asks. Reply with the requested output "
                "as your final message AND save it verbatim to output/answer.md."
            )
            cmd = [
                cli, "run", prompt, "--dir", str(cwd),
                "--model", self.spec.model, "--format", "json",
            ]
            if self.spec.effort:
                cmd += ["--variant", self.spec.effort]
            try:
                proc = subprocess.run(
                    cmd, cwd=cwd, env=env, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=wall,
                )
            except subprocess.TimeoutExpired:
                raise
            cost = _opencode_cost(proc.stdout)
            text, error = _opencode_stdout(proc.stdout)
            if error:
                return "", cost, error
            answer = output / "answer.md"
            if answer.is_file() and answer.read_text(encoding="utf-8", errors="replace").strip():
                return answer.read_text(encoding="utf-8", errors="replace"), cost, ""
            if text.strip():
                return text, cost, ""
            tail = (proc.stderr or "").strip()[-400:]
            return "", cost, f"opencode exited {proc.returncode}: {tail or 'empty reply'}"

    return ProposerUsingInstalledOpenCode(
        channel, audit_dir=audit_dir, attempts=2
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    os.umask(0o077)
    if args.k < 1 or args.run_timeout < 1 or args.proposer_timeout < 1 or args.poll_interval <= 0:
        raise SystemExit("--k and timeouts must be positive")
    try:
        adapter = _check_runtime(args)
        preflight = adapter.preflight()
        if args.preflight_only:
            if not shutil.which("opencode"):
                raise AdapterError("opencode CLI not found on PATH")
            print(json.dumps({"preflight": "PASS", **preflight}, ensure_ascii=False, indent=2))
            return 0
        if not args.confirm_disposable_workspace:
            raise AdapterError("before a live run, pass --confirm-disposable-workspace only after verifying this workspace is disposable and contains no secrets")
        if args.agentverse_run_budget_usd is None or args.agentverse_run_budget_usd <= 0:
            raise AdapterError("set --agentverse-run-budget-usd or AGENTVERSE_RUN_BUDGET_USD to a positive per-run cap")
        if not args.proposer_model or "/" not in args.proposer_model:
            raise AdapterError("set HARNESS2_IMPROVER_MODEL to an OpenCode provider/model id")
        if not shutil.which("opencode"):
            raise AdapterError("opencode CLI not found on PATH")
        # Import the pinned upstream engine only after all local preflight checks pass.
        from harness2.core import schedule
        from harness2.core.library import Library
        from harness2.core.spec import BenchPrompts, BenchSpec, ChannelSpec
        from harness2.core.tree import validate
        from harness2.substrate.codex import CODEX_SURFACE

        channel = ChannelSpec(
            kind="opencode", model=args.proposer_model,
            effort=args.effort, timeout=args.proposer_timeout,
        )
        adapter._surface = CODEX_SURFACE
        adapter.substrate = type(
            "AgentVerseSurface",
            (),
            {"name": "agentverse", "surface": lambda self: CODEX_SURFACE},
        )()
        adapter._tree_validator = validate
        adapter.spec = BenchSpec(
            name="agentverse",
            runs_root=args.runs_root.resolve(),
            install_mode="codex_root",
            prompts=BenchPrompts(
                work="Complete the user-provided read-only analysis task using the supplied project context.",
                domain_word="task domain",
                inv_levers="Use precise source references, separate evidence from inference, and report unknowns.",
                dom_levers="Prioritize concrete defects, security boundaries, reproducible observations and actionable next steps.",
                yardstick="A useful report is accurate, concise, traceable and explicit about uncertainty.",
                deliverable_word="analysis report",
            ),
            channels={"proposer": channel, "selector": channel},
            domain_word="task domain",
            allow_subagents=False,
            state_deliverable=True,
            proposer_deliverables="contents",
            obs_trunc=50_000,
        )
        audit_dir = args.runs_root.resolve() / "audit"
        audit_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(audit_dir, 0o700)
        prop = _make_proposer(channel, audit_dir)
        mode = "agg" if args.mode == "parallel" else "seq"
        library = Library(
            root=args.runs_root.resolve() / "library" / mode,
            domain="general",
            surface=CODEX_SURFACE,
        )
        result = schedule.run_task(
            adapter.task_file.stem,
            args.k,
            adapter=adapter,
            prop=prop,
            runs_root=args.runs_root.resolve(),
            modes=(mode,),
            seed=args.seed,
            tag=args.tag,
            libraries={mode: library},
        )
        namespace = schedule.Namespace(
            "agentverse", "agentverse", mode, args.k, seed=args.seed, tag=args.tag
        )
        selection = result.selections.get(mode) or {}
        label = selection.get("chosen_label")
        candidate = (
            namespace.task_dir(args.runs_root.resolve(), adapter.task_file.stem)
            / "harnesses" / str(label)
            if label else None
        )
        summary = {
            "status": result.status,
            "task_id": adapter.task_file.stem,
            "mode": args.mode,
            "k": args.k,
            "selection": selection,
            "candidate_path": str(candidate) if candidate and candidate.exists() else None,
            "promoted": False,
            "summary_path": str(
                namespace.task_dir(args.runs_root.resolve(), adapter.task_file.stem) / "summary.json"
            ),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if result.status == "ok" else 1
    except (AdapterError, RuntimeError, ValueError, OSError, ImportError) as exc:
        print(f"BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
