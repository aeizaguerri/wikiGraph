// The layout solver off the main thread. The page sends a run and the worker
// iterates it until it settles or is told to stop. Positions go back only
// when the page asks for a frame, and each frame carries `steps` iterations,
// or fewer when they take over `ms`: a small graph animates into place
// instead of jumping, and a drag never keeps a core busy.
import { createSolver } from "./solver.js";

// A small graph settles within a few frames: this lets it be seen doing so.
const MIN_RUN_MS = 800;

let solver = null;
let settledMove = 0;
let pace = null; // { steps, ms } solved per frame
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
  if (!frameSolved()) {
    const start = performance.now();
    solver.step();
    spent += performance.now() - start;
    sinceFrame++;
  }
  if (frameWanted && frameSolved()) sendFrame();
  if (running && !frameSolved()) schedule();
}

function frameSolved() {
  return sinceFrame >= pace.steps || spent >= pace.ms;
}

function sendFrame() {
  const now = { x: solver.x.slice(), y: solver.y.slice() };
  // A settled run stops solving until the page asks for another frame.
  const settled =
    performance.now() - startedAt > MIN_RUN_MS && motion(now) / sinceFrame < settledMove;
  if (settled) running = false;
  frameWanted = false;
  sinceFrame = 0;
  spent = 0;
  last = now;
  self.postMessage({ run, ...now, settled });
}

// Mean distance the free nodes moved since the last frame, as a share of the
// layout's radius around the origin, where gravity centres it.
function motion({ x, y }) {
  let moved = 0;
  let free = 0;
  let squares = 0;
  for (let i = 0; i < x.length; i++) {
    squares += x[i] ** 2 + y[i] ** 2;
    if (solver.fixed[i]) continue;
    moved += Math.hypot(x[i] - last.x[i], y[i] - last.y[i]);
    free++;
  }
  const radius = Math.sqrt(squares / x.length);
  return free && radius ? moved / free / radius : 0;
}

self.onmessage = ({ data }) => {
  switch (data.type) {
    case "start":
      ({ settledMove, pace, run } = data);
      solver = createSolver(data.problem);
      last = { x: solver.x.slice(), y: solver.y.slice() };
      frameWanted = false;
      sinceFrame = 0;
      spent = 0;
      startedAt = performance.now();
      running = true;
      schedule();
      break;
    case "pin":
      solver.pin(data.index, data.x, data.y, data.pull);
      break;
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
