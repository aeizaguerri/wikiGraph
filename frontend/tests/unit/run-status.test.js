import test from "node:test";
import assert from "node:assert/strict";

import { RUN_STATUS, statusLine } from "../../src/run-status.js";

test("every graph status the API reports has an entry", () => {
  for (const status of ["running", "overload_waiting", "recoverable", "failed", "expired", "completed"]) {
    assert.ok(RUN_STATUS[status], status);
  }
});

test("a ready graph reports its counts with thousands separators", () => {
  assert.deepEqual(statusLine({ status: "completed", crawled: 51, discovered: 5000, truncated: false }), {
    label: "Ready", tone: "done", canResume: false, text: "51 articles crawled · 5,000 found",
  });
  assert.equal(
    statusLine({ status: "completed", crawled: 51, discovered: 5000, truncated: true }).text,
    "51 articles crawled · 5,000 found · partial, node cap reached",
  );
  assert.equal(statusLine({ status: "completed", crawled: 1, discovered: 58 }).text, "1 article crawled · 58 found");
});

test("a building graph says the tab can close", () => {
  assert.deepEqual(statusLine({ status: "running", crawled: 39, discovered: 3657 }), {
    label: "Building", tone: "live", canResume: false, text: "39 crawled · 3,657 found · you can close this tab",
  });
});

test("only an interrupted graph can resume", () => {
  const resumable = Object.keys(RUN_STATUS).filter((status) => statusLine({ status }).canResume);
  assert.deepEqual(resumable, ["recoverable"]);
  assert.equal(statusLine({ status: "recoverable", crawled: 23, discovered: 1802 }).text, "23 crawled · 1,802 found · stopped before it finished");
});

test("the API's error replaces the default note and unknown counts stay out", () => {
  assert.deepEqual(statusLine({ status: "failed", error: "Wikipedia did not answer." }), {
    label: "Failed", tone: "error", canResume: false, text: "Wikipedia did not answer.",
  });
  assert.equal(statusLine({ status: "expired" }).text, "this graph is no longer available");
});
