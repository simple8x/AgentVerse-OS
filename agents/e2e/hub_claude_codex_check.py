import json, os, random, string, time, urllib.request, urllib.error

HOST = os.environ.get("EDGE_HOST")
PROJECT = os.environ.get("PROJECT", "hub-e2e")
if not HOST:
    raise SystemExit("EDGE_HOST must point at the AgentVerse OS instance under test")
if PROJECT == "alpha":
    raise SystemExit("Refusing to run Hub E2E against production-like project 'alpha'; set PROJECT=hub-e2e")
MARK = "hub-" + "".join(random.choice(string.ascii_lowercase) for _ in range(8))
created_agents, created_runs, created_sessions = [], [], []

def request(path, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"https://{HOST}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: value = json.loads(raw) if raw else {}
        except Exception: value = {}
        return e.code, value
    except (urllib.error.URLError, TimeoutError) as e:
        return 0, {"error": str(e)}

def check(label, passed, detail=""):
    print(("PASS " if passed else "FAIL ") + label + (": " + str(detail) if detail else ""), flush=True)
    if not passed:
        raise AssertionError(label + ": " + str(detail))

def run_engine(provider):
    name = f"{provider}-{MARK}"
    status, agent = request("/agents/api/agents", "POST", {
        "name": name,
        "brief": "Return the requested marker exactly. Do not use tools.",
        "provider": provider,
        "workspace": PROJECT,
        "mode": "ask",
        "account": ""
    })
    check(provider + ": agent created", status == 200 and bool(agent.get("id")), {"http": status, "error": agent.get("error")})
    aid = agent["id"]
    created_agents.append(aid)
    marker = f"{MARK}-{provider}-OK"
    status, payload = request(f"/agents/api/agents/{aid}/run", "POST", {"prompt": "Reply with exactly: " + marker})
    run = payload.get("run", {})
    check(provider + ": Hub run accepted", status == 200 and bool(run.get("id")), {"http": status, "body": payload})
    created_runs.append(run["id"])
    if run.get("session"): created_sessions.append(run["session"])
    deadline = time.time() + 240
    while time.time() < deadline:
        _, listing = request("/agents/api/runs?limit=80")
        current = next((x for x in listing.get("runs", []) if x.get("id") == run["id"]), {})
        if current.get("session") and current["session"] not in created_sessions:
            created_sessions.append(current["session"])
        if current.get("status") != "running":
            run = current
            break
        time.sleep(3)
    check(provider + ": run completed", run.get("status") == "done", {"status": run.get("status"), "reason": run.get("reason"), "summary": run.get("summary")})
    check(provider + ": exact marker returned", marker in (run.get("summary") or ""), run.get("summary"))
    sid = run.get("session")
    check(provider + ": session id recorded", bool(sid))
    _, session = request(f"/agents/api/core/projects/{PROJECT}/sessions/{sid}")
    info = session.get("info", {})
    check(provider + ": correct engine reached agentd", info.get("agent") == provider, info.get("agent"))
    check(provider + ": explicit Gate was not replaced by a saved account", not info.get("account"), info.get("account"))

try:
    for engine in ("claude", "codex"):
        run_engine(engine)
    print("ALL PASS", flush=True)
finally:
    for sid in set(created_sessions):
        request(f"/agents/api/core/projects/{PROJECT}/sessions/{sid}", "DELETE")
    for rid in created_runs:
        request(f"/agents/api/runs/{rid}", "DELETE")
    for aid in created_agents:
        request(f"/agents/api/agents/{aid}", "DELETE")
