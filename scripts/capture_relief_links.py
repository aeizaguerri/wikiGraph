"""Capture the Wikipedia links that the landing's relief animation draws.

Writes frontend/src/relief-links/{es,en}.json. Rerun it to refresh the articles:

	uv run python scripts/capture_relief_links.py

Each file is { "titles": [str], "links": [[index]], "seeds": [index] }: the links
of each article's lead section, in reading order, between captured articles.
Without WIKIGRAPH_USER_AGENT, Wikimedia allows 10 requests per minute, so the
script leaves 6.5 seconds between requests and takes about three minutes.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx
import networkx as nx

OUTPUT = Path(__file__).resolve().parents[1] / "frontend/src/relief-links"
SEEDS = {
    "en": ["Coffee", "Moon", "Jazz", "Chess", "Octopus", "Volcano", "Silk Road", "Ada Lovelace", "Honey bee", "Lighthouse"],
    "es": ["Café", "Luna", "Jazz", "Ajedrez", "Octopoda", "Volcán", "Ruta de la Seda", "Ada Lovelace", "Apis mellifera", "Faro"],
}
LINKS_PER_SEED = 13
LINKS_PER_ARTICLE = 6
TITLES_PER_REQUEST = 50
SECONDS_BETWEEN_REQUESTS = 6.5


def lead_links(wikitext: str) -> list[str]:
    """Article links in the lead's prose, without templates, tables, notes or images."""
    text = re.sub(r"<!--.*?-->|<ref[^>/]*/>|<ref.*?</ref>", "", wikitext, flags=re.S)
    previous = None
    while text != previous:
        previous, text = text, re.sub(r"\{\{[^{}]*\}\}|\{\|[^{}]*\|\}", "", text)
    text = re.sub(r"\[\[(?:File|Image|Archivo|Imagen):(?:[^\[\]]|\[\[[^\]]*\]\])*\]\]", "", text)
    targets = (target.strip().replace("_", " ") for target in re.findall(r"\[\[([^\]|#]+)[^\]]*\]\]", text))
    return list(dict.fromkeys(target[0].upper() + target[1:] for target in targets if target and ":" not in target))


class Edition:
    def __init__(self, client: httpx.Client, language: str) -> None:
        self.client = client
        self.url = f"https://{language}.wikipedia.org/w/api.php"
        self.canonical: dict[str, str] = {}
        self.links: dict[str, list[str]] = {}

    def read(self, titles: list[str]) -> None:
        missing = [title for title in dict.fromkeys(titles) if title not in self.canonical]
        for start in range(0, len(missing), TITLES_PER_REQUEST):
            batch = missing[start : start + TITLES_PER_REQUEST]
            query = self.query(batch)
            renamed = {
                entry["from"]: entry["to"]
                for kind in ("normalized", "redirects")
                for entry in query.get(kind, [])
            }
            for title in batch:
                target = title
                for _ in range(3):
                    target = renamed.get(target, target)
                self.canonical[title] = target
            for page in query["pages"]:
                if "revisions" in page:
                    self.canonical[page["title"]] = page["title"]
                    self.links[page["title"]] = lead_links(page["revisions"][0]["slots"]["main"]["content"])

    def query(self, titles: list[str]) -> dict:
        while True:
            response = self.client.post(self.url, data={
                "action": "query", "format": "json", "formatversion": "2", "redirects": "1",
                "prop": "revisions", "rvprop": "content", "rvslots": "main", "rvsection": "0",
                "titles": "|".join(titles),
            })
            time.sleep(SECONDS_BETWEEN_REQUESTS)
            if response.status_code != 429:
                return response.raise_for_status().json()["query"]
            time.sleep(int(response.headers.get("retry-after", 30)))


def without_dead_ends(graph: nx.Graph) -> nx.Graph:
    return nx.k_core(graph, 2)


def capture(client: httpx.Client, language: str) -> dict:
    edition = Edition(client, language)
    edition.read(SEEDS[language])
    seeds = [edition.canonical[seed] for seed in SEEDS[language]]
    first = [link for seed in seeds for link in edition.links[seed][:LINKS_PER_SEED]]
    edition.read(first)
    second = [link for title in first for link in edition.links.get(edition.canonical[title], [])[:LINKS_PER_ARTICLE]]
    edition.read(second)

    captured = {edition.canonical[title] for title in seeds + first + second} & edition.links.keys()
    graph = nx.Graph()
    links = {
        title: list(dict.fromkeys(
            target for link in edition.links[title]
            if (target := edition.canonical.get(link)) in captured and target != title
        ))
        for title in captured
    }
    graph.add_edges_from((source, target) for source, targets in links.items() for target in targets)
    titles = sorted(without_dead_ends(graph))
    index = {title: i for i, title in enumerate(titles)}
    return {
        "titles": titles,
        "links": [[index[target] for target in links[title] if target in index] for title in titles],
        "seeds": [index[seed] for seed in seeds if seed in index],
    }


def main() -> None:
    agent = os.environ.get("WIKIGRAPH_USER_AGENT", "wikiGraph-capture/0.1")
    with httpx.Client(headers={"User-Agent": agent}, timeout=30) as client:
        for language in SEEDS:
            data = capture(client, language)
            path = OUTPUT / f"{language}.json"
            path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
            print(f"{path.name}: {len(data['titles'])} articles, {sum(map(len, data['links']))} links, {len(data['seeds'])} seeds", flush=True)


if __name__ == "__main__":
    main()
