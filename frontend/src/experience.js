import Graph from "graphology";
import Sigma from "sigma";
import { createLayout, redrawAll } from "./layout.js";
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

// Physics contract (ticket 08): settle once, then STATIC at rest. Real
// topology changes and the first real drag movement start a bounded run of
// the same solver; selection clicks and metadata-only updates stay inert.
// The solver rests as soon as nothing moves any more; these are upper bounds.
const SETTLE_MS = 6000;
const DECAY_MS = 1500;
// A topology change after the first settle: long enough to fold the new
// articles, placed beside their neighbours, into the layout.
const GROW_MS = 3000;
const DRAG_TRIGGER_PX = 5;
// How far from its neighbours' centre a new article starts, as a share of
// the layout's extent.
const NEW_NODE_JITTER = 0.02;
// The first layout scatters the articles with this many links and starts the
// others beside them, which halves the work left for the solver. A graph
// without any stays scattered.
const HUB_DEGREE = 10;

// Spotlight (ticket 09): hover previews, click pins. Incident edges darken
// at base thickness; everything else fades toward the paper.
const SPOT_EDGE_SIZE = 1;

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

function articleAttributes(article) {
  return {
    label: article.title,
    level: article.level,
    isSeed: article.isSeed,
    communityId: article.communityId,
    communityColor: communityColor(article.communityId),
    levelColor: levelColor(article.level),
  };
}

function toGraph(graphPayload, rng) {
  const graph = new Graph({ type: "directed", multi: false });
  for (const article of graphPayload.nodes) {
    graph.addNode(article.title, {
      ...articleAttributes(article),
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
  const rng = mulberry32(42);
  const graph = toGraph(graphPayload, rng);
  const small = graph.filterNodes((node) => graph.degree(node) < HUB_DEGREE);
  if (small.length < graph.order) placeNear(small);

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
    redrawAll(sigma);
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
  const resizeObserver = new ResizeObserver(() => redrawAll(sigma));
  resizeObserver.observe(container);

  // ---- physics: one solver; settle, growth and drags are runs of it ----
  // settling: the first full settle. re-heating: a drag, the rest after it,
  // or a topology change. static: the solver is stopped and nothing moves.
  const layout = createLayout(graph, sigma, rest);
  const onState = options.onState ?? (() => {});
  let physicsState = "settling";
  let restAt = 0;
  let restTimer = null;
  let wholeGraphRun = false; // the first settle or a growth run is going
  // A drag holds the view still. When the whole graph took shape meanwhile,
  // the view no longer fits it.
  let refitAtRest = false;
  let gesture = null; // the held node: { node, source, startX, startY, moved }

  function setPhysicsState(next) {
    physicsState = next;
    onState(next);
  }

  // Let the solver run for up to `ms` more.
  function runFor(ms) {
    restAt = Math.max(restAt, performance.now() + ms);
    clearTimeout(restTimer);
    restTimer = setTimeout(rest, restAt - performance.now());
  }

  function rest() {
    clearTimeout(restTimer);
    if (gesture?.moved) {
      // The release schedules the rest. A whole graph that settled around a
      // held node hands the drag over to a local run.
      if (wholeGraphRun) settleAround(gesture.node);
      return;
    }
    layout.stop();
    restAt = 0;
    if (refitAtRest) {
      refitAtRest = false;
      sigma.setCustomBBox(null);
      sigma.refresh({ partialGraph: {}, schedule: true });
    }
    wholeGraphRun = false;
    setPhysicsState("static");
  }

  // Only the node's neighbours free: the rest of the layout holds still and
  // anchors them.
  function settleAround(node) {
    const near = new Set(graph.neighbors(node));
    layout.start((other) => near.has(other), { local: true });
    wholeGraphRun = false;
    const { x, y } = graph.getNodeAttributes(node);
    layout.pin(node, x, y);
  }

  // Every node free: the first settle and each topology change.
  function settleAll(state, ms) {
    layout.start(() => true);
    wholeGraphRun = true;
    if (gesture?.moved) {
      refitAtRest = true;
      const { x, y } = graph.getNodeAttributes(gesture.node);
      layout.pin(gesture.node, x, y);
    }
    setPhysicsState(state);
    runFor(ms);
  }

  onState(physicsState);
  settleAll("settling", SETTLE_MS);

  // ---- drag: the node follows the pointer, its neighbours follow the node ----
  // Shared by mouse and touch. Only genuine movement past DRAG_TRIGGER_PX
  // starts physics, so a plain selection click leaves the layout untouched.
  function grab(node, source, point) {
    gesture = { node, source, startX: point.x, startY: point.y, moved: false };
    graph.setNodeAttribute(node, "fixed", true);
  }

  // Returns false while the pointer is still within the click tolerance.
  function dragTo(point) {
    if (!gesture.moved) {
      if (Math.hypot(point.x - gesture.startX, point.y - gesture.startY) < DRAG_TRIGGER_PX) return false;
      gesture.moved = true;
      // Moving nodes change the graph's extent. Hold the graph-to-viewport
      // mapping so the view does not rescale under the pointer.
      if (!sigma.getCustomBBox()) sigma.setCustomBBox(sigma.getBBox());
      // Replaces the rest of a previous drag, if one is still going.
      if (wholeGraphRun) refitAtRest = true;
      else settleAround(gesture.node);
      setPhysicsState("re-heating");
    }
    const { x, y } = sigma.viewportToGraph(point);
    layout.pin(gesture.node, x, y);
    return true;
  }

  // Returns whether the released gesture was a drag. The dropped node stays
  // where it was left while its neighbourhood comes to rest around it.
  function drop() {
    if (!gesture) return false;
    const { node, moved } = gesture;
    gesture = null;
    graph.setNodeAttribute(node, "fixed", false);
    if (moved && layout.isSettled()) rest();
    else if (moved) runFor(DECAY_MS);
    return moved;
  }

  // Sigma v3 has no "downNode" event (that was v2): hit-test the mousedown
  // against the GPU picking buffer. While a node is held sigma never pans,
  // and a drag must not end as a click that selects.
  const mouseCaptor = sigma.getMouseCaptor();
  // Sigma reads the GPU back on every pointer move to find the hovered node.
  // During a drag that is the held node.
  const nodeAtPosition = sigma.getNodeAtPosition.bind(sigma);
  sigma.getNodeAtPosition = (point) => (gesture?.moved ? gesture.node : nodeAtPosition(point));
  let suppressClick = false;

  mouseCaptor.on("mousedown", (e) => {
    suppressClick = false;
    const node = sigma.getNodeAtPosition(e);
    if (node) grab(node, "mouse", e);
  });
  mouseCaptor.on("mousemovebody", (e) => {
    if (gesture?.source !== "mouse") return;
    e.preventSigmaDefault();
    e.original.preventDefault();
    dragTo(e);
  });
  const release = () => {
    if (gesture?.source === "mouse" && drop()) suppressClick = true;
  };
  mouseCaptor.on("mouseup", release);
  window.addEventListener("mouseup", release);

  // Reserve one-finger node gestures before Sigma pans the camera. Touch
  // coordinates already use viewport pixels, just like the mouse captor.
  // Background and two-finger gestures retain Sigma's native navigation.
  const touchCaptor = sigma.getTouchCaptor();
  let suppressTouchTap = false;
  let multiTouch = false;

  function releaseTouch() {
    if (gesture?.source === "touch") drop();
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
    if (node) grab(node, "touch", point);
  });
  touchCaptor.on("touchmove", (e) => {
    if (gesture?.source !== "touch") return;
    if (e.touches.length !== 1) {
      releaseTouch();
      return;
    }
    e.preventSigmaDefault();
    if (dragTo(e.touches[0])) suppressTouchTap = true;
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
  // Sigma's tap tolerance is larger than our drag threshold. Drags,
  // cancellation and pinches must not also select an article or double-zoom.
  const ignoreTap = (e) =>
    e.event.original.type.startsWith("touch") ? suppressTouchTap : suppressClick;
  sigma.on("doubleClickNode", (e) => {
    if (ignoreTap(e)) e.preventSigmaDefault();
  });
  sigma.on("doubleClickStage", (e) => {
    if (ignoreTap(e)) e.preventSigmaDefault();
  });

  // ---- spotlight: hover previews, click pins, backdrop click unpins ----
  // A pinned selection outranks the transient hover. A held node keeps the
  // spotlight while it is dragged over others.
  sigma.on("enterNode", (e) => {
    if (gesture?.moved) return;
    hoverNode = e.node;
    if (!pinnedNode) setSpotlight(e.node);
  });
  sigma.on("leaveNode", () => {
    if (gesture?.moved) return;
    hoverNode = null;
    if (!pinnedNode) setSpotlight(null);
  });
  sigma.on("clickNode", (e) => {
    if (ignoreTap(e) || pinnedNode) return;
    pinnedNode = e.node;
    setSpotlight(e.node);
    onSelection(articleInfo(e.node));
  });
  sigma.on("clickStage", (e) => {
    if (ignoreTap(e) || !pinnedNode) return;
    pinnedNode = null;
    setSpotlight(hoverNode);
    onSelection(null);
  });

  // Articles start beside the neighbours that already have a place, so the
  // whole-graph run that follows only needs to fold them in.
  function placeNear(added) {
    const pending = new Set(added);
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    graph.forEachNode((node, { x, y }) => {
      if (pending.has(node)) return;
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
      minY = Math.min(minY, y); maxY = Math.max(maxY, y);
    });
    if (minX > maxX) [minX, maxX, minY, maxY] = [-1, 1, -1, 1];
    // A one-node layout has no extent; the initial positions span [-1, 1].
    const jitter = NEW_NODE_JITTER * Math.max(maxX - minX, maxY - minY, 2);
    let placed = true;
    while (pending.size && placed) {
      placed = false;
      for (const node of pending) {
        let x = 0, y = 0, known = 0;
        graph.forEachNeighbor(node, (other, attrs) => {
          if (pending.has(other)) return;
          x += attrs.x;
          y += attrs.y;
          known++;
        });
        if (!known) continue;
        const angle = rng() * Math.PI * 2;
        const radius = jitter * (0.5 + rng() / 2);
        graph.mergeNodeAttributes(node, {
          x: x / known + Math.cos(angle) * radius,
          y: y / known + Math.sin(angle) * radius,
        });
        pending.delete(node);
        placed = true;
      }
    }
    // Articles with no placed neighbour land anywhere in the current layout.
    for (const node of pending) {
      graph.mergeNodeAttributes(node, {
        x: minX + rng() * (maxX - minX),
        y: minY + rng() * (maxY - minY),
      });
    }
  }

  function update(nextPayload) {
    const signature = JSON.stringify(nextPayload);
    if (signature === payloadSignature) return;
    payloadSignature = signature;
    language = nextPayload.language ?? "es";
    names = communityNames(nextPayload.nodes, nextPayload.edges);
    // Reconcile in place: Sigma and its camera survive, as do existing positions.
    const articles = new Map(nextPayload.nodes.map((article) => [article.title, article]));
    const links = new Set(nextPayload.edges.map((link) => `${link.source}\n${link.target}`));
    const added = [];
    let topologyChanged = false;
    for (const node of graph.nodes()) {
      if (!articles.has(node)) {
        graph.dropNode(node);
        topologyChanged = true;
      }
    }
    for (const edge of graph.edges()) {
      const [source, target] = graph.extremities(edge);
      if (!links.has(`${source}\n${target}`)) {
        graph.dropEdge(edge);
        topologyChanged = true;
      }
    }
    for (const [title, article] of articles) {
      if (graph.hasNode(title)) continue;
      graph.addNode(title, { ...articleAttributes(article), x: 0, y: 0 });
      added.push(title);
      topologyChanged = true;
    }
    for (const link of nextPayload.edges) {
      if (graph.hasDirectedEdge(link.source, link.target)) continue;
      graph.addEdge(link.source, link.target, { color: EDGE_COLOR });
      topologyChanged = true;
    }
    // One batched metadata pass; positions are never taken from a snapshot.
    graph.updateEachNodeAttributes((node, attrs) => ({
      ...attrs,
      ...articleAttributes(articles.get(node)),
      size: nodeSize(graph.degree(node)),
    }));
    placeNear(added);
    if (pinnedNode && !graph.hasNode(pinnedNode)) pinnedNode = null;
    if (hoverNode && !graph.hasNode(hoverNode)) hoverNode = null;
    if (gesture && !graph.hasNode(gesture.node)) gesture = null;
    setSpotlight(pinnedNode ?? hoverNode);
    onSelection(pinnedNode ? articleInfo(pinnedNode) : null);
    if (topologyChanged) {
      // The graph's extent changes: let the view fit it again unless a
      // node is held under the pointer.
      if (!gesture?.moved) sigma.setCustomBBox(null);
      settleAll(physicsState === "static" ? "re-heating" : physicsState, GROW_MS);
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
      clearTimeout(restTimer);
      layout.kill();
      window.removeEventListener("mouseup", release);
      document.removeEventListener("touchend", resetTouchGesture);
      document.removeEventListener("touchcancel", resetTouchGesture);
      resizeObserver.disconnect();
      sigma.kill();
    },
  };
}
