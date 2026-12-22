// ForceAtlas2 off the main thread. The page sends a full node/edge matrix
// (graphology-layout-forceatlas2's own layout) and the worker iterates it
// until told to stop. Positions go back only when the page asks for a frame,
// and each frame buys at most ITERATIONS_PER_FRAME iterations or FRAME_MS of
// solving (always at least one iteration): a small graph animates into place
// instead of jumping, and a drag never keeps a core busy.
import iterate from "graphology-layout-forceatlas2/iterate.js";

const PPN = 10; // floats per node in the FA2 matrix
const X = 0;
const Y = 1;
const FIXED = 9;
const ITERATIONS_PER_FRAME = 3;
const FRAME_MS = 4;

let nodes = null;
let edges = null;
let settings = null;
let running = false;
let frameWanted = false;
let scheduled = false;
let sinceFrame = 0; // iterations since the last frame went out
let spent = 0; // milliseconds solved since the last frame went out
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
  frameWanted = false;
  sinceFrame = 0;
  spent = 0;
  const order = nodes.length / PPN;
  const xy = new Float32Array(order * 2);
  for (let i = 0; i < order; i++) {
    xy[2 * i] = nodes[i * PPN + X];
    xy[2 * i + 1] = nodes[i * PPN + Y];
  }
  self.postMessage({ run, xy }, [xy.buffer]);
}

self.onmessage = ({ data }) => {
  switch (data.type) {
    case "start":
      ({ nodes, edges, settings, run } = data);
      frameWanted = false;
      sinceFrame = 0;
      spent = 0;
      running = true;
      schedule();
      break;
    case "pin": {
      // The dragged node: held where the pointer is, never moved by forces.
      const n = data.index * PPN;
      nodes[n + X] = data.x;
      nodes[n + Y] = data.y;
      nodes[n + FIXED] = 1;
      break;
    }
    case "frame":
      frameWanted = true;
      if (running) schedule();
      else if (nodes) sendFrame();
      break;
    case "stop":
      running = false;
      break;
  }
};
