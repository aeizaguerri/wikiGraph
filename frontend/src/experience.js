import Graph from "graphology";
import Sigma from "sigma";
import forceAtlas2 from "graphology-layout-forceatlas2";
import FA2Layout from "graphology-layout-forceatlas2/worker";
import ForceSupervisor from "graphology-layout-force/worker";
import {
  DIM_EDGE_COLOR,
  EDGE_COLOR,
  LABEL_COLOR,
  PAPER_COLOR,
  SPOT_EDGE_COLOR,
  communityColor,
  communityNames,
  legendData,
  levelColor,
  nodeAppearance,
  nodeSize,
  parseLens,
  wikipediaUrl,
} from "./graph-style.js";
export {
  COLOR_LENS_VALUES,
  communityColor,
  levelColor,
  nodeSize,
  parseLens,
  wikipediaUrl,
} from "./graph-style.js";

const ZOOM_THRESHOLD = 6;
const LABEL_FONT = '"Barlow", system-ui, sans-serif';

// Physics contract (ticket 08): settle once (worker FA2), then STATIC at rest.
// Real topology changes and the first real drag movement trigger a bounded
// local supervisor burst; selection clicks and metadata-only updates stay inert.
const SETTLE_MS = 6000;
const DECAY_MS = 1500;
const DRAG_TRIGGER_PX = 5;

// Spotlight (ticket 09): hover previews, click pins. Incident edges darken
// at base thickness; everything else fades toward the paper.
const SPOT_EDGE_SIZE = 1;
const REHEAT_SETTINGS = {
  attraction: 0.0002,
  repulsion: 0.06,
  gravity: 0.0001,
  inertia: 0.8,
  maxMove: 8,
};

// A seeded PRNG so identical Graphs lay out identically across boots.
function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Labels sit on a paper halo, like the landing preview. A highlighted node
// gets an ink ring instead of sigma's default white box and shadow.
function drawLabel(context, data, settings) {
  if (!data.label) return;
  context.font = `${settings.labelWeight} ${settings.labelSize}px ${settings.labelFont}`;
  const x = data.x + data.size + 3;
  const y = data.y + settings.labelSize / 3;
  context.lineJoin = "round";
  context.lineWidth = 4;
  context.strokeStyle = PAPER_COLOR;
  context.strokeText(data.label, x, y);
  context.fillStyle = LABEL_COLOR;
  context.fillText(data.label, x, y);
}

function drawHover(context, data, settings) {
  context.beginPath();
  context.arc(data.x, data.y, data.size + 2, 0, Math.PI * 2);
  context.lineWidth = 1.5;
  context.strokeStyle = LABEL_COLOR;
  context.stroke();
  drawLabel(context, data, settings);
}

function toGraph(graphPayload) {
  const graph = new Graph({ type: "directed", multi: false });
  const rng = mulberry32(42);

  for (const article of graphPayload.nodes) {
    graph.addNode(article.title, {
      label: article.title,
      level: article.level,
      isSeed: article.isSeed,
      communityId: article.communityId,
      communityColor: communityColor(article.communityId),
      levelColor: levelColor(article.level),
      x: rng() * 2 - 1,
      y: rng() * 2 - 1,
    });
  }
  for (const link of graphPayload.edges) {
    graph.addEdge(link.source, link.target, { color: EDGE_COLOR });
  }
  for (const node of graph.nodes()) {
    graph.setNodeAttribute(node, "size", nodeSize(graph.degree(node)));
  }
  return graph;
}

export function createExperience(graphPayload, container, options = {}) {
  const graph = toGraph(graphPayload);

  // Spotlight focus state: a reducer recipe, not an overlay pass. The node
  // and edge reducers below are driven entirely by `spotlightNode`.
  let language = graphPayload.language ?? "es";
  let payloadSignature = JSON.stringify(graphPayload);
  let names = communityNames(graphPayload.nodes, graphPayload.edges);
  const onSelection = options.onSelection ?? (() => {});
  let spotlightNode = null;
  let pinnedNode = null;
  let hoverNode = null;
  let spotlightNeighbors = new Set();

  // Color lens state (ticket 10): the reducers read it on every refresh.
  // setLens only runs after Sigma exists (the UI drives it), so referencing
  // sigma inside is safe despite the declaration order below.
  let lens = parseLens(options.lens);

  function getLens() {
    return lens;
  }

  function setLens(next) {
    lens = parseLens(next);
    sigma.refresh();
    return lens;
  }

  const DIM_EDGE = { color: DIM_EDGE_COLOR, size: 1 };
  const SPOT_EDGE = { color: SPOT_EDGE_COLOR, size: SPOT_EDGE_SIZE };

  function setSpotlight(node) {
    spotlightNode = node;
    spotlightNeighbors = node ? new Set(graph.neighbors(node)) : new Set();
    sigma.refresh();
  }

  function articleInfo(node) {
    return {
      title: node,
      level: graph.getNodeAttribute(node, "level"),
      degree: graph.degree(node),
      communityId: graph.getNodeAttribute(node, "communityId"),
      communityName: names.get(graph.getNodeAttribute(node, "communityId")),
      communityColor: graph.getNodeAttribute(node, "communityColor"),
      url: wikipediaUrl(language, node),
    };
  }

  // Reducers must exist before Sigma construction: the constructor renders.
  const nodeFocus = (node) => {
    if (!spotlightNode) return null;
    if (node === spotlightNode) return "focus";
    return spotlightNeighbors.has(node) ? "neighbor" : "dimmed";
  };
  const nodeReducer = (node, data) => nodeAppearance(data, lens, nodeFocus(node));
  const edgeReducer = (edge, data) => {
    const res = { ...data };
    if (spotlightNode) {
      const [source, target] = graph.extremities(edge);
      const incident = source === spotlightNode || target === spotlightNode;
      res.color = incident ? SPOT_EDGE.color : DIM_EDGE.color;
      res.size = incident ? SPOT_EDGE.size : DIM_EDGE.size;
    }
    return res;
  };

  const sigma = new Sigma(graph, container, {
    nodeReducer,
    edgeReducer,
    labelColor: { color: LABEL_COLOR },
    labelFont: LABEL_FONT,
    labelWeight: "500",
    labelRenderedSizeThreshold: ZOOM_THRESHOLD,
    defaultDrawNodeLabel: drawLabel,
    defaultDrawNodeHover: drawHover,
  });
  // Resizing clears canvas buffers; schedule a render even when physics is static.
  const resizeObserver = new ResizeObserver(() => sigma.scheduleRefresh());
  resizeObserver.observe(container);

  // ---- physics lifecycle: settling → static, drag re-heats, then decays ----
  let physicsState = "settling";
  const onState = (options.onState ?? (() => {}));
  onState(physicsState);

  function setPhysicsState(next) {
    physicsState = next;
    onState(next);
  }

  let settleTimer = null;
  const fa2 = new FA2Layout(graph, {
    settings: forceAtlas2.inferSettings(graph),
  });
  fa2.start();
  settleTimer = setTimeout(stopSettle, SETTLE_MS);

  function stopSettle() {
    if (physicsState !== "settling") return;
    clearTimeout(settleTimer);
    settleTimer = null;
    fa2.stop();
    fa2.kill();
    setPhysicsState("static");
  }

  // The supervisor respects the "fixed" node attribute (FA2 does not), so it
  // owns every burst; a drag during settle swaps physics mid-flight.
  let supervisor = null;
  let decayTimer = null;

  function reheat() {
    if (physicsState !== "settling" && physicsState !== "static") return;
    stopSettle();
    if (!supervisor) {
      supervisor = new ForceSupervisor(graph, { settings: REHEAT_SETTINGS });
    }
    clearTimeout(decayTimer);
    supervisor.start();
    setPhysicsState("re-heating");
  }

  function startDecay() {
    if (physicsState !== "re-heating") return;
    clearTimeout(decayTimer);
    decayTimer = setTimeout(() => {
      decayTimer = null;
      supervisor.stop();
      setPhysicsState("static");
    }, DECAY_MS);
  }

  // ---- drag with re-heat on first real movement; clicks stay inert ----
  // Sigma v3 has no "downNode" event (that was v2): hit-test the mousedown
  // against the GPU picking buffer. A movement threshold keeps stray shakes
  // while pressing a node from counting as a drag.
  const mouseCaptor = sigma.getMouseCaptor();
  let dragging = null;

  mouseCaptor.on("mousedown", (e) => {
    const node = sigma.getNodeAtPosition(e);
    if (!node) return;
    dragging = { node, startX: e.x, startY: e.y };
    graph.setNodeAttribute(node, "fixed", true);
  });
  mouseCaptor.on("mousemove", (e) => {
    if (!dragging) return;
    const moved = Math.hypot(e.x - dragging.startX, e.y - dragging.startY);
    if (moved < DRAG_TRIGGER_PX) return;
    const pos = sigma.viewportToGraph(e);
    graph.setNodeAttribute(dragging.node, "x", pos.x);
    graph.setNodeAttribute(dragging.node, "y", pos.y);
    // Only genuine movement re-heats: plain selection clicks must leave the
    // settled layout untouched.
    if (physicsState !== "re-heating") reheat();
    e.preventSigmaDefault();
    e.original.preventDefault();
    e.original.stopPropagation();
  });
  const release = () => {
    if (!dragging) return;
    graph.setNodeAttribute(dragging.node, "fixed", false);
    dragging = null;
    if (physicsState === "re-heating") startDecay();
  };
  mouseCaptor.on("mouseup", release);
  window.addEventListener("mouseup", release);

  // Reserve one-finger node gestures before Sigma pans the camera. Touch
  // coordinates already use viewport pixels, just like the mouse captor.
  // Background and two-finger gestures retain Sigma's native navigation.
  const touchCaptor = sigma.getTouchCaptor();
  let touchDrag = null;
  let suppressTouchTap = false;
  let multiTouch = false;

  function releaseTouch() {
    if (!touchDrag) return;
    graph.setNodeAttribute(touchDrag.node, "fixed", false);
    if (touchDrag.moved) sigma.setCustomBBox(touchDrag.previousBBox);
    touchDrag = null;
    if (physicsState === "re-heating") startDecay();
  }

  touchCaptor.on("touchdown", (e) => {
    releaseTouch();
    if (e.touches.length !== 1) {
      multiTouch = true;
      suppressTouchTap = true;
      return;
    }
    // The remaining finger after a pinch is not a new node drag.
    if (multiTouch) return;
    suppressTouchTap = false;
    const point = e.touches[0];
    const node = sigma.getNodeAtPosition(point);
    if (!node) return;
    touchDrag = { node, startX: point.x, startY: point.y, moved: false };
    graph.setNodeAttribute(node, "fixed", true);
  });
  touchCaptor.on("touchmove", (e) => {
    if (!touchDrag) return;
    if (e.touches.length !== 1) {
      releaseTouch();
      return;
    }
    e.preventSigmaDefault();
    const point = e.touches[0];
    if (!touchDrag.moved &&
        Math.hypot(point.x - touchDrag.startX, point.y - touchDrag.startY) < DRAG_TRIGGER_PX) return;
    if (!touchDrag.moved) {
      // Re-heating changes graph extents. Keep the viewport-to-graph mapping
      // stable under the finger until release, then restore normal fitting.
      touchDrag.previousBBox = sigma.getCustomBBox();
      sigma.setCustomBBox(touchDrag.previousBBox ?? sigma.getBBox());
      touchDrag.moved = true;
    }
    suppressTouchTap = true;
    const pos = sigma.viewportToGraph(point);
    graph.mergeNodeAttributes(touchDrag.node, { x: pos.x, y: pos.y });
    if (physicsState !== "re-heating") reheat();
  });
  touchCaptor.on("touchup", (e) => {
    if (e.original.type === "touchcancel") suppressTouchTap = true;
    releaseTouch();
    // Sigma may retain a released point after a pinch; the DOM event owns
    // the actual active-finger count at the end of the gesture.
    if (!e.original.touches.length) multiTouch = false;
  });
  const resetTouchGesture = (e) => {
    if (e.touches.length) return;
    multiTouch = false;
    suppressTouchTap = false;
  };
  // Sigma clears its touch positions while handling the 2→1 transition, so
  // it may ignore the final DOM touchend and never emit a final touchup.
  document.addEventListener("touchend", resetTouchGesture);
  document.addEventListener("touchcancel", resetTouchGesture);
  const ignoreTouchTap = (e) =>
    e.event.original.type.startsWith("touch") && suppressTouchTap;
  // Sigma's tap tolerance is larger than our drag threshold. Short drags,
  // cancellation and pinches must not also select an article or double-zoom.
  sigma.on("doubleClickNode", (e) => {
    if (ignoreTouchTap(e)) e.preventSigmaDefault();
  });
  sigma.on("doubleClickStage", (e) => {
    if (ignoreTouchTap(e)) e.preventSigmaDefault();
  });

  // ---- spotlight: hover previews, click pins, backdrop click unpins ----
  // A pinned selection outranks the transient hover; a click without movement
  // is a deselect (drags never emit click events).
  sigma.on("enterNode", (e) => {
    hoverNode = e.node;
    if (!pinnedNode) setSpotlight(e.node);
  });
  sigma.on("leaveNode", () => {
    hoverNode = null;
    if (!pinnedNode) setSpotlight(null);
  });
  sigma.on("clickNode", (e) => {
    if (ignoreTouchTap(e) || pinnedNode) return;
    pinnedNode = e.node;
    setSpotlight(e.node);
    onSelection(articleInfo(e.node));
  });
  sigma.on("clickStage", (e) => {
    if (ignoreTouchTap(e) || !pinnedNode) return;
    pinnedNode = null;
    setSpotlight(hoverNode);
    onSelection(null);
  });

  function update(nextPayload) {
    const signature = JSON.stringify(nextPayload);
    if (signature === payloadSignature) return;
    const next = toGraph(nextPayload);
    language = nextPayload.language ?? "es";
    names = communityNames(nextPayload.nodes, nextPayload.edges);
    // Reconcile in place: Sigma and its camera survive, as do existing positions.
    let topologyChanged = false;
    for (const node of graph.nodes()) {
      if (!next.hasNode(node)) {
        graph.dropNode(node);
        topologyChanged = true;
      }
    }
    for (const node of next.nodes()) {
      const attrs = next.getNodeAttributes(node);
      if (graph.hasNode(node)) {
        const { x, y, ...metadata } = attrs;
        graph.mergeNodeAttributes(node, metadata);
      } else {
        graph.addNode(node, attrs);
        topologyChanged = true;
      }
    }
    for (const edge of graph.edges()) {
      const [source, target] = graph.extremities(edge);
      if (!next.hasDirectedEdge(source, target)) {
        graph.dropEdge(edge);
        topologyChanged = true;
      }
    }
    next.forEachEdge((edge, attrs, source, target) => {
      if (!graph.hasDirectedEdge(source, target)) {
        graph.addEdge(source, target, attrs);
        topologyChanged = true;
      }
    });
    if (pinnedNode && !graph.hasNode(pinnedNode)) pinnedNode = null;
    if (hoverNode && !graph.hasNode(hoverNode)) hoverNode = null;
    setSpotlight(pinnedNode ?? hoverNode);
    onSelection(pinnedNode ? articleInfo(pinnedNode) : null);
    payloadSignature = signature;
    // The initial FA2 layout keeps settling normally. Later topology changes
    // wake the local solver; active gestures own the decay timing until release.
    if (topologyChanged && physicsState !== "settling") {
      if (physicsState === "static") reheat();
      if (!dragging && !touchDrag) startDecay();
    }
  }

  return {
    graph,
    sigma,
    update,
    getState: () => physicsState,
    getSpotlight: () => spotlightNode,
    getSelected: () => pinnedNode,
    getLens,
    setLens,
    clearSelection() {
      if (!pinnedNode) return;
      pinnedNode = null;
      setSpotlight(hoverNode);
      onSelection(null);
    },
    legendData: () => legendData(lens, graph.mapNodes((_, attrs) => attrs), names),
    destroy() {
      releaseTouch();
      clearTimeout(settleTimer);
      clearTimeout(decayTimer);
      try {
        fa2.stop();
        fa2.kill();
      } catch {
        // worker may already be dead
      }
      if (supervisor) supervisor.kill();
      window.removeEventListener("mouseup", release);
      document.removeEventListener("touchend", resetTouchGesture);
      document.removeEventListener("touchcancel", resetTouchGesture);
      resizeObserver.disconnect();
      sigma.kill();
    },
  };
}
