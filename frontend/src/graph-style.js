// Encodings (ticket 07): size = degree, color = communityId.
// The graph sits on map paper: 12 fixed community hues for ids 0-11, each
// legible on paper, and one neutral for larger ids. Hex only: sigma's WebGL
// color parser has no hsl() support.
export const COMMUNITY_PALETTE = [
  "#1F6FB2",
  "#B4530F",
  "#0F7B6C",
  "#6B4FB8",
  "#8A6A00",
  "#00728F",
  "#B33A3A",
  "#3D7A1F",
  "#2F4FA0",
  "#A0632B",
  "#2E9A6E",
  "#8F6E4A",
];
export const NEUTRAL_COLOR = "#8C99A5";
// The accent marks the seed article and nothing else on the canvas.
export const SEED_COLOR = "#C0267E";
// Level lens (ticket 10): ink fading toward paper as levels move away from
// the seed; levels beyond 3, which depth > 3 cannot produce, fall back to
// the neutral.
const LEVEL_LADDER = [SEED_COLOR, "#17324D", "#5E7183", "#9FB3C2"];
// Opaque on purpose: translucent WebGL edges render brighter than the paper.
export const EDGE_COLOR = "#D7DDDE";
export const SPOT_EDGE_COLOR = "#6E808F";
export const DIM_EDGE_COLOR = "#E8ECEB";
export const LABEL_COLOR = "#17324D";
export const PAPER_COLOR = "#F1F4F2";
const DIM_NODE_COLOR = "#D9E0E3";
const MIN_NODE_SIZE = 2.5;
const SIZE_GROWTH = 1.1;
// Hubs with a thousand links would otherwise cover their own leaves.
const MAX_NODE_SIZE = 12;

export function communityColor(communityId) {
  return COMMUNITY_PALETTE[communityId] ?? NEUTRAL_COLOR;
}

export function levelColor(level) {
  return LEVEL_LADDER[level] ?? NEUTRAL_COLOR;
}

// Color lens (ticket 10): community (primary) ⇄ level (secondary). The lens
// only re-colors nodes through the reducer — it never touches positions, so
// the settled layout survives the switch. `getLens`/`setLens` are the seam
// the URL sync and the legend read and drive.
export const COLOR_LENS_VALUES = ["community", "level"];

export function parseLens(value) {
  return COLOR_LENS_VALUES.includes(value) ? value : "community";
}

export function nodeSize(degree) {
  return Math.min(MIN_NODE_SIZE + SIZE_GROWTH * Math.sqrt(degree), MAX_NODE_SIZE);
}

export function wikipediaUrl(language, title) {
  return `https://${language}.wikipedia.org/wiki/${encodeURIComponent(
    title.replaceAll(" ", "_"),
  )}`;
}

// Node reducer recipe. `focus` is null without a spotlight, else "focus",
// "neighbor" or "dimmed". The Seed page keeps the accent under every lens and
// stays highlighted unless the spotlight owns the canvas.
export function nodeAppearance(data, lens, focus) {
  const res = { ...data, color: lens === "level" ? data.levelColor : data.communityColor };
  if (data.isSeed) res.color = SEED_COLOR;
  if (focus === "dimmed") {
    if (!data.isSeed) res.color = DIM_NODE_COLOR;
    res.highlighted = false;
    res.label = null;
  } else if (focus === "focus" || (focus === null && data.isSeed)) {
    res.highlighted = true;
  }
  return res;
}

// A community is named after its central article: the member with the most
// links inside the graph. Ties go to the lower level, then the earlier title.
// nodes: [{ title, level, communityId }], edges: [{ source, target }]
// → Map<communityId, title>
export function communityNames(nodes, edges) {
  const degree = new Map();
  for (const { source, target } of edges) {
    degree.set(source, (degree.get(source) ?? 0) + 1);
    degree.set(target, (degree.get(target) ?? 0) + 1);
  }
  const central = new Map();
  for (const node of nodes) {
    const best = central.get(node.communityId);
    if (!best || outranks(node, best, degree)) central.set(node.communityId, node);
  }
  return new Map([...central].map(([id, node]) => [id, node.title]));
}

function outranks(a, b, degree) {
  const byDegree = (degree.get(a.title) ?? 0) - (degree.get(b.title) ?? 0);
  if (byDegree) return byDegree > 0;
  if (a.level !== b.level) return a.level < b.level;
  return a.title < b.title;
}

// One entry per distinct encoded value, sorted ascending, with how many
// nodes carry it. Community ids past the 12-hue palette fold into one gray
// entry: a swatch per gray id would map one color to many meanings.
export function legendData(lens, nodes, names = new Map()) {
  const counts = (attr) => {
    const tally = new Map();
    for (const node of nodes) tally.set(node[attr], (tally.get(node[attr]) ?? 0) + 1);
    return [...tally].sort(([a], [b]) => a - b);
  };
  if (lens === "level") {
    return {
      encoding: "level",
      title: "Color = level",
      entries: counts("level").map(([level, count]) => ({ label: `Level ${level}`, color: levelColor(level), count })),
    };
  }
  const all = counts("communityId");
  const shown = all
    .filter(([id]) => id < COMMUNITY_PALETTE.length)
    .map(([id, count]) => ({ label: names.get(id) ?? `Community ${id}`, color: communityColor(id), count }));
  const rest = all.filter(([id]) => id >= COMMUNITY_PALETTE.length);
  if (rest.length) {
    shown.push({
      label: "Other communities",
      color: NEUTRAL_COLOR,
      count: rest.reduce((sum, [, count]) => sum + count, 0),
    });
  }
  return { encoding: "community", title: "Color = community", entries: shown };
}
