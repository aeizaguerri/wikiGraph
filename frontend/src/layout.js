import forceAtlas2 from "graphology-layout-forceatlas2";
import FA2_DEFAULTS from "graphology-layout-forceatlas2/defaults.js";

// One ForceAtlas2 solver for every motion in the graph view: the first
// settle, growth while a crawl runs, a drag and the rest after it. A run
// names which nodes may move; the others stay put but still push and pull,
// so a local run keeps the scale and shape the full settle left behind.
//
// The solver lives in a worker. The page asks for one frame per animation
// frame and writes the moving nodes' positions into the graph.

const PPN = 10; // floats per node in FA2's matrix
const MASS = 6;
const CONVERGENCE = 7;
const SIZE = 8;
const FIXED = 9;
// A local run sees the far graph as a GRID x GRID raster of cells, each one
// standing in for its nodes with their summed mass (the Barnes-Hut idea).
const GRID = 48;
// A run has settled when its free nodes move, on average, less than this
// share of the layout's radius per iteration. After a drag most neighbours
// hardly move, so a local run needs a finer test to let the leaves arrive.
const SETTLED_MOVE = 0.003;
const LOCAL_SETTLED_MOVE = 0.0003;
// Solver iterations per drawn frame. Drawing a big graph whole costs more than
// an iteration, so there each frame carries several.
const PACE = { steps: 3, ms: 4 };
const BIG_GRAPH = 1000;
const BIG_PACE = { steps: 5, ms: Infinity };
// Most a dragged node strengthens its pull on its neighbours (see `pin`).
const MAX_PULL = 2.5;

export function settingsFor(order, solved = order) {
  return {
    ...FA2_DEFAULTS,
    ...forceAtlas2.inferSettings(order),
    // Barnes-Hut keeps a 5,000-node iteration near 20 ms instead of 200.
    barnesHutOptimize: solved > BIG_GRAPH,
    // Twice as fast as the default 0.5, and the settled order is as good.
    barnesHutTheta: 1.2,
  };
}

// Re-run the reducers and reprocess everything at the next frame, without
// the window in which `sigma.scheduleRefresh()` leaves sigma's indices empty.
export function redrawAll(sigma) {
  const graph = sigma.getGraph();
  sigma.refresh({ partialGraph: { nodes: graph.nodes(), edges: graph.edges() }, schedule: true });
}

// `onSettled` runs when nothing moves any more and the solver went to sleep.
export function createLayout(graph, sigma, onSettled) {
  const worker = new Worker(new URL("./layout-worker.js", import.meta.url), { type: "module" });
  let run = 0;
  let running = false;
  let settled = false; // the solver sleeps; a pin wakes it
  let pinned = false; // a pin the last requested frame may not include
  let index = new Map(); // node -> its slot in the solver's matrix
  let moving = new Map(); // node -> slot, for the nodes this run moves
  let frame = 0;
  // A local run repaints only what moves (see `place`): these nodes and
  // their edges.
  let local = false;
  let touchedNodes = new Set();
  let touchedEdges = new Set();
  let heldFrom = 0; // how far from the centre this run's first pin found its node

  worker.onmessage = ({ data }) => {
    if (!running || data.run !== run) return;
    apply(data.xy);
    settled = data.settled && !pinned;
    if (settled) onSettled();
    else frame = requestAnimationFrame(requestFrame);
  };

  function requestFrame() {
    frame = 0;
    pinned = false;
    worker.postMessage({ type: "frame" });
  }

  function apply(xy) {
    if (local) {
      for (const [node, slot] of moving) place(node, xy[2 * slot], xy[2 * slot + 1]);
      repaint();
      return;
    }
    graph.updateEachNodeAttributes(
      (node, attrs) => {
        const slot = moving.get(node);
        if (slot !== undefined) {
          attrs.x = xy[2 * slot];
          attrs.y = xy[2 * slot + 1];
        }
        return attrs;
      },
      { attributes: ["x", "y"] },
    );
  }

  // Sigma answers every position event by reprocessing all 5,000 nodes and
  // 29,000 edges (~15 ms). A local run moves a neighbourhood while the drag
  // holds the view's bounding box, so it writes positions in place and asks
  // sigma to redraw only the touched nodes and edges. `stop` reindexes once.
  // Such a partial redraw needs sigma's edge index, which a full
  // `sigma.refresh()` clears until its render: use `redrawAll` instead.
  function place(node, x, y) {
    const attrs = graph.getNodeAttributes(node);
    attrs.x = x;
    attrs.y = y;
    if (touchedNodes.has(node)) return;
    touchedNodes.add(node);
    graph.forEachEdge(node, (edge) => touchedEdges.add(edge));
  }

  function repaint() {
    sigma.refresh({
      partialGraph: { nodes: [...touchedNodes], edges: [...touchedEdges] },
      skipIndexation: true,
      schedule: true,
    });
  }

  // Start (or restart) a run from the graph's current positions.
  // `canMove(node)` picks the free nodes. With `local`, only the free nodes
  // and their neighbours are solved exactly; the rest of the graph enters
  // as fixed grid cells, so a drag costs a fraction of a full iteration.
  function start(canMove, options = {}) {
    if (local) redrawAll(sigma);
    local = Boolean(options.local);
    touchedNodes = new Set();
    touchedEdges = new Set();
    const exact = [];
    const free = new Set();
    graph.forEachNode((node) => {
      if (canMove(node)) free.add(node);
    });
    if (local) {
      const near = new Set(free);
      for (const node of free) for (const other of graph.neighbors(node)) near.add(other);
      exact.push(...near);
    } else {
      exact.push(...graph.nodes());
    }
    const cells = local ? farCells(new Set(exact)) : [];
    const order = exact.length + cells.length;
    const nodes = new Float32Array(order * PPN);
    index = new Map();
    moving = new Map();
    exact.forEach((node, slot) => {
      const n = slot * PPN;
      const attrs = graph.getNodeAttributes(node);
      index.set(node, slot);
      if (free.has(node)) moving.set(node, slot);
      nodes[n] = attrs.x;
      nodes[n + 1] = attrs.y;
      nodes[n + MASS] = 1 + graph.degree(node);
      nodes[n + SIZE] = attrs.size || 1;
      nodes[n + FIXED] = free.has(node) ? 0 : 1;
      nodes[n + CONVERGENCE] = 1;
    });
    cells.forEach((cell, i) => {
      const n = (exact.length + i) * PPN;
      nodes[n] = cell.x / cell.mass;
      nodes[n + 1] = cell.y / cell.mass;
      nodes[n + MASS] = cell.mass;
      nodes[n + SIZE] = 1;
      nodes[n + FIXED] = 1;
      nodes[n + CONVERGENCE] = 1;
    });
    // Edges between two fixed nodes exert nothing that matters: skip them.
    const links = [];
    graph.forEachEdge((edge, attrs, source, target) => {
      if (!index.has(source) || !index.has(target)) return;
      if (local && !free.has(source) && !free.has(target)) return;
      links.push(index.get(source) * PPN, index.get(target) * PPN, 1);
    });
    const edges = new Float32Array(links);
    heldFrom = 0;
    run++;
    running = true;
    settled = false;
    worker.postMessage(
      // Speed follows the whole graph's order so local and full runs agree.
      {
        type: "start",
        run,
        nodes,
        edges,
        settings: settingsFor(graph.order, order),
        settledMove: local ? LOCAL_SETTLED_MOVE : SETTLED_MOVE,
        pace: !local && graph.order > BIG_GRAPH ? BIG_PACE : PACE,
      },
      [nodes.buffer, edges.buffer],
    );
    if (!frame) frame = requestAnimationFrame(requestFrame);
  }

  // Every node outside `exact`, binned into grid cells by position.
  function farCells(exact) {
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    graph.forEachNode((node, { x, y }) => {
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
      minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    });
    const step = Math.max(maxX - minX, maxY - minY, 1e-9) / GRID;
    const cells = new Map();
    graph.forEachNode((node, { x, y }) => {
      if (exact.has(node)) return;
      const key = Math.floor((x - minX) / step) * (GRID + 1) + Math.floor((y - minY) / step);
      const mass = 1 + graph.degree(node);
      const cell = cells.get(key) ?? { x: 0, y: 0, mass: 0 };
      cell.x += x * mass;
      cell.y += y * mass;
      cell.mass += mass;
      cells.set(key, cell);
    });
    return [...cells.values()];
  }

  // Move a node to (x, y) and hold it there for the rest of the run.
  // The graph pushes everything outwards, about twice as hard at half the
  // distance from its centre. A node dragged inwards pulls its neighbours
  // harder by the same factor, so its neighbourhood keeps its size.
  function pin(node, x, y) {
    const from = graph.getNodeAttributes(node);
    heldFrom ||= Math.hypot(from.x, from.y);
    const pull = local ? Math.min(Math.max(heldFrom / (Math.hypot(x, y) || 1), 1), MAX_PULL) : 1;
    if (local) {
      place(node, x, y);
      repaint();
    } else {
      graph.mergeNodeAttributes(node, { x, y });
    }
    const slot = index.get(node);
    if (!running || slot === undefined) return;
    moving.delete(node);
    worker.postMessage({ type: "pin", index: slot, x, y, pull });
    pinned = true;
    if (!settled) return;
    settled = false;
    frame = requestAnimationFrame(requestFrame);
  }

  function stop() {
    if (local) redrawAll(sigma);
    local = false;
    running = false;
    cancelAnimationFrame(frame);
    frame = 0;
    worker.postMessage({ type: "stop" });
  }

  return {
    start,
    pin,
    stop,
    isSettled: () => settled,
    kill() {
      stop();
      worker.terminate();
    },
  };
}
