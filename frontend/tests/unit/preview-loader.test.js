import test from "node:test";
import assert from "node:assert/strict";

import { PREVIEW_INTERVAL_MS, previewLoader } from "../../src/preview-loader.js";

const settle = () => new Promise((resolve) => setImmediate(resolve));

function deferredLoads() {
  const pending = [];
  const load = () => new Promise((resolve) => pending.push(resolve));
  return { load, pending };
}

test("a burst of asks makes one request, and asks during it make one more after the interval", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  const { load, pending } = deferredLoads();
  const request = previewLoader(load);

  request();
  request();
  t.mock.timers.tick(0);
  assert.equal(pending.length, 1);

  request();
  request();
  pending[0]();
  await settle();
  t.mock.timers.tick(PREVIEW_INTERVAL_MS - 1);
  assert.equal(pending.length, 1);
  t.mock.timers.tick(1);
  assert.equal(pending.length, 2);
});

test("a failed request does not stop later ones", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"] });
  let calls = 0;
  const request = previewLoader(async () => {
    calls += 1;
    throw new Error("network");
  });

  request();
  t.mock.timers.tick(0);
  await settle();
  request();
  t.mock.timers.tick(PREVIEW_INTERVAL_MS);
  await settle();
  assert.equal(calls, 2);
});
