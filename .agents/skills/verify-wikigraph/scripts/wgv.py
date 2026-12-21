"""wikiGraph verification harness: launch, doctor, drive, stop.

Run through the `wgv` wrapper next to this file, which uses the repo's .venv
interpreter (Playwright is a dev dependency there).

State:    odd/verify-wikigraph/instances/<name>/   (removed by `stop`)
Evidence: odd/verify-wikigraph/evidence/<stamp>-<journey>/  (never removed)
Logs:     odd/verify-wikigraph/logs/<name>-<stamp>.log      (kept after `stop`)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

REPO = Path(
    subprocess.check_output(
        ["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--show-toplevel"],
        text=True,
    ).strip()
)
ROOT = REPO / "odd" / "verify-wikigraph"
INSTANCES = ROOT / "instances"
EVIDENCE = ROOT / "evidence"
LOGS = ROOT / "logs"
PY = REPO / ".venv" / "bin" / "python"
STATIC_INDEX = REPO / "src" / "wikigraph" / "static" / "index.html"
# The main checkout, which is also REPO when this is not a linked worktree.
MAIN_REPO = Path(
    subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        text=True,
    ).strip()
).parent


def find_env_file() -> Path:
    """Local, git-ignored (`.env.*`) settings for verification servers only,
    e.g. WIKIGRAPH_USER_AGENT. Not exported to the shell or read by pytest.
    Worktrees don't get untracked files, so fall back to the main checkout's."""
    own = REPO / ".env.verify"
    shared = MAIN_REPO / ".env.verify"
    return own if own.is_file() or not shared.is_file() else shared


ENV_FILE = find_env_file()
DEFAULT_USER_AGENT = "wikiGraph/0.1 (educational article-link crawler)"

# Small, fast real-Wikipedia default: depth 1 of Apache Spark (es) is ~1-4
# upstream requests and roughly 100-200 nodes.
DEFAULT_SEED = "Apache Spark"

# Strip anything that could turn this local instance into a production one or
# point it at a real database.
STRIP_ENV = re.compile(r"^(WIKIGRAPH_ENV|SUPABASE_.*|DATABASE_URL|PG.*|WIKIGRAPH_OPERATOR_CANCEL_TOKEN)$")


# ---------------------------------------------------------------- utilities
def load_env_file() -> dict[str, str]:
    """KEY=VALUE lines from .env.verify; blank lines and # comments ignored."""
    if not ENV_FILE.is_file():
        return {}
    values: dict[str, str] = {}
    for number, raw in enumerate(ENV_FILE.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            die(f"{ENV_FILE}:{number}: expected KEY=VALUE")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if STRIP_ENV.match(key):
            die(f"{ENV_FILE}:{number}: {key} is not allowed; verification servers never use production settings")
        values[key] = value
    return values


def user_agent() -> str:
    return load_env_file().get("WIKIGRAPH_USER_AGENT") or os.environ.get("WIKIGRAPH_USER_AGENT") or DEFAULT_USER_AGENT


def die(message: str, code: int = 1) -> None:
    print(f"wgv: {message}", file=sys.stderr)
    sys.exit(code)


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def http(url: str, *, method: str = "GET", body: Any = None, timeout: float = 10) -> tuple[int, str]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)
    # Wikimedia rejects urllib's default UA with 403; reuse the app's identity.
    request.add_header("User-Agent", user_agent())
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()
    except (urllib.error.URLError, OSError) as exc:
        return 0, str(exc)


def instance_dir(name: str) -> Path:
    return INSTANCES / name


def load_instance(name: str) -> dict[str, Any]:
    path = instance_dir(name) / "instance.json"
    if not path.is_file():
        die(f"no instance named {name!r}; run `wgv launch --name {name}` first")
    return json.loads(path.read_text())


def pid_cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
    except OSError:
        return ""


def ours(inst: dict[str, Any]) -> bool:
    """The recorded pid is alive and is still the uvicorn we started."""
    cmd = pid_cmdline(inst["pid"])
    return "wikigraph.app:app" in cmd and f"--port {inst['port']}" in cmd


def listening_pids(port: int) -> set[int]:
    out = subprocess.run(["ss", "-Hltnp", f"sport = :{port}"], capture_output=True, text=True).stdout
    return {int(pid) for pid in re.findall(r"pid=(\d+)", out)}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def git_head() -> str:
    return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()


def frontend_drift() -> list[str]:
    """Uncommitted frontend source changes that the committed bundle won't show."""
    out = subprocess.run(
        ["git", "-C", str(REPO), "status", "--porcelain", "--", "frontend/src", "frontend/index.html", "src/wikigraph/static"],
        capture_output=True, text=True,
    ).stdout
    return [line for line in out.splitlines() if line.strip()]


# ------------------------------------------------------------------- launch
def cmd_launch(args: argparse.Namespace) -> None:
    directory = instance_dir(args.name)
    if (directory / "instance.json").is_file():
        inst = json.loads((directory / "instance.json").read_text())
        if ours(inst):
            die(f"instance {args.name!r} already running at {inst['url']} (pid {inst['pid']}); "
                f"use it, or `wgv stop --name {args.name}`")
        shutil.rmtree(directory)  # stale state from a crashed run
    if not PY.is_file():
        die("missing .venv; run `uv sync --all-groups` in the repo root")
    if args.build:
        subprocess.run(["npm", "--prefix", str(REPO / "frontend"), "run", "build"], check=True)
    if not STATIC_INDEX.is_file():
        die("frontend bundle missing; rerun with --build (needs `npm --prefix frontend ci` once)")

    port = args.port or free_port()
    if listening_pids(port):
        die(f"port {port} already has a listener; pick another --port")
    directory.mkdir(parents=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / f"{args.name}-{stamp()}.log"
    # Precedence: shell < .env.verify < --env.
    env = {k: v for k, v in os.environ.items() if not STRIP_ENV.match(k)}
    env.update(load_env_file())
    for pair in args.env:
        key, _, value = pair.partition("=")
        env[key] = value
    log = open(log_path, "w")
    proc = subprocess.Popen(
        [str(PY), "-m", "uvicorn", "wikigraph.app:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    )
    url = f"http://127.0.0.1:{port}"
    inst = {
        "name": args.name, "pid": proc.pid, "pgid": proc.pid, "port": port, "url": url,
        "log": str(log_path), "head": git_head(), "started": stamp(),
        "user_agent_configured": bool(env.get("WIKIGRAPH_USER_AGENT")),
        "env_file": str(ENV_FILE) if ENV_FILE.is_file() else None,
        "frontend_drift_at_launch": frontend_drift(),
    }
    (directory / "instance.json").write_text(json.dumps(inst, indent=2))

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            die(f"server exited with {proc.returncode}; see {log_path}")
        status, _ = http(f"{url}/readyz", timeout=2)
        if status == 200:
            ok, problems = usable(url)
            if ok:
                print(json.dumps(inst, indent=2))
                print(f"READY {url}")
                if inst["frontend_drift_at_launch"]:
                    print("WARNING: frontend sources differ from HEAD; the served bundle may be stale. "
                          "Relaunch with --build to verify frontend changes.")
                return
            die("server answers but is not usable: " + "; ".join(problems))
        time.sleep(0.25)
    die(f"server not ready within 30s; see {log_path}")


def usable(url: str) -> tuple[bool, list[str]]:
    """Ready means the page and its bundle load, not just that /readyz answers."""
    problems: list[str] = []
    status, html = http(f"{url}/")
    has_form = 'id="launch-form"' in html
    if status != 200 or not has_form:
        problems.append(f"GET / -> {status}, launch form present={has_form}")
        return False, problems
    for asset in re.findall(r'(?:src|href)="(/assets/[^"]+)"', html):
        asset_status, _ = http(f"{url}{asset}")
        if asset_status != 200:
            problems.append(f"{asset} -> {asset_status}")
    return not problems, problems


# ------------------------------------------------------------------- doctor
def cmd_doctor(args: argparse.Namespace) -> None:
    inst = load_instance(args.name)
    checks: list[tuple[str, bool, str]] = []
    alive = ours(inst)
    checks.append(("process is our uvicorn", alive, f"pid {inst['pid']}"))
    owners = listening_pids(inst["port"])
    checks.append(("port owned by our process", inst["pid"] in owners, f"port {inst['port']} listeners {sorted(owners)}"))
    status, body = http(f"{inst['url']}/healthz")
    checks.append(("/healthz", status == 200, f"{status} {body[:80]}"))
    status, body = http(f"{inst['url']}/readyz")
    checks.append(("/readyz", status == 200, f"{status} {body[:80]}"))
    ok, problems = usable(inst["url"])
    checks.append(("page + bundle load", ok, "; ".join(problems) or "launch form and assets 200"))
    head = git_head()
    checks.append(("build matches HEAD", head == inst["head"], f"launched {inst['head'][:9]}, HEAD {head[:9]}"))
    drift = frontend_drift()
    checks.append(("committed bundle current", not drift, "; ".join(drift) or "no uncommitted frontend changes"))
    status, _ = http("https://es.wikipedia.org/w/api.php?action=query&meta=siteinfo&format=json", timeout=8)
    checks.append(("Wikipedia reachable", status == 200, f"HTTP {status}"))
    checks.append(("User-Agent configured", inst["user_agent_configured"],
                   f"WIKIGRAPH_USER_AGENT set (env file: {inst.get('env_file') or 'none'})" if inst["user_agent_configured"]
                   else f"default UA: Wikimedia caps it at ~10 req/min; set it in {ENV_FILE.name}"))
    failed = False
    for label, passed, detail in checks:
        soft = label in {"committed bundle current", "User-Agent configured"}
        mark = "ok  " if passed else ("warn" if soft else "FAIL")
        failed |= not passed and not soft
        print(f"[{mark}] {label}: {detail}")
    print(f"log: {inst['log']}")
    sys.exit(1 if failed else 0)


# --------------------------------------------------------------------- stop
def cmd_stop(args: argparse.Namespace) -> None:
    directory = instance_dir(args.name)
    if not (directory / "instance.json").is_file():
        print(f"no instance {args.name!r}; nothing to stop")
        return
    inst = json.loads((directory / "instance.json").read_text())
    if ours(inst):
        os.killpg(inst["pgid"], signal.SIGTERM)
        for _ in range(40):
            if not ours(inst):
                break
            time.sleep(0.25)
        else:
            os.killpg(inst["pgid"], signal.SIGKILL)
        print(f"stopped {args.name} (pid {inst['pid']})")
    else:
        print(f"pid {inst['pid']} is not our server any more; not killing anything")
    shutil.rmtree(directory)
    print(f"removed {directory}; log kept at {inst['log']}; evidence kept under {EVIDENCE}")


def cmd_list(_: argparse.Namespace) -> None:
    for path in sorted(INSTANCES.glob("*/instance.json")):
        inst = json.loads(path.read_text())
        print(f"{inst['name']}\t{inst['url']}\tpid {inst['pid']}\t{'up' if ours(inst) else 'DEAD'}")


# ------------------------------------------------------------------ journeys
NODE_POS_JS = """
(node) => {
  const e = window.__wikigraph;
  const a = e.graph.getNodeAttributes(node);
  const p = e.sigma.graphToViewport({ x: a.x, y: a.y });
  const r = document.getElementById('graph').getBoundingClientRect();
  return { x: r.left + p.x, y: r.top + p.y };
}
"""
EMPTY_POINT_JS = """
() => {
  const sigma = window.__wikigraph.sigma;
  const r = document.getElementById('graph').getBoundingClientRect();
  for (let y = 20; y < r.height - 20; y += 20)
    for (let x = 20; x < r.width - 20; x += 20) {
      if (!sigma.getNodeAtPosition({ x, y })) return { x: r.left + x, y: r.top + y };
    }
  return null;
}
"""


class Journey:
    def __init__(self, name: str, url: str, out: Path) -> None:
        self.name, self.url, self.out = name, url, out
        self.checks: list[dict[str, Any]] = []
        self.console: list[str] = []
        self.step = 0

    def check(self, label: str, passed: bool, detail: Any = "") -> bool:
        self.checks.append({"check": label, "passed": bool(passed), "detail": detail})
        print(f"  [{'ok  ' if passed else 'FAIL'}] {label}: {detail}")
        return bool(passed)

    async def capture(self, page: Any, label: str) -> None:
        self.step += 1
        base = self.out / f"{self.step:02d}-{label}"
        await page.screenshot(path=f"{base}.png", full_page=True)
        aria = await page.locator("body").aria_snapshot()
        Path(f"{base}.aria.txt").write_text(f"url: {page.url}\n{aria}\n")

    def save_json(self, label: str, data: Any) -> None:
        (self.out / f"{label}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))

    def finish(self) -> bool:
        passed = all(c["passed"] for c in self.checks) and bool(self.checks)
        (self.out / "console.txt").write_text("\n".join(self.console) + "\n")
        (self.out / "journey.json").write_text(json.dumps(
            {"journey": self.name, "url": self.url, "passed": passed, "checks": self.checks,
             "head": git_head(), "finished": stamp()}, indent=2, ensure_ascii=False))
        print(f"{'PASS' if passed else 'FAIL'} {self.name} -> {self.out}")
        return passed


def api_run(url: str, seed: str, language: str, depth: int, cap: int, timeout: float) -> str:
    """Precondition helper: a completed run created through the public API."""
    status, body = http(f"{url}/api/runs", method="POST",
                        body={"seed": seed, "language": language, "depth": depth, "nodeCap": cap})
    if status != 201:
        die(f"POST /api/runs -> {status} {body}")
    run_id = json.loads(body)["runId"]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, state = http(f"{url}/api/runs/{run_id}")
        current = json.loads(state)
        if current["status"] == "completed":
            return run_id
        if current["status"] in {"failed", "expired", "recoverable", "overload_waiting"}:
            die(f"precondition run {run_id} ended {current['status']}: {current.get('error')}")
        time.sleep(1)
    die(f"precondition run {run_id} not completed within {timeout}s")
    return ""


async def wait_graph(page: Any, timeout_ms: int) -> None:
    await page.wait_for_function(
        "() => window.__wikigraph && document.getElementById('graph-status-label').textContent === 'Ready'",
        timeout=timeout_ms)


async def j_launch(page: Any, j: Journey, args: argparse.Namespace) -> None:
    await page.goto(j.url + "/")
    await page.get_by_role("form", name="Create a graph").wait_for()
    await j.capture(page, "landing")
    await page.get_by_label("Wikipedia article").fill(args.seed)
    # The edition comes from a pasted link or the browser language (the
    # context locale follows --language). Depth sits under the preview.
    await page.wait_for_function(
        "() => ['ready', 'suggestions', 'not-found', 'network-error'].includes(document.getElementById('app').dataset.state)",
        timeout=30_000)
    if await page.get_attribute("#app", "data-state") == "suggestions":
        # Pick the first suggestion of the wanted edition, as a reader would:
        # the open list covers the button.
        edition = "Español" if args.language == "es" else "English"
        await page.locator("#launch-suggestions [role=option]").filter(has_text=edition).first.click()
        await page.wait_for_function(
            "() => ['ready', 'not-found', 'network-error'].includes(document.getElementById('app').dataset.state)",
            timeout=30_000)
    if await page.locator("#launch-depth").is_visible():
        await page.locator("#launch-depth label").filter(has_text=str(args.depth)).click()
    j.check("depth control set", await page.locator(f'#launch-depth input[value="{args.depth}"]').is_checked())
    await j.capture(page, "preview")
    async with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as created:
        await page.locator("#launch-submit").click()
    response = await created.value
    j.check("POST carries depth and edition",
            (response.request.post_data_json["depth"], response.request.post_data_json["language"]) == (args.depth, args.language),
            response.request.post_data_json)
    body = await response.json()
    j.check("POST /api/runs -> 201", response.status == 201, body)
    run_id = body.get("runId", "")
    await page.wait_for_function(f"() => new URL(location.href).searchParams.get('run') === {json.dumps(run_id)}")
    j.check("URL carries ?run=", True, page.url)
    await j.capture(page, "running")
    j.check("graph view shows in place", await page.get_attribute("#app", "data-view") == "graph")
    await wait_graph(page, args.timeout * 1000)
    await j.capture(page, "completed")
    _, state_body = http(f"{j.url}/api/runs/{run_id}")
    _, graph_body = http(f"{j.url}/api/runs/{run_id}/graph")
    state, graph = json.loads(state_body), json.loads(graph_body)
    j.save_json("run-state", state)
    j.save_json("graph-summary", {k: graph.get(k) for k in ("runId", "seed", "language", "depth", "truncated", "crawled", "discovered", "communityCount", "modularity")}
                | {"nodes": len(graph["nodes"]), "edges": len(graph["edges"])})
    j.check("API status completed", state["status"] == "completed", state["status"])
    j.check("API run matches launch", (state["language"], state["depth"]) == (args.language, args.depth), (state["language"], state["depth"]))
    shown = (await page.locator("#fact-crawled").inner_text(), await page.locator("#fact-found").inner_text())
    api = (f"{state['crawled']:,}", f"{state['discovered']:,}")
    j.check("UI counters match API", shown == api, {"ui": shown, "api": api})
    links = await page.locator("#fact-links").inner_text()
    j.check("UI links match API", links == f"{len(graph['edges']):,}", {"ui": links, "api": len(graph["edges"])})
    canvas_nodes = await page.evaluate("() => window.__wikigraph.graph.order")
    j.check("canvas node count == graph nodes", canvas_nodes == len(graph["nodes"]), {"canvas": canvas_nodes, "api": len(graph["nodes"])})
    j.check("discovered == node count", graph["discovered"] == len(graph["nodes"]), graph["discovered"])
    titles = {n["title"] for n in graph["nodes"]}
    dangling = [e for e in graph["edges"] if e["source"] not in titles or e["target"] not in titles][:5]
    j.check("no dangling edges", not dangling, dangling)
    seed_nodes = [n["title"] for n in graph["nodes"] if n["isSeed"]]
    j.check("one seed node", len(seed_nodes) == 1, seed_nodes)
    j.check("graph title shows seed", await page.locator("#graph-title").inner_text() == graph["seed"], graph["seed"])
    (j.out / "run-id.txt").write_text(run_id + "\n")


async def j_reopen(page: Any, j: Journey, args: argparse.Namespace) -> None:
    run_id = args.run or api_run(j.url, args.seed, args.language, args.depth, args.cap, args.timeout)
    j.check("run id", bool(run_id), run_id)
    await page.goto(f"{j.url}/?run={run_id}&color=level")
    await wait_graph(page, 15_000)
    await j.capture(page, "reopened")
    _, graph_body = http(f"{j.url}/api/runs/{run_id}/graph")
    graph = json.loads(graph_body)
    j.check("canvas node count == graph nodes", await page.evaluate("() => window.__wikigraph.graph.order") == len(graph["nodes"]), len(graph["nodes"]))
    j.check("lens restored from ?color=level", await page.evaluate("() => window.__wikigraph.getLens()") == "level")
    j.check("Level lens button pressed", await page.locator("#lens-level").get_attribute("aria-pressed") == "true")
    j.check("status Ready", await page.locator("#graph-status-label").inner_text() == "Ready")
    await page.goto(f"{j.url}/?run=00000000-0000-4000-8000-000000000000")
    await page.wait_for_function("() => document.getElementById('notice').textContent.length > 0")
    notice = await page.locator("#notice").inner_text()
    await j.capture(page, "unknown-run")
    j.check("unknown run shows a notice", bool(notice), notice)


async def j_select(page: Any, j: Journey, args: argparse.Namespace) -> None:
    run_id = args.run or api_run(j.url, args.seed, args.language, args.depth, args.cap, args.timeout)
    await page.goto(f"{j.url}/?run={run_id}")
    await wait_graph(page, 15_000)
    await page.wait_for_function("() => window.__wikigraph.getState() === 'static'", timeout=20_000)
    seed = await page.evaluate("() => window.__wikigraph.graph.findNode((n, a) => a.isSeed)")
    pos = await page.evaluate(NODE_POS_JS, seed)
    await page.mouse.move(pos["x"], pos["y"])
    await page.wait_for_function(f"() => window.__wikigraph.getSpotlight() === {json.dumps(seed)}")
    j.check("hover spotlights seed", True, seed)
    await j.capture(page, "hover")
    await page.mouse.click(pos["x"], pos["y"])
    await page.wait_for_function("() => !document.getElementById('selection').hidden")
    await j.capture(page, "pinned")
    j.check("pinned == seed", await page.evaluate("() => window.__wikigraph.getSelected()") == seed)
    j.check("selected title", await page.locator("#selection-title").inner_text() == seed, seed)
    degree = await page.evaluate(f"() => window.__wikigraph.graph.degree({json.dumps(seed)})")
    j.check("selected links", await page.locator("#selection-links").inner_text() == f"{degree:,} in this graph", degree)
    community = await page.locator("#selection-community-name").inner_text()
    j.check("community named after an article", await page.evaluate(f"() => window.__wikigraph.graph.hasNode({json.dumps(community)})"), community)
    href = await page.get_by_role("link", name="Open on Wikipedia").get_attribute("href")
    j.check("selected links to edition", href.startswith(f"https://{args.language}.wikipedia.org/wiki/"), href)
    # Human pacing: Sigma folds two clicks within ~300 ms (anywhere) into a
    # double-click, which zooms the camera and emits no clickStage.
    await page.wait_for_timeout(700)
    empty = await page.evaluate(EMPTY_POINT_JS)
    j.check("found empty backdrop point", empty is not None, empty)
    if empty:
        await page.mouse.click(empty["x"], empty["y"])
        await page.wait_for_function("() => document.getElementById('selection').hidden")
        j.check("backdrop click clears selection", await page.evaluate("() => window.__wikigraph.getSelected()") is None)
        await j.capture(page, "cleared")


async def j_lens(page: Any, j: Journey, args: argparse.Namespace) -> None:
    run_id = args.run or api_run(j.url, args.seed, args.language, args.depth, args.cap, args.timeout)
    await page.goto(f"{j.url}/?run={run_id}")
    await wait_graph(page, 15_000)
    j.check("default lens community", await page.evaluate("() => window.__wikigraph.getLens()") == "community")
    first = (await page.locator("#legend .legend-label").all_inner_texts())[:1]
    named = bool(first) and await page.evaluate(f"() => window.__wikigraph.graph.hasNode({json.dumps(first[0])})")
    j.check("legend names communities after articles", named, first)
    await j.capture(page, "community")
    await page.get_by_role("button", name="Level").click()
    await page.wait_for_function("() => window.__wikigraph.getLens() === 'level'")
    j.check("URL ?color=level", "color=level" in page.url, page.url)
    legend = await page.locator("#legend li").all_inner_texts()
    levels = await page.evaluate("() => [...new Set(window.__wikigraph.graph.mapNodes((n, a) => a.level))].length")
    j.check("legend has one entry per level", len(legend) == levels, {"legend": legend, "levels": levels})
    await j.capture(page, "level")
    await page.reload()
    await wait_graph(page, 15_000)
    j.check("lens survives reload", await page.evaluate("() => window.__wikigraph.getLens()") == "level")


async def j_search(page: Any, j: Journey, args: argparse.Namespace) -> None:
    run_id = args.run or api_run(j.url, args.seed, args.language, args.depth, args.cap, args.timeout)
    await page.goto(f"{j.url}/?run={run_id}")
    await wait_graph(page, 15_000)
    await page.evaluate("() => { window.__wgvMarker = true; }")
    field = page.get_by_placeholder("New graph from an article")
    await field.focus()
    j.check("focus opens search", await page.get_attribute("#app", "data-search") == "open")
    j.check("details hidden while searching", not await page.locator("#details").is_visible())
    j.check("depth and Create graph shown", await page.locator("#launch-depth").is_visible() and await page.locator("#launch-submit").is_visible())
    await j.capture(page, "search-open")
    await page.keyboard.press("Escape")
    j.check("Escape brings details back", await page.get_attribute("#app", "data-search") == "collapsed" and await page.locator("#details").is_visible())
    await field.click()
    await page.locator("#launch-depth label").filter(has_text="1").click()
    await field.fill(args.seed)
    await page.wait_for_function(
        "() => ['ready', 'suggestions', 'not-found', 'network-error'].includes(document.getElementById('app').dataset.state)",
        timeout=30_000)
    if await page.get_attribute("#app", "data-state") == "suggestions":
        # The open list covers the button, as on the landing: pick, as a reader would.
        edition = "Español" if args.language == "es" else "English"
        await page.locator("#launch-suggestions [role=option]").filter(has_text=edition).first.click()
    async with page.expect_response(lambda r: r.url.endswith("/api/runs") and r.request.method == "POST") as created:
        await page.locator("#launch-submit").click()
    new_id = (await (await created.value).json()).get("runId", "")
    await page.wait_for_function(f"() => new URL(location.href).searchParams.get('run') === {json.dumps(new_id)}")
    j.check("new graph swaps in place, no page load", await page.evaluate("() => window.__wgvMarker === true"))
    j.check("search collapsed after create", await page.get_attribute("#app", "data-search") == "collapsed")
    await wait_graph(page, args.timeout * 1000)
    await j.capture(page, "swapped")
    await page.go_back()
    await page.wait_for_function(f"() => new URL(location.href).searchParams.get('run') === {json.dumps(run_id)}")
    await wait_graph(page, 15_000)
    j.check("back returns to the first graph in place", await page.evaluate("() => window.__wgvMarker === true"))


async def j_launch_errors(page: Any, j: Journey, args: argparse.Namespace) -> None:
    await page.goto(j.url + "/")
    seed = page.get_by_label("Wikipedia article")
    submit = page.locator("#launch-submit")
    # Not an es/en article link: blocked in the browser, nothing is posted.
    posts: list[Any] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    await seed.fill("https://fr.wikipedia.org/wiki/Paris")
    await submit.click()
    message = await page.locator("#launch-message").inner_text()
    j.check("invalid-url: inline message", "Not a Wikipedia article link" in message, message)
    j.check("invalid-url: nothing posted", posts == [], posts)
    await j.capture(page, "invalid-url")
    cases = [
        ("missing-article", "Zzqxv nonexistent article 8841"),
        ("non-article", "Wikipedia:Portada"),
    ]
    for label, value in cases:
        await seed.fill(value)
        async with page.expect_response(lambda r: r.url.endswith("/api/runs")) as created:
            await submit.click()
        response = await created.value
        await page.get_by_role("alert").wait_for()
        alert = await page.get_by_role("alert").inner_text()
        j.check(f"{label}: rejected 4xx", 400 <= response.status < 500, {"status": response.status, "body": await response.json()})
        j.check(f"{label}: inline alert", bool(alert), alert)
        j.check(f"{label}: form released", await seed.is_enabled())
        j.check(f"{label}: stays on landing", "run=" not in page.url, page.url)
        await j.capture(page, label)


JOURNEYS = {
    "launch": j_launch, "reopen": j_reopen, "select": j_select,
    "lens": j_lens, "search": j_search, "launch-errors": j_launch_errors,
}


async def run_journey(args: argparse.Namespace) -> bool:
    from playwright.async_api import async_playwright

    inst = load_instance(args.name)
    if not ours(inst):
        die(f"instance {args.name!r} is not running; run `wgv doctor --name {args.name}`")
    out = Path(args.out) if args.out else EVIDENCE / f"{stamp()}-{args.journey}"
    out.mkdir(parents=True, exist_ok=True)
    j = Journey(args.journey, inst["url"], out)
    print(f"journey {args.journey} against {inst['url']} -> {out}")
    async with async_playwright() as driver:
        browser = await driver.chromium.launch(headless=not args.headed)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 860},
            locale="es-ES" if args.language == "es" else "en-US",
            record_video_dir=str(out / "video") if args.video else None,
        )
        page = await context.new_page()
        page.on("console", lambda m: j.console.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda e: j.console.append(f"pageerror: {e}"))
        try:
            await JOURNEYS[args.journey](page, j, args)
        except Exception as exc:  # a timeout is a failed journey, with evidence
            j.check("journey completed without exception", False, f"{type(exc).__name__}: {exc}")
            try:
                await j.capture(page, "failure")
            except Exception:
                pass
        await context.close()
        await browser.close()
    page_errors = [line for line in j.console if line.startswith("pageerror")]
    j.check("no uncaught page errors", not page_errors, page_errors)
    return j.finish()


def cmd_journey(args: argparse.Namespace) -> None:
    sys.exit(0 if asyncio.run(run_journey(args)) else 1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="wgv", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("launch", help="start an isolated local instance")
    p.add_argument("--name", default="default")
    p.add_argument("--port", type=int, default=0, help="default: a free loopback port")
    p.add_argument("--build", action="store_true", help="rebuild the frontend bundle first (rewrites tracked src/wikigraph/static)")
    p.add_argument("--env", action="append", default=[], metavar="K=V", help="extra server env, repeatable")
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("doctor", help="read-only health check of an instance")
    p.add_argument("--name", default="default")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("stop", help="stop the instance this harness started; keeps logs and evidence")
    p.add_argument("--name", default="default")
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("list", help="list harness instances")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("journey", help="drive a mapped feature in Chromium and capture evidence")
    p.add_argument("journey", choices=sorted(JOURNEYS))
    p.add_argument("--name", default="default")
    p.add_argument("--run", help="reuse a completed run id instead of creating one via the API")
    p.add_argument("--seed", default=DEFAULT_SEED)
    p.add_argument("--language", default="es", choices=["es", "en"])
    p.add_argument("--depth", type=int, default=1, choices=[1, 2, 3])
    p.add_argument("--cap", type=int, default=500, help="node cap for API-created precondition runs")
    p.add_argument("--timeout", type=int, default=180, help="seconds to wait for a crawl to complete")
    p.add_argument("--out", help="evidence dir (default odd/verify-wikigraph/evidence/<stamp>-<journey>)")
    p.add_argument("--video", action="store_true", help="also record a .webm of the session")
    p.add_argument("--headed", action="store_true")
    p.set_defaults(func=cmd_journey)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
