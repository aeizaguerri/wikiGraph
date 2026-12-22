// One solver (solver.js) for every motion in the graph view: the first
// settle, growth while a crawl runs, a drag and the rest after it. A run
// names which nodes may move; the others stay put but still push and pull,
// so a local run keeps the scale and shape the full settle left behind.
//
// The solver lives in a worker. The page asks for one frame per animation
// frame and writes the moving nodes' positions into the graph.

// A local run sees the far graph as a GRID x GRID raster of cells, each one
// standing in for its nodes with their summed mass (the Barnes-Hut idea).
const GRID = 24;
// A run has settled when its free nodes move, on average, less than this
// share of the layout's radius per iteration. After a drag most neighbours
// hardly move, so a local run needs a finer test to let the leaves arrive.
const SETTLED_MOVE = 0.005;
const LOCAL_SETTLED_MOVE = 0.0003;
// How many iterations a drawn frame carries (or fewer, when they take over
// `ms`), and how many a run makes before it may settle. A small graph settles
// in no time and should be seen doing so. Drawing a big graph whole costs more
// than an iteration, so there each frame carries several.
const BIG_GRAPH = 1000;
const PACE = { steps: 3, ms: 4, least: 90 };
const BIG_PACE = { steps: 8, ms: Infinity, least: 30 };
// How coarsely the solver groups far nodes. Coarse is twice as fast and a big
// graph settles just as ordered.
const FINE_THETA = 0.5;
const COARSE_THETA = 1.2;
// Most a dragged node strengthens its pull on its neighbours (see `pin`).
const MAX_PULL = 2.5;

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
  let index = new Map(); // node -> its slot in the solver's arrays
  let moving = new Map(); // node -> slot, for the nodes this run moves
  let frame = 0;
  // A local run repaints only what moved since the last paint (see `place`):
  // these nodes and their edges.
  let local = false;
  let touchedNodes = new Set();
  let touchedEdges = new Set();
  let edgesOf = new Map(); // node -> its edges, looked up once per run
  let paintFrame = 0;
  let indexed = true;
  let heldFrom = 0; // how far from the centre this run's first pin found its node

  const onWindowResize = () => { indexed = false; };
  window.addEventListener("resize", onWindowResize);
  sigma.on("afterProcess", () => { indexed = true; });

  worker.onmessage = ({ data }) => {
    if (!running || data.run !== run) return;
    apply(data);
    settled = data.settled && !pinned;
    if (settled) onSettled();
    else frame = requestAnimationFrame(requestFrame);
  };

  function requestFrame() {
    frame = 0;
    pinned = false;
    worker.postMessage({ type: "frame" });
  }

  function apply({ x, y }) {
    if (local) {
      // A tenth of a pixel, in graph units.
      const still = 0.1 / sigma.getGraphToViewportRatio();
      for (const [node, slot] of moving) {
        const at = graph.getNodeAttributes(node);
        if (Math.hypot(at.x - x[slot], at.y - y[slot]) > still) place(node, x[slot], y[slot]);
      }
      repaint();
      return;
    }
    // Written in place: a position event would re-run every node's reducer,
    // while processing alone picks up the new positions.
    for (const [node, slot] of moving) {
      const attrs = graph.getNodeAttributes(node);
      attrs.x = x[slot];
      attrs.y = y[slot];
    }
    sigma.refresh({ partialGraph: {}, schedule: true });
  }

  // Sigma answers every position event by reprocessing all 5,000 nodes and
  // 29,000 edges (~15 ms). A local run moves a neighbourhood while the drag
  // holds the view's bounding box, so it writes positions in place and asks
  // sigma to redraw only the touched nodes and edges. `stop` reindexes once.
  // Such a partial redraw needs sigma's edge index, which a full scheduled
  // refresh clears until its render: use `redrawAll` instead. Sigma itself
  // does it when the window resizes, and `indexed` tells.
  function place(node, x, y) {
    const attrs = graph.getNodeAttributes(node);
    attrs.x = x;
    attrs.y = y;
    touchedNodes.add(node);
    let edges = edgesOf.get(node);
    if (!edges) edgesOf.set(node, (edges = graph.edges(node)));
    for (const edge of edges) touchedEdges.add(edge);
  }

  // Pointer moves and solver frames both end here: draw once per frame.
  function repaint() {
    paintFrame ||= requestAnimationFrame(() => {
      paintFrame = 0;
      sigma.refresh({
        partialGraph: { nodes: [...touchedNodes], edges: [...touchedEdges] },
        skipIndexation: indexed,
      });
      touchedNodes.clear();
      touchedEdges.clear();
    });
  }

  // Start (or restart) a run from the graph's current positions.
  // `canMove(node)` picks the free nodes. With `local`, only the free nodes
  // and their neighbours are solved exactly; the rest of the graph enters
  // as fixed grid cells, so a drag costs a fraction of a full iteration.
  function start(canMove, options = {}) {
    if (running) stop();
    local = Boolean(options.local);
    touchedNodes = new Set();
    touchedEdges = new Set();
    edgesOf = new Map();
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
    const x = new Float64Array(order);
    const y = new Float64Array(order);
    const mass = new Float64Array(order);
    const fixed = new Uint8Array(order).fill(1);
    index = new Map();
    moving = new Map();
    exact.forEach((node, slot) => {
      const attrs = graph.getNodeAttributes(node);
      index.set(node, slot);
      x[slot] = attrs.x;
      y[slot] = attrs.y;
      mass[slot] = 1 + graph.degree(node);
      if (!free.has(node)) return;
      moving.set(node, slot);
      fixed[slot] = 0;
    });
    cells.forEach((cell, i) => {
      const slot = exact.length + i;
      x[slot] = cell.x / cell.mass;
      y[slot] = cell.y / cell.mass;
      mass[slot] = cell.mass;
    });
    // Links between two fixed nodes move nothing: skip them.
    const links = [];
    graph.forEachEdge((edge, attrs, source, target) => {
      if (free.has(source) || free.has(target)) links.push(index.get(source), index.get(target));
    });
    heldFrom = 0;
    run++;
    running = true;
    settled = false;
    worker.postMessage({
      type: "start",
      run,
      problem: {
        x,
        y,
        mass,
        fixed,
        links: Int32Array.from(links),
        theta: order > BIG_GRAPH ? COARSE_THETA : FINE_THETA,
        // Follows the whole graph's order so local and full runs agree.
        slowDown: 1 + Math.log(graph.order),
      },
      settledMove: local ? LOCAL_SETTLED_MOVE : SETTLED_MOVE,
      pace: !local && order > BIG_GRAPH ? BIG_PACE : PACE,
    });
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
    cancelAnimationFrame(paintFrame);
    paintFrame = 0;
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
      window.removeEventListener("resize", onWindowResize);
      worker.terminate();
    },
  };
}
