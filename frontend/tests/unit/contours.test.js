import test from "node:test";
import assert from "node:assert/strict";

import { contourLines } from "../../src/contours.js";

const SIZE = { width: 200, height: 200 };

function segments(flat) {
  const list = [];
  for (let i = 0; i < flat.length; i += 4) list.push(flat.slice(i, i + 4));
  return list;
}

test("no points gives no contour lines", () => {
  const { thin, thick } = contourLines([], SIZE);
  assert.deepEqual(thin, []);
  assert.deepEqual(thick, []);
});

test("a single point gives closed loops around it", () => {
  const point = { x: 100, y: 100, weight: 2.5, spread: 30 };
  const { thin, thick } = contourLines([point], SIZE);
  assert.ok(thin.length > 0);
  assert.ok(thick.length > 0);
  const endpoints = new Map();
  const key = (x, y) => `${Math.round(x * 1000)},${Math.round(y * 1000)}`;
  for (const [x1, y1, x2, y2] of [...segments(thin), ...segments(thick)]) {
    for (const [x, y] of [[x1, y1], [x2, y2]]) {
      const k = key(x, y);
      endpoints.set(k, (endpoints.get(k) ?? 0) + 1);
    }
    const midX = (x1 + x2) / 2;
    const midY = (y1 + y2) / 2;
    assert.ok(Math.hypot(midX - point.x, midY - point.y) < 100);
  }
  for (const count of endpoints.values()) assert.equal(count % 2, 0);
});

test("more height gives more contour lines", () => {
  const size = { width: 240, height: 240 };
  const low = contourLines([{ x: 120, y: 120, weight: 1, spread: 35 }], size);
  const high = contourLines([{ x: 120, y: 120, weight: 3, spread: 35 }], size);
  assert.ok(high.thin.length + high.thick.length > low.thin.length + low.thick.length);
});
