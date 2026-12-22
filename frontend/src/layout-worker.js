// ForceAtlas2 off the main thread. The page sends a full node/edge matrix
// (graphology-layout-forceatlas2's own layout) and the worker iterates it
// until it settles or is told to stop. Positions go back only when the page asks for a frame,
// and each frame buys at most ITERATIONS_PER_FRAME iterations or FRAME_MS of
// solving (always at least one iteration): a small graph animates into place
// instead of jumping, and a drag never keeps a core busy.
import iterate from "graphology-layout-forceatlas2/iterate.js";

const PPN = 10; // floats per node in the FA2 matrix
const PPE = 3; // floats per edge: source, target, weight
const X = 0;
const Y = 1;
const FIXED = 9;
const ITERATIONS_PER_FRAME = 3;
const FRAME_MS = 4;
// A small graph settles within a few frames: this lets it be seen doing so.
const MIN_RUN_MS = 800;

let nodes = null;
let edges = null;
let settings = null;
let settledMove = 0;
let running = false;
let frameWanted = false;
let scheduled = false;
let sinceFrame = 0; // iterations since the last frame went out
let spent = 0; // milliseconds solved since the last frame went out
let last = null; // the positions the last frame carried
let startedAt = 0;
let run = 0; // tags frames so the page can drop ones from a replaced run

// A MessageChannel yields to the worker's queue without setTimeout clamping.
const tick = new MessageChannel();
tick.port1.onmessage = loop;

function schedule() {
  if (scheduled) return;
  scheduled = true;
  tick.port2.postMessage(0);
}

function loop() {
  scheduled = false;
  if (!running) return;
  if (sinceFrame < ITERATIONS_PER_FRAME && spent < FRAME_MS) {
    const start = performance.now();
    iterate(settings, nodes, edges);
    spent += performance.now() - start;
    sinceFrame++;
  }
  if (frameWanted) sendFrame();
  if (sinceFrame < ITERATIONS_PER_FRAME && spent < FRAME_MS) schedule();
}

function sendFrame() {
  const xy = positions();
  // A settled run stops solving until the page asks for another frame.
  const settled =
    sinceFrame > 0 &&
    performance.now() - startedAt > MIN_RUN_MS &&
    motion(xy) / sinceFrame < settledMove;
  if (settled) running = false;
  frameWanted = false;
  sinceFrame = 0;
  spent = 0;
  last = xy;
  self.postMessage({ run, xy, settled });
}

function positions() {
  const order = nodes.length / PPN;
  const xy = new Float32Array(order * 2);
  for (let i = 0; i < order; i++) {
    xy[2 * i] = nodes[i * PPN + X];
    xy[2 * i + 1] = nodes[i * PPN + Y];
  }
  return xy;
}

// Mean distance the free nodes moved since the last frame, as a share of the
// layout's radius around the origin, where gravity centres it.
function motion(xy) {
  let moved = 0;
  let free = 0;
  let squares = 0;
  for (let i = 0; i < xy.length; i += 2) {
    squares += xy[i] ** 2 + xy[i + 1] ** 2;
    if (nodes[(i / 2) * PPN + FIXED]) continue;
    moved += Math.hypot(xy[i] - last[i], xy[i + 1] - last[i + 1]);
    free++;
  }
  const radius = Math.sqrt(squares / (xy.length / 2));
  return free && radius ? moved / free / radius : 0;
}

self.onmessage = ({ data }) => {
  switch (data.type) {
    case "start":
      ({ nodes, edges, settings, settledMove, run } = data);
      frameWanted = false;
      sinceFrame = 0;
      spent = 0;
      last = positions();
      startedAt = performance.now();
      running = true;
      schedule();
      break;
    case "pin": {
      // The dragged node: held where the pointer is, never moved by forces.
      const n = data.index * PPN;
      nodes[n + X] = data.x;
      nodes[n + Y] = data.y;
      nodes[n + FIXED] = 1;
      for (let e = 0; e < edges.length; e += PPE) {
        if (edges[e] === n || edges[e + 1] === n) edges[e + 2] = data.pull;
      }
      break;
    }
    case "frame":
      frameWanted = true;
      running = true;
      schedule();
      break;
    case "stop":
      running = false;
      break;
  }
};
