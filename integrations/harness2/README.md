# Harness² adapter for AgentVerse-OS

This is an **experimental, read-only pilot**, not a production self-modification feature.

It reuses Harness²'s task-level recursion (run_task, Propose–Probe–Compose, selection and experience library) and adapts its generic BenchmarkAdapter seam to AgentVerse's existing Agents API. It does not vendor or fork Google's implementation.

## What is actually adapted

- Harness²'s AGENTS.md and .agents/skills/*/SKILL.md are passed as a clearly labelled **user-level prompt overlay** to an AgentVerse run.
- Each rollout uses a temporary clone of one existing AgentVerse Claude agent.
- The clone has empty memory, no attached skills, remember=false, reflect=false and can_mail=false. The adapter creates exactly one temporary manual routine with notify=never and on_question=deny; deleting the temporary agent also deletes that routine.
- The adapter requires the base agent to use mode=ask, allow only Read, Glob, Grep, and explicitly deny Bash, Write and Edit.
- AgentVerse writes proposed skills to its global catalog even when agent memory is disabled. The adapter therefore deletes only skills whose source is the unique temporary agent ID, then deletes that temporary agent and its temporary routine after the run finishes.
- Tool arguments are omitted from saved trajectories; likely secrets are redacted.
- No candidate is copied into the active agent, the global skill catalog or the live workspace. The selected harness remains a reviewable candidate under the experiment directory.

**Important limitation:** this first adapter does not change the real AgentVerse system prompt, tool definitions, permissions, scripts, plugins or subagents. It compares prompt/skill overlays for read-only analysis tasks only. It deliberately rejects scripts, hooks, plugins and subagents. A later write-capable adapter would need isolated per-candidate workspace snapshots and a separate security review.

## Prerequisites

- AgentVerse-OS with the Agents service and core API listening on loopback (defaults: 127.0.0.1:7300 and 127.0.0.1:7100). The APIs have no independent user authentication; **do not bind them to a public interface**.
- Python 3.12 or 3.13. Harness² currently declares >=3.12,<3.14.
- uv.
- A working OpenCode CLI and a provider API key exported in the environment. For example, OpenRouter uses OPENROUTER_API_KEY; Anthropic uses ANTHROPIC_API_KEY. The proposer runs with an isolated HOME and XDG config/data/state directories, external-directory access denied outside its temporary context, and shell access denied. It does not load the user's global OpenCode MCP/config files. Run this only as an unprivileged user in a disposable environment.
- A dedicated AgentVerse workspace containing a non-sensitive checkout. Do not point the pilot at production workspaces, secrets, deployment credentials or a live customer repository.

## Configure the AgentVerse agent

Create a dedicated Claude agent in AgentVerse:

1. Set its workspace to the disposable project you intend to inspect.
2. Set permission mode to ask.
3. Set rules.allow to include Read, Glob, Grep.
4. Set rules.deny to include the exact entries Bash, Write, Edit.
5. Do not grant any additional write, shell, mail or routine capability.

The adapter clones this agent for every rollout and disables its persistent learning fields. It refuses to start if the read-only policy does not match.

## Install in a dedicated directory

Do not install this into the cloudd or cloudos-agents runtime environment. Use a separate directory, preferably on the data volume:

~~~bash
mkdir -p /data/agentverse-harness2
cd /data/agentverse-harness2
git clone --depth 1 --branch feat/harness2-agentverse-pilot https://github.com/simple8x/AgentVerse-OS.git src
uv venv --python 3.12 .venv
. .venv/bin/activate
uv pip install -r src/integrations/harness2/requirements.txt
cd src
~~~

Run the module from the cloned repository root so Python can import integrations.harness2.

## Configure environment

~~~bash
export AGENTVERSE_AGENTS_URL=http://127.0.0.1:7300
export AGENTVERSE_CORE_URL=http://127.0.0.1:7100
export AGENTVERSE_AGENT_ID=<dedicated-claude-agent-id>
export AGENTVERSE_WORKSPACE=<disposable-project-name>
export AGENTVERSE_RUN_BUDGET_USD=<per-rollout-usd-cap>
export HARNESS2_IMPROVER_MODEL=<opencode-provider/model>
# If using OpenRouter, also export OPENROUTER_API_KEY.
~~~

The HARNESS2_IMPROVER_MODEL value is an OpenCode model ID such as provider/model; it must be available in the OpenCode configuration.

## Preflight only

~~~bash
python -m integrations.harness2.run \
  --task-file integrations/harness2/examples/read-only-audit.md \
  --preflight-only
~~~

No model call or AgentVerse run is made during preflight.

## One-task E2E pilot

Start with k=1 and one mode. A Harness² step uses 4k AgentVerse executor rollouts and 3k proposer sessions (so k=1 uses four executor runs and three proposer calls). The AgentVerse budget is a per-rollout cap; it does not cap OpenCode proposer spend. Set a provider-side usage limit for the proposer as well.

~~~bash
python -m integrations.harness2.run \
  --task-file integrations/harness2/examples/read-only-audit.md \
  --k 1 \
  --mode sequential \
  --run-timeout 7200 \
  --agentverse-run-budget-usd "$AGENTVERSE_RUN_BUDGET_USD" \
  --confirm-disposable-workspace
~~~

The adapter writes the Harness² run summary, candidate harnesses, transcripts and experience library under ./runs/. It prints the selected candidate path. AgentVerse run/session records are intentionally retained as evidence; the temporary agent, its routine and its owned skills are removed after a terminal run. **It does not promote that candidate.** Review it and run independent tests before considering any manual adoption.

## Tests

The adapter lifecycle tests use a fake AgentVerse client and do not need network access, AgentVerse, Harness² or model credentials:

~~~bash
python -m unittest discover -s integrations/harness2 -p 'test_*.py' -v
~~~

A live E2E requires a running AgentVerse instance and the dedicated agent described above. Do not treat the mock E2E as proof that the live API, model provider or workspace is healthy.

## Recovery and cleanup

If the process is interrupted while a rollout is still running, its manifest remains under runs/rollouts/ with cleanup_pending=true. Do not delete the agent while its run is active. Wait for the run to reach a terminal state, then remove the temporary agent (which also removes its temporary routine) and any skills whose source is agent:<temporary-agent-id> from the AgentVerse UI. If the run-start request timed out before returning a run ID, inspect the temporary agent's run list before deleting it; the request may have reached the service. The adapter intentionally leaves uncertain cases untouched and refuses to silently launch a duplicate rollout from an existing manifest.

## Pinned upstream source

- Harness² commit: 6868817518876de8fd170c6a8354daca273b6191
- License: Apache-2.0 (upstream Harness²)
- The AgentVerse adapter and tests are local integration code; they do not modify upstream Harness².
