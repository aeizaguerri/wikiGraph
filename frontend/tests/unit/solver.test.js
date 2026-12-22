import test from "node:test";
import assert from "node:assert/strict";
import { createSolver } from "../../src/solver.js";

// Two hubs with `leaves` leaves each, joined by one link, on a fixed scatter.
function twoStars(leaves, options = {}) {
  const order = 2 + 2 * leaves;
  const links = [0, 1];
  for (let i = 2; i < order; i++) links.push(i % 2, i);
  const mass = new Float64Array(order).fill(1);
  for (const node of links) mass[node]++;
  return createSolver({
    x: Float64Array.from({ length: order }, (_, i) => Math.sin(i * 12.9898)),
    y: Float64Array.from({ length: order }, (_, i) => Math.cos(i * 78.233)),
    mass,
    fixed: new Uint8Array(order),
    links: Int32Array.from(links),
    theta: 0.5,
    slowDown: 1 + Math.log(order),
    ...options,
  });
}

const run = (solver, steps) => {
  for (let i = 0; i < steps; i++) solver.step();
  return solver;
};
const distance = ({ x, y }, a, b) => Math.hypot(x[a] - x[b], y[a] - y[b]);
const leafDistance = (solver, hub) => {
  let sum = 0, count = 0;
  for (let i = 2; i < solver.x.length; i++) {
    sum += distance(solver, hub, i);
    count++;
  }
  return sum / count;
};

test("a settled layout keeps leaves nearer to their own hub", () => {
  const solver = run(twoStars(30), 300);
  for (let i = 2; i < solver.x.length; i++) {
    assert.ok(distance(solver, i, i % 2) < distance(solver, i, 1 - (i % 2)), `leaf ${i}`);
  }
});

test("grouping far nodes keeps the size of the exact layout", () => {
  const exact = run(twoStars(100, { theta: 0 }), 300);
  const grouped = run(twoStars(100), 300);
  const ratio = leafDistance(grouped, 0) / leafDistance(exact, 0);
  assert.ok(Math.abs(ratio - 1) < 0.05, `ratio ${ratio}`);
});

test("fixed and pinned nodes stay put while the others follow", () => {
  const solver = run(twoStars(30), 300);
  solver.fixed[1] = 1;
  const other = [solver.x[1], solver.y[1]];
  const held = [solver.x[0] + 200, solver.y[0] + 200];
  solver.pin(0, ...held, 1);
  const behind = distance(solver, 0, 2);
  run(solver, 100);
  assert.deepEqual([solver.x[1], solver.y[1]], other);
  assert.deepEqual([solver.x[0], solver.y[0]], held);
  assert.ok(distance(solver, 0, 2) < behind);
});

test("nodes a hair apart do not throw each other out of the layout", () => {
  for (const gap of [0, 1e-3, 1e-9]) {
    const solver = run(twoStars(100), 200);
    const farthest = () => Math.max(...solver.x.map((x, i) => Math.hypot(x, solver.y[i])));
    const before = farthest();
    for (const [a, b] of [[0, 1], [2, 4]]) {
      solver.x[a] = solver.x[b] + gap;
      solver.y[a] = solver.y[b];
    }
    for (let i = 0; i < 50; i++) {
      solver.step();
      assert.ok(farthest() < 2 * before, `gap ${gap}, step ${i}: ${farthest()} from ${before}`);
    }
  }
});
