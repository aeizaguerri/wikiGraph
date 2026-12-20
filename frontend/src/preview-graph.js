// Radial SVG renderer for the landing preview.
//
// createPreviewGraph(container) -> { setPreview(preview | null), setDepth(1..3), count(depth) }
// Layout is computed from every fetched node, so changing depth never moves a
// node that stays visible. Hidden nodes sit on their parent with opacity 0.
// Motion is CSS transitions on transform, so a new depth change interrupts the
// running one from wherever each node is.
const SVG = "http://www.w3.org/2000/svg";
const RING = [0, 0.4, 0.7, 0.95];
const LABEL_MAX = 24;

export function createPreviewGraph(container) {
  const svg = document.createElementNS(SVG, "svg");
  svg.classList.add("wg-graph");
  svg.setAttribute("role", "img");
  const edgeLayer = document.createElementNS(SVG, "g");
  const nodeLayer = document.createElementNS(SVG, "g");
  svg.append(edgeLayer, nodeLayer);
  container.append(svg);

  let preview = null;
  let depth = 3;
  let size = { w: 0, h: 0 };
  const els = new Map(); // id -> { node, edge }

  new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect;
    size = { w: width, h: height };
    svg.setAttribute("viewBox", `${-width / 2} ${-height / 2} ${width} ${height}`);
    draw();
  }).observe(container);

  function layout() {
    const byParent = new Map();
    for (const n of preview.nodes) {
      if (n.parent === null) continue;
      if (!byParent.has(n.parent)) byParent.set(n.parent, []);
      byParent.get(n.parent).push(n);
    }
    const weight = new Map();
    const w = (id) => {
      if (weight.has(id)) return weight.get(id);
      const kids = byParent.get(id) ?? [];
      const value = kids.length ? Math.max(2, kids.reduce((s, k) => s + w(k.id), 0)) : 1.5;
      weight.set(id, value);
      return value;
    };
    // Labels need horizontal room, so the radius follows the shorter side
    // after reserving space for them.
    const labelRoom = Math.min(110, Math.max(28, size.w * 0.1));
    // Rings may stretch into a mild ellipse so a tall phone screen uses its height.
    let rx = Math.max(60, size.w / 2 - labelRoom);
    let ry = Math.max(60, size.h / 2 - 28);
    rx = Math.min(rx, ry * 1.3);
    ry = Math.min(ry, rx * 1.3);
    const pos = new Map();
    const place = (id, a0, a1, d) => {
      const angle = (a0 + a1) / 2;
      pos.set(id, { x: Math.cos(angle) * RING[d] * rx, y: Math.sin(angle) * RING[d] * ry, angle });
      // Alternate branches and leaves so leaves don't pile into one sector.
      const all = byParent.get(id) ?? [];
      const branch = (k) => byParent.has(k.id);
      const heavy = all.filter(branch);
      const light = all.filter((k) => !branch(k));
      const kids = [];
      while (heavy.length || light.length) {
        if (heavy.length) kids.push(heavy.shift());
        if (light.length) kids.push(light.shift());
      }
      const total = kids.reduce((s, k) => s + w(k.id), 0);
      let start = a0;
      for (const kid of kids) {
        const span = ((a1 - a0) * w(kid.id)) / total;
        place(kid.id, start, start + span, d + 1);
        start += span;
      }
    };
    place(preview.title, -Math.PI / 2 - Math.PI, Math.PI / 2, 0);
    return pos;
  }

  function create(n) {
    const node = document.createElementNS(SVG, "g");
    node.classList.add("wg-node", `wg-d${n.depth}`);
    if (n.depth === 0) node.classList.add("wg-root");
    const dot = document.createElementNS(SVG, "circle");
    dot.setAttribute("r", n.depth === 0 ? 9 : n.depth === 1 ? 5 : 3.5);
    const label = document.createElementNS(SVG, "text");
    label.textContent = n.id.length > LABEL_MAX ? `${n.id.slice(0, LABEL_MAX - 1)}…` : n.id;
    const tip = document.createElementNS(SVG, "title");
    tip.textContent = n.id;
    node.append(tip, dot, label);
    nodeLayer.append(node);
    let edge = null;
    if (n.parent !== null) {
      edge = document.createElementNS(SVG, "line");
      edge.classList.add("wg-edge", `wg-d${n.depth}`);
      edge.setAttribute("x1", 0);
      edge.setAttribute("y1", 0);
      edge.setAttribute("x2", 1);
      edge.setAttribute("y2", 0);
      edge.setAttribute("vector-effect", "non-scaling-stroke");
      edgeLayer.append(edge);
    }
    return { node, edge, label, fresh: true };
  }

  function draw() {
    if (!preview || !size.w) return;
    const pos = layout();
    const visible = (n) => n.depth <= depth;
    for (const n of preview.nodes) {
      if (!els.has(n.id)) els.set(n.id, create(n));
    }
    const enter = [];
    for (const n of preview.nodes) {
      const el = els.get(n.id);
      const p = pos.get(n.id);
      const from = n.parent === null ? p : pos.get(n.parent);
      const shown = visible(n);
      const at = shown ? p : from;
      if (el.fresh) {
        // Start on the parent, invisible, then move out on the next frame.
        el.node.style.transform = `translate(${from.x}px, ${from.y}px)`;
        el.node.style.opacity = "0";
        if (el.edge) setEdge(el.edge, from, p, from);
        el.fresh = false;
        if (shown) enter.push([el, n, p, from]);
        else continue;
      } else {
        el.node.style.transform = `translate(${at.x}px, ${at.y}px)`;
        el.node.style.opacity = shown ? "1" : "0";
        if (el.edge) setEdge(el.edge, from, p, at);
      }
      const right = Math.cos(p.angle) >= -0.01;
      el.label.setAttribute("text-anchor", n.depth === 0 ? "middle" : right ? "start" : "end");
      el.label.setAttribute("x", n.depth === 0 ? 0 : right ? 9 : -9);
      el.label.setAttribute("y", n.depth === 0 ? -16 : 4);
      el.node.setAttribute("aria-hidden", String(!shown));
    }
    if (enter.length) {
      svg.getBoundingClientRect(); // commit the start positions
      for (const [el, , p, from] of enter) {
        el.node.style.transform = `translate(${p.x}px, ${p.y}px)`;
        el.node.style.opacity = "1";
        if (el.edge) setEdge(el.edge, from, p, p);
      }
    }
    placeLabels(pos);
    const shownCount = preview.nodes.filter(visible).length;
    svg.setAttribute("aria-label", `Preview of ${preview.title}: ${shownCount} articles`);
  }

  // Map-style label placement: walk visible nodes by depth, keep a label only
  // if its box clears every label already kept. Hidden labels show on hover.
  function placeLabels(pos) {
    const pad = 2;
    const ordered = preview.nodes.filter((n) => n.depth <= depth);
    // Dots of the same or a shallower ring are obstacles too. Inner labels win,
    // and their halo keeps them legible over a deeper dot.
    const dots = ordered.map((n) => {
      const p = pos.get(n.id);
      const r = n.depth === 0 ? 12 : 7;
      return { id: n.id, depth: n.depth, l: p.x - r, r: p.x + r, t: p.y - r, b: p.y + r };
    });
    const kept = [];
    const hit = (a, k) => !(a.r < k.l || k.r < a.l || a.b < k.t || k.b < a.t);
    const inside = (a) => a.l >= -size.w / 2 && a.r <= size.w / 2 && a.t >= -size.h / 2 && a.b <= size.h / 2;
    for (const n of ordered) {
      const el = els.get(n.id);
      const p = pos.get(n.id);
      const width = el.label.getComputedTextLength();
      const height = parseFloat(getComputedStyle(el.label).fontSize) * 1.2;
      const x = p.x + Number(el.label.getAttribute("x"));
      const y = p.y + Number(el.label.getAttribute("y"));
      const anchor = el.label.getAttribute("text-anchor");
      const left = anchor === "start" ? x : anchor === "end" ? x - width : x - width / 2;
      const box = { l: left - pad, r: left + width + pad, t: y - height * 0.8, b: y + height * 0.2 };
      const clear = n.depth === 0 || (inside(box)
        && !kept.some((k) => hit(box, k))
        && !dots.some((d) => d.id !== n.id && d.depth <= n.depth && hit(box, d)));
      el.node.classList.toggle("wg-label-hidden", !clear);
      if (clear) kept.push(box);
    }
  }

  // The edge always points from the parent toward the child's place, and its
  // length follows where the child is now, so it grows and shrinks in step.
  function setEdge(edge, from, target, at) {
    const angle = (Math.atan2(target.y - from.y, target.x - from.x) * 180) / Math.PI;
    const len = Math.max(0.001, Math.hypot(at.x - from.x, at.y - from.y));
    edge.style.transform = `translate(${from.x}px, ${from.y}px) rotate(${angle}deg) scaleX(${len})`;
    edge.style.opacity = len < 1 ? "0" : "1";
  }

  return {
    setPreview(next) {
      if (!next || !preview || next.title !== preview.title || next.lang !== preview.lang) {
        for (const { node, edge } of els.values()) {
          node.remove();
          edge?.remove();
        }
        els.clear();
      }
      preview = next;
      draw();
    },
    setDepth(next) {
      depth = next;
      draw();
    },
    count(d = depth) {
      return preview ? preview.nodes.filter((n) => n.depth <= d).length : 0;
    },
  };
}
