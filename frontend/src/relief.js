// Ambient landing canvas: a real link graph grows and settles, with contour
// lines where links cluster. Colors come from the CSS tokens on :root.
import { contourLines } from "./contours.js";
import { createLabels } from "./map-labels.js";
import { createCrawl } from "./relief-crawl.js";

const clamp = (value, min = 0, max = 1) => Math.min(max, Math.max(min, value));
const ease = (t) => (t >= 1 ? 1 : 1 - 2 ** (-10 * clamp(t)));
const smooth = (t) => {
  t = clamp(t);
  return t * t * (3 - 2 * t);
};

function nearest(nodes, point, radius = 20) {
  if (!point) return null;
  let best = null;
  let best2 = radius * radius;
  for (const node of nodes) {
    const d = (node.x - point.x) ** 2 + (node.y - point.y) ** 2;
    if (d < best2) {
      best2 = d;
      best = node;
    }
  }
  return best;
}

function dot(c, x, y, r, fill, stroke, width = 1.5) {
  c.beginPath();
  c.arc(x, y, Math.max(0, r), 0, 7);
  if (fill) {
    c.fillStyle = fill;
    c.fill();
  }
  if (stroke) {
    c.strokeStyle = stroke;
    c.lineWidth = width;
    c.stroke();
  }
}

function seedDot(c, x, y, k, palette) {
  dot(c, x, y, 13 * k, palette.ring);
  dot(c, x, y, 8.5 * k, palette.accent);
}

function strokeSegments(c, segments) {
  c.beginPath();
  for (let i = 0; i < segments.length; i += 4) {
    c.moveTo(segments[i], segments[i + 1]);
    c.lineTo(segments[i + 2], segments[i + 3]);
  }
  c.stroke();
}

function readPalette() {
  const style = getComputedStyle(document.documentElement);
  const token = (name) => style.getPropertyValue(name).trim();
  return {
    ink: token("--ink"),
    ink2: token("--ink-2"),
    hydro: token("--hydro"),
    paper: token("--paper"),
    accent: token("--accent"),
    ring: token("--accent-ring"),
  };
}

const LINKS = {
  es: () => import("./relief-links/es.json"),
  en: () => import("./relief-links/en.json"),
};

// createRelief(container, { lang, onPick, onSeed }) -> { show(mode), setPaused(paused) }
//   mode    full | quiet (behind a search, ignores the pointer) | off
//   onSeed  called with the title of each article a graph grows from
//   onPick  called with the title the reader clicks
export function createRelief(container, { lang, onPick, onSeed }) {
  const wrapper = document.createElement("div");
  wrapper.className = "relief";
  wrapper.dataset.mode = "off";
  wrapper.setAttribute("aria-hidden", "true");
  const canvas = document.createElement("canvas");
  wrapper.append(canvas);
  container.append(wrapper);

  const ctx = canvas.getContext("2d");
  const labels = createLabels();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

  let mode = "off";
  let paused = false;
  let loaded = false;
  let titles = [];
  let crawl = null;
  let palette = null;
  let size = { w: 0, h: 0, dpr: 1 };
  let raf = 0;
  let last = 0;
  let time = 0;
  let pointer = null;
  let hover = null;
  let drawnHover = null;
  let dirty = true;
  let currentSeed = null;
  let cursor = "";

  function room() {
    const { w, h } = size;
    return {
      rx: Math.max(120, w / 2 - (w < 600 ? 60 : 130)),
      ry: Math.max(120, h / 2 - 56),
    };
  }

  function cap() {
    return size.w < 600 ? 22 : 46;
  }

  function fit() {
    const rect = wrapper.getBoundingClientRect();
    const w = rect.width;
    const h = rect.height;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (w === size.w && h === size.h && dpr === size.dpr) return false;
    size = { w, h, dpr };
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    dirty = true;
    return true;
  }

  async function load() {
    const fontsToMeasureLabels = document.fonts.ready;
    const [{ default: graph }] = await Promise.all([LINKS[lang](), fontsToMeasureLabels]);
    titles = graph.titles;
    palette = readPalette();
    crawl = createCrawl(graph);
    notifySeed();
    resume();
  }

  function resume() {
    if (reduced) drawReducedMotion();
    else start();
  }

  function notifySeed() {
    if (crawl.seed === currentSeed) return;
    currentSeed = crawl.seed;
    onSeed(titles[currentSeed]);
  }

  function drawReducedMotion() {
    if (!crawl || mode === "off") return;
    if (fit()) {
      let elapsed = 0;
      do {
        crawl.tick(1 / 60, { room: room(), cap: cap(), stay: true });
        elapsed += 1 / 60;
      } while (!crawl.settled && elapsed < 30);
    }
    time += 1;
    draw(1);
  }

  function draw(dt) {
    const { w, h } = size;
    const X = w / 2;
    const Y = h / 2;
    ctx.clearRect(0, 0, w, h);
    const { nodes, edges, clock, leave } = crawl;
    const born = (node) => ease((clock - node.born) / 0.7);
    const gone = (node) => (node === crawl.next && crawl.phase === "leave" ? 1 : 1 - smooth(leave));

    const points = nodes.map((node) => ({
      x: node.x + X,
      y: node.y + Y,
      weight: born(node) * gone(node) * (node.level ? 0.4 + 0.24 * Math.min(node.d, 8) : 2.4),
      spread: (w < 600 ? 0.55 : 1) * (26 + 4.2 * Math.min(node.d, 8) + (node.level ? 0 : 16)),
    }));
    const lines = contourLines(points, { width: w, height: h });
    ctx.strokeStyle = palette.hydro;
    ctx.lineWidth = 0.8;
    ctx.globalAlpha = 0.75;
    strokeSegments(ctx, lines.thin);
    ctx.lineWidth = 1.3;
    ctx.globalAlpha = 1;
    strokeSegments(ctx, lines.thick);

    const lit = (edge) => Boolean(hover && (edge.a === hover || edge.b === hover));
    for (const edge of edges) {
      const alpha = Math.min(gone(edge.a), gone(edge.b)) * smooth((clock - edge.born) / 0.5);
      ctx.globalAlpha = alpha * (lit(edge) ? 1 : hover ? 0.25 : edge.tree ? 0.6 : 0.1);
      ctx.strokeStyle = lit(edge) ? palette.ink : palette.ink2;
      ctx.lineWidth = lit(edge) ? 1.4 : 1;
      ctx.beginPath();
      ctx.moveTo(edge.a.x + X, edge.a.y + Y);
      ctx.lineTo(edge.b.x + X, edge.b.y + Y);
      ctx.stroke();
    }

    const items = [];
    for (const node of nodes) {
      const on = !hover || node === hover || crawl.neighbours[node.id].has(hover.id);
      const x = node.x + X;
      const y = node.y + Y;
      const r = node.level === 1 ? 4.6 : 3.2;
      ctx.globalAlpha = gone(node) * (on ? 1 : 0.3);
      const q = (clock - node.read) / 0.9;
      if (q < 1) {
        ctx.globalAlpha *= 1 - q;
        dot(ctx, x, y, 6 + 20 * ease(q), null, palette.ink, 1.2);
        ctx.globalAlpha = gone(node) * (on ? 1 : 0.3);
      }
      if (!node.level) seedDot(ctx, x, y, born(node), palette);
      else dot(ctx, x, y, (node.d > 4 ? 4 : 2.6) * born(node), palette.ink, palette.paper, 2);
      if (crawl.phase === "leave" && node === crawl.next) {
        ctx.globalAlpha = leave;
        seedDot(ctx, x, y, leave, palette);
      }
      ctx.globalAlpha = 1;
      items.push({
        key: node.id,
        text: titles[node.id],
        x,
        y,
        r: node.level ? r : 13,
        top: !node.level,
        force: !node.level || node === hover,
        size: node.level === 0 ? 17 : node.level === 1 ? 13.5 : 12,
        weight: node.level === 0 ? 500 : 400,
        color: node.level < 2 || node === hover ? palette.ink : palette.ink2,
        alpha: gone(node) * (on ? 1 : 0.15),
        rank: node === hover ? -2 : node.level === 0 ? -1 : node.level * 20 - node.d,
      });
    }
    items.sort((a, b) => a.rank - b.rank);
    labels.draw(ctx, items, {
      w,
      h,
      t: time,
      dt,
      max: w < 600 ? 9 : 22,
      paper: palette.paper,
      ink: palette.ink,
    });
    drawnHover = hover;
    dirty = false;
  }

  function updateCursor() {
    const nextCursor = mode === "full" && hover ? "pointer" : "";
    if (nextCursor !== cursor) {
      cursor = nextCursor;
      canvas.style.cursor = cursor;
    }
  }

  function pointerPoint(event) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: event.clientX - rect.left - size.w / 2,
      y: event.clientY - rect.top - size.h / 2,
    };
  }

  function step(dt) {
    const p = mode === "full" ? pointer : null;
    hover = crawl.phase === "leave" ? null : nearest(crawl.nodes, p);
    const hoverChanged = hover !== drawnHover;
    crawl.tick(dt, { room: room(), cap: cap(), hold: Boolean(hover) });
    notifySeed();
    time += dt;
    updateCursor();
    if (crawl.settled && !labels.animating && !hoverChanged && !dirty) return;
    draw(dt);
  }

  function frame(now) {
    raf = 0;
    const dt = Math.min(0.033, Math.max(0, (now - last) / 1000));
    last = now;
    step(dt);
    raf = requestAnimationFrame(frame);
  }

  function start() {
    if (raf || mode === "off" || paused || !crawl) return;
    fit();
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }

  function stop() {
    cancelAnimationFrame(raf);
    raf = 0;
  }

  canvas.addEventListener("pointermove", (event) => {
    if (mode !== "full" || !crawl) return;
    pointer = pointerPoint(event);
    if (reduced) {
      hover = nearest(crawl.nodes, pointer);
      updateCursor();
      drawReducedMotion();
    }
  });

  canvas.addEventListener("pointerleave", () => {
    pointer = null;
    if (reduced) {
      hover = null;
      drawReducedMotion();
    }
  });

  canvas.addEventListener("click", (event) => {
    if (mode !== "full" || !crawl || crawl.phase === "leave") return;
    // From the click itself: a tap has no hover before it.
    const node = nearest(crawl.nodes, pointerPoint(event));
    if (node) onPick(titles[node.id]);
  });

  new ResizeObserver(() => {
    if (!crawl || mode === "off") return;
    if (reduced) drawReducedMotion();
    else if (fit() && paused) draw(0);
  }).observe(wrapper);

  return {
    show(nextMode) {
      if (nextMode === mode) return;
      mode = nextMode;
      wrapper.dataset.mode = mode;
      if (mode !== "full") {
        hover = null;
        updateCursor();
      }
      if (mode === "off") {
        stop();
        pointer = null;
        return;
      }
      if (loaded) resume();
      else {
        loaded = true;
        load();
      }
    },
    setPaused(next) {
      paused = next;
      if (paused) stop();
      else start();
    },
  };
}
