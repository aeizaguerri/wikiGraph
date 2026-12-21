"""Shared graph fixtures and browser-observable physics helpers."""

import re
from pathlib import Path
from typing import Any

from tests.support.browser import BOOT_TIMEOUT
from tests.support.mediawiki import FakeMediaWiki

_EXPERIENCE_JS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "experience.js"


def _frontend_ms(name: str) -> int:
    match = re.search(rf"^const {name} = (\d+);$", _EXPERIENCE_JS.read_text(), re.MULTILINE)
    assert match, f"{name} not found in {_EXPERIENCE_JS}"
    return int(match.group(1))


# Wait budgets derive from the frontend's own physics timers.
SETTLE_MS = _frontend_ms("SETTLE_MS")
DECAY_MS = _frontend_ms("DECAY_MS")
# Slack for timer dispatch, worker shutdown and the waiter's polling.
TIMER_SLACK_MS = 2_500
# Boot, the full settle, then one decay: a snapshot that changes topology
# just after settle ends re-heats the graph before it can rest.
STATIC_WAIT = BOOT_TIMEOUT + SETTLE_MS + DECAY_MS
DECAY_WAIT = DECAY_MS + TIMER_SLACK_MS

POSITIONS_JS = """
() => {
  const graph = window.__wikigraph.graph;
  return graph.nodes().map((node) => {
    const { x, y } = graph.getNodeAttributes(node);
    return `${node}:${x.toFixed(9)},${y.toFixed(9)}`;
  }).sort();
}
"""

NODE_POS_JS = """
(node) => {
  const experience = window.__wikigraph;
  const attrs = experience.graph.getNodeAttributes(node);
  const point = experience.sigma.graphToViewport({ x: attrs.x, y: attrs.y });
  const rect = document.getElementById("graph").getBoundingClientRect();
  return { x: rect.left + point.x, y: rect.top + point.y };
}
"""

def populate(stub: FakeMediaWiki) -> None:
    stub.add_page(
        "Ana",
        [(0, "Biología"), (0, "Química"), (0, "Astronomía"), (0, "Historia")],
    )
    stub.add_page(
        "Biología",
        [(0, "Química"), (0, "Astronomía"), (0, "Ana"), (0, "Selva")],
    )
    stub.add_page("Química", [(0, "Biología")])
    stub.add_page("Astronomía", [(0, "Física")])
    stub.add_page("Historia")
    stub.add_page("Selva")
    stub.add_page("Física")

def community_names(graph: dict[str, Any]) -> dict[int, str]:
    """Each community's name: its member with the most links in the graph,
    ties to the lower level, then the earlier title."""
    degree: dict[str, int] = {}
    for edge in graph["edges"]:
        for end in (edge["source"], edge["target"]):
            degree[end] = degree.get(end, 0) + 1
    names: dict[int, str] = {}
    for node in sorted(graph["nodes"], key=lambda n: (-degree.get(n["title"], 0), n["level"], n["title"])):
        names.setdefault(node["communityId"], node["title"])
    return names


async def wait_static(page: Any, condition: str = "true") -> None:
    """The physics contract at rest, optionally with an extra page condition."""
    await page.wait_for_function(
        f"() => window.__wikigraph?.getState() === 'static' && ({condition})",
        timeout=STATIC_WAIT,
    )

async def page_decay(page: Any) -> None:
    await page.wait_for_function(
        "() => window.__wikigraph.getState() === 'static'", timeout=DECAY_WAIT
    )
