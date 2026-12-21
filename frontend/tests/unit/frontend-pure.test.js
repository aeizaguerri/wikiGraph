import test from "node:test";
import assert from "node:assert/strict";

import { clampCap } from "../../src/launcher.js";
import {
  communityColor,
  communityNames,
  legendData,
  levelColor,
  nodeAppearance,
  nodeSize,
  parseLens,
  wikipediaUrl,
} from "../../src/graph-style.js";

test("clampCap uses the launch cap defaults and inclusive limits", () => {
  assert.equal(clampCap("not a number"), 5000);
  assert.equal(clampCap(""), 5000);
  assert.equal(clampCap("0"), 1);
  assert.equal(clampCap("1"), 1);
  assert.equal(clampCap("5000"), 5000);
  assert.equal(clampCap("5001"), 5000);
  assert.equal(clampCap("17.9"), 17);
});

test("communityColor maps published ids to hues and unknown ids to neutral", () => {
  const expected = [
    "#d65151", "#51d678", "#9f51d6", "#d6c651", "#51c0d6", "#d65199",
    "#73d651", "#5751d6", "#d67e51", "#51d6a5", "#cb51d6", "#bad651",
  ];
  expected.forEach((color, id) => assert.equal(communityColor(id), color));
  assert.equal(communityColor(12), "#808080");
  assert.equal(communityColor(-1), "#808080");
});

test("levelColor maps reached depths to the ladder and deeper levels to neutral", () => {
  ["#f2f6ff", "#a9c3ea", "#5f83ad", "#3a5372"].forEach(
    (color, level) => assert.equal(levelColor(level), color),
  );
  assert.equal(levelColor(4), "#808080");
  assert.equal(levelColor(-1), "#808080");
});

test("parseLens preserves either supported choice and defaults unknown input", () => {
  assert.equal(parseLens("community"), "community");
  assert.equal(parseLens("level"), "level");
  assert.equal(parseLens("paisley"), "community");
  assert.equal(parseLens(undefined), "community");
});

test("nodeSize uses square-root degree scaling", () => {
  assert.equal(nodeSize(0), 2.5);
  assert.equal(nodeSize(1), 3.6);
  assert.ok(Math.abs(nodeSize(9) - 5.8) < 1e-12);
});

test("wikipediaUrl encodes titles after replacing spaces with underscores", () => {
  assert.equal(
    wikipediaUrl("es", "Biología y Química"),
    "https://es.wikipedia.org/wiki/Biolog%C3%ADa_y_Qu%C3%ADmica",
  );
  assert.equal(
    wikipediaUrl("en", "C++/C#? & spaces"),
    "https://en.wikipedia.org/wiki/C%2B%2B%2FC%23%3F_%26_spaces",
  );
});

const node = (fields) => ({
  communityColor: "#d65151", levelColor: "#a9c3ea", isSeed: false, label: "A", ...fields,
});

test("nodeAppearance paints the active lens and highlights the Seed page at rest", () => {
  assert.equal(nodeAppearance(node(), "community", null).color, "#d65151");
  assert.equal(nodeAppearance(node(), "level", null).color, "#a9c3ea");
  assert.equal(nodeAppearance(node(), "community", null).highlighted, undefined);
  assert.equal(nodeAppearance(node({ isSeed: true }), "level", null).highlighted, true);
});

test("nodeAppearance lets the spotlight own the canvas", () => {
  const seed = node({ isSeed: true });
  assert.deepEqual(
    nodeAppearance(seed, "community", "dimmed"),
    { ...seed, color: "#151b2c", highlighted: false, label: null },
  );
  assert.equal(nodeAppearance(seed, "community", "neighbor").highlighted, undefined);
  assert.equal(nodeAppearance(seed, "community", "neighbor").color, "#d65151");
  assert.equal(nodeAppearance(node(), "level", "focus").highlighted, true);
  assert.equal(nodeAppearance(node(), "level", "focus").label, "A");
});

test("legendData lists the communities present, in id order, named and counted", () => {
  const nodes = [{ communityId: 10, level: 1 }, { communityId: 2, level: 0 }, { communityId: 10, level: 2 }];
  assert.deepEqual(legendData("community", nodes, new Map([[10, "Barroco"]])), {
    encoding: "community",
    title: "Color = community",
    entries: [
      { label: "Community 2", color: "#9f51d6", count: 1 },
      { label: "Barroco", color: "#cb51d6", count: 2 },
    ],
  });
});

test("legendData folds community ids past the palette into one Other communities entry", () => {
  const ids = (count) => Array.from({ length: count }, (_, communityId) => ({ communityId, level: 0 }));
  const thirteen = legendData("community", ids(13)).entries;
  assert.equal(thirteen.length, 13);
  assert.deepEqual(thirteen.at(-1), { label: "Other communities", color: "#808080", count: 1 });
  const fifteen = legendData("community", ids(15)).entries;
  assert.equal(fifteen.length, 13);
  assert.deepEqual(fifteen.at(-1), { label: "Other communities", color: "#808080", count: 3 });
});

test("legendData shows only the levels the run reached", () => {
  const nodes = [{ communityId: 0, level: 1 }, { communityId: 0, level: 0 }, { communityId: 0, level: 1 }];
  assert.deepEqual(legendData("level", nodes), {
    encoding: "level",
    title: "Color = level",
    entries: [
      { label: "Level 0", color: "#f2f6ff", count: 1 },
      { label: "Level 1", color: "#a9c3ea", count: 2 },
    ],
  });
});

const article = (title, communityId, level = 1) => ({ title, communityId, level });
const link = (source, target) => ({ source, target });

test("communityNames names each community after its most linked member", () => {
  const nodes = [
    article("Mesa", 0, 0), article("Barroco", 1), article("Rococó", 1, 2), article("Silla", 0),
  ];
  const edges = [
    link("Mesa", "Barroco"), link("Mesa", "Silla"), link("Barroco", "Rococó"), link("Rococó", "Barroco"),
  ];
  assert.deepEqual(communityNames(nodes, edges), new Map([[0, "Mesa"], [1, "Barroco"]]));
});

test("communityNames counts links in both directions and does not favor the seed", () => {
  const nodes = [article("Mesa", 0, 0), article("Madera", 0), article("Roble", 0, 2)];
  const edges = [link("Mesa", "Madera"), link("Roble", "Madera")];
  assert.equal(communityNames(nodes, edges).get(0), "Madera");
});

test("communityNames breaks degree ties by lower level, then by title", () => {
  const byLevel = [article("Zeta", 0, 1), article("Alfa", 0, 2)];
  assert.equal(communityNames(byLevel, [link("Zeta", "Alfa")]).get(0), "Zeta");
  const byTitle = [article("Zeta", 0, 1), article("Alfa", 0, 1)];
  assert.equal(communityNames(byTitle, [link("Zeta", "Alfa")]).get(0), "Alfa");
  const isolated = [article("Beta", 3, 2), article("Gamma", 3, 2)];
  assert.equal(communityNames(isolated, []).get(3), "Beta");
});
