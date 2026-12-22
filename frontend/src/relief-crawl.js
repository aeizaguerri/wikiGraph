// Breadth-first crawl of the captured link graph with a live force layout.
//
// Node = { id, parent, level, born, x, y, vx, vy, d, read }
// Edge = { a, b, tree, born }
// Phases: grow -> hold -> leave -> grow on the next seed.
const PLAN_MAX = 46;

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

const awayFrom = (origin, point) => Math.atan2(point.y - origin.y, point.x - origin.x);

export function createCrawl(graph, { random = Math.random } = {}) {
  const { titles, links: out, seeds } = graph;
  const neighbours = titles.map(() => new Set());
  out.forEach((targets, i) => {
    for (const target of targets) {
      neighbours[i].add(target);
      neighbours[target].add(i);
    }
  });

  let nodes = [];
  let byId = new Map();
  let edges = [];
  let plan = [];
  let clock = 0;
  let phase = "grow";
  let seed = null;
  let next = null;
  let leave = 0;
  let t0 = 0;
  let moved = false;
  let room = { rx: 120, ry: 120 };
  let cap = PLAN_MAX;
  const visited = new Set();

  const pick = (list) => list[Math.floor(random() * list.length)];

  function begin(id, from) {
    seed = id;
    visited.add(id);
    nodes = [];
    byId = new Map();
    edges = [];
    plan = [];
    clock = 0;
    phase = "grow";
    next = null;
    leave = 0;
    moved = false;
    add(id, null, 0, from);

    const seen = new Set([id]);
    const ring = [];
    let t = from ? 0.9 : 0.5;
    const read = (parent, level, limit, gap) => {
      const fresh = out[parent].filter((id) => !seen.has(id)).slice(0, limit);
      if (!fresh.length || seen.size >= PLAN_MAX) return;
      plan.push({ t, read: parent });
      t += 0.25;
      for (const id of fresh) {
        if (seen.size >= PLAN_MAX) break;
        seen.add(id);
        plan.push({ t, node: id, parent, level });
        t += gap;
        if (level === 1) ring.push(id);
      }
      t += level === 1 ? 0.6 : 0.22;
    };
    read(id, 1, 12, 0.15);
    for (const id of ring) read(id, 2, 5, 0.09);
  }

  function add(id, parent, level, from) {
    const p = parent === null ? null : byId.get(parent);
    const angle = random() * 7;
    const n = {
      id,
      parent,
      level,
      born: clock,
      x: clamp(p ? p.x + Math.cos(angle) * 4 : (from?.x ?? 0), -room.rx, room.rx),
      y: clamp(p ? p.y + Math.sin(angle) * 4 : (from?.y ?? 0), -room.ry, room.ry),
      vx: 0,
      vy: 0,
      d: 0,
      read: -9,
    };
    if (p) {
      const speed = level === 1 ? 260 : 170;
      const heading = level === 1 ? angle : awayFrom(byId.get(seed), p) + (random() - 0.5) * 2;
      n.vx = Math.cos(heading) * speed;
      n.vy = Math.sin(heading) * speed;
    }
    for (const other of nodes) {
      if (neighbours[id].has(other.id)) {
        edges.push({ a: other, b: n, tree: other.id === parent, born: clock });
        other.d++;
        n.d++;
      }
    }
    nodes.push(n);
    byId.set(id, n);
  }

  function force(dt) {
    const { rx, ry } = room;
    const k = Math.sqrt((rx * ry * 2.1) / Math.max(18, nodes.length));
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i];
        const b = nodes[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        const q = dx * dx + dy * dy + 60;
        if (q > k * k * 14) continue;
        const f = (k * k * 26) / q;
        dx *= f * dt;
        dy *= f * dt;
        a.vx += dx;
        a.vy += dy;
        b.vx -= dx;
        b.vy -= dy;
      }
    }
    for (const e of edges) {
      const dx = e.b.x - e.a.x;
      const dy = e.b.y - e.a.y;
      const l = Math.hypot(dx, dy) || 1;
      const want = k * (e.tree ? (e.b.level === 1 ? 1.7 : 0.85) : 1.6);
      const f = ((l - want) / l) * (e.tree ? 16 : 1.6) * dt;
      e.a.vx += dx * f;
      e.a.vy += dy * f;
      e.b.vx -= dx * f;
      e.b.vy -= dy * f;
    }
    const drag = Math.exp(-5 * dt);
    for (const n of nodes) {
      const home = n.level === 0 ? 14 : 0.5;
      n.vx -= n.x * home * dt;
      n.vy -= n.y * home * dt;
      const o = Math.hypot(n.x / rx, n.y / ry);
      if (o > 0.92) {
        n.vx -= n.x * (o - 0.92) * 420 * dt;
        n.vy -= n.y * (o - 0.92) * 420 * dt;
      }
      n.vx *= drag;
      n.vy *= drag;
      const speed = Math.hypot(n.vx, n.vy);
      const s = speed > 700 ? 700 / speed : speed < 1.2 && phase !== "grow" ? 0 : 1;
      const nx = clamp(n.x + n.vx * s * dt, -rx, rx);
      const ny = clamp(n.y + n.vy * s * dt, -ry, ry);
      if (nx !== n.x || ny !== n.y) moved = true;
      n.x = nx;
      n.y = ny;
    }
  }

  function tick(dt, options = {}) {
    const { room: nextRoom = room, cap: nextCap = cap, hold = false, stay = false } = options;
    room = nextRoom;
    cap = nextCap;
    clock += dt;
    moved = false;
    force(dt);

    if (phase === "grow") {
      while (plan.length && plan[0].t <= clock) {
        const step = plan.shift();
        if (step.node !== undefined) {
          if (nodes.length < cap && !byId.has(step.node)) add(step.node, step.parent, step.level);
          if (nodes.length >= cap) {
            plan = [];
            break;
          }
        } else {
          const n = byId.get(step.read);
          if (n) n.read = clock;
        }
      }
      if (!plan.length) {
        phase = "hold";
        t0 = clock;
      }
    } else if (phase === "hold") {
      if (hold) t0 = Math.max(t0, clock - 4);
      if (!stay && clock - t0 > 6.5) {
        const linksOf = (n) => out[n.id].length;
        const candidates = nodes
          .filter((n) => n.level && !visited.has(n.id) && linksOf(n) >= 7)
          .sort((a, b) => linksOf(b) - linksOf(a))
          .slice(0, 6);
        next = candidates.length ? pick(candidates) : null;
        phase = "leave";
        t0 = clock;
      }
    } else if (phase === "leave") {
      leave = clamp((clock - t0) / 0.8, 0, 1);
      if (leave === 1) {
        leave = 0;
        if (!next) visited.clear();
        begin(next?.id ?? pick(seeds), next);
      }
    }
  }

  begin(pick(seeds));

  return {
    neighbours,
    get nodes() { return nodes; },
    get edges() { return edges; },
    get seed() { return seed; },
    get next() { return next; },
    get phase() { return phase; },
    get clock() { return clock; },
    get leave() { return leave; },
    get settled() { return phase === "hold" && !moved; },
    tick,
  };
}
