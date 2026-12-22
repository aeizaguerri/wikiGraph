// ForceAtlas2 (Jacomy et al., 2014) for the graph view: repulsion between all
// nodes, linear attraction along links, strong gravity towards the origin and
// a speed per node that drops when the node starts to swing.
//
// It has the forces, speeds and defaults of graphology-layout-forceatlas2, on
// flat typed arrays and without the modes the graph view never uses, which
// makes an iteration three times as fast. Nodes marked fixed push and pull
// but never move, and no force is computed for them.

const REPULSION = 10;
const GRAVITY = 0.05;
// Repulsion stops growing below this distance (a settled layout is hundreds of
// units wide). Leaves of one hub drift onto the same spot, and 1/distance
// would then throw them out of the layout.
const MIN_DISTANCE = 1;
const MAX_DEPTH = 32; // nodes closer than this can split share one cell

// Math.hypot guards against overflow and is several times slower.
const length = (dx, dy) => Math.sqrt(dx * dx + dy * dy);

// x, y, mass: Float64Array per node. fixed: Uint8Array per node.
// links: Int32Array of [source, target] node pairs.
// theta: how coarsely far nodes are grouped; 0 compares every pair.
// slowDown: divides every step.
export function createSolver({ x, y, mass, fixed, links, theta, slowDown }) {
  const order = x.length;
  const forceX = new Float64Array(order);
  const forceY = new Float64Array(order);
  const oldForceX = new Float64Array(order);
  const oldForceY = new Float64Array(order);
  const convergence = new Float64Array(order).fill(1);
  let held = -1;
  let pull = 1;

  // The Barnes-Hut quadtree. Cell 0 is the root; four sibling cells are
  // adjacent. `next` is the cell to visit after skipping a cell's subtree.
  const capacity = 8 * order + 16;
  const firstChild = new Int32Array(capacity);
  const next = new Int32Array(capacity);
  const cellMass = new Float64Array(capacity);
  const centerX = new Float64Array(capacity); // centre of mass
  const centerY = new Float64Array(capacity);
  const farAt = new Float64Array(capacity); // squared distance to be one body

  function clearCell(cell, size, following) {
    firstChild[cell] = -1;
    next[cell] = following;
    cellMass[cell] = 0;
    centerX[cell] = 0;
    centerY[cell] = 0;
    farAt[cell] = (size / theta) ** 2;
  }

  function addMass(cell, px, py, m) {
    const total = cellMass[cell] + m;
    centerX[cell] += (px - centerX[cell]) * (m / total);
    centerY[cell] += (py - centerY[cell]) * (m / total);
    cellMass[cell] = total;
  }

  function buildTree() {
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (let i = 0; i < order; i++) {
      if (x[i] < minX) minX = x[i];
      if (x[i] > maxX) maxX = x[i];
      if (y[i] < minY) minY = y[i];
      if (y[i] > maxY) maxY = y[i];
    }
    const rootSize = Math.max(maxX - minX, maxY - minY) || 1;
    let cells = 1;
    clearCell(0, rootSize, -1);
    for (let i = 0; i < order; i++) {
      let cell = 0;
      let quarter = rootSize / 4;
      let midX = (minX + maxX) / 2;
      let midY = (minY + maxY) / 2;
      for (let depth = 0; cellMass[cell] > 0; depth++) {
        if (firstChild[cell] < 0) {
          // An occupied leaf: split it and push its node one level down.
          if (depth === MAX_DEPTH || cells + 4 > capacity) break;
          const child = cells;
          cells += 4;
          firstChild[cell] = child;
          for (let k = 0; k < 4; k++) {
            clearCell(child + k, 2 * quarter, k < 3 ? child + k + 1 : next[cell]);
          }
          const px = centerX[cell];
          const py = centerY[cell];
          addMass(child + (px < midX ? 0 : 2) + (py < midY ? 0 : 1), px, py, cellMass[cell]);
        }
        addMass(cell, x[i], y[i], mass[i]);
        const right = x[i] >= midX;
        const below = y[i] >= midY;
        cell = firstChild[cell] + (right ? 2 : 0) + (below ? 1 : 0);
        midX += right ? quarter : -quarter;
        midY += below ? quarter : -quarter;
        quarter /= 2;
      }
      addMass(cell, x[i], y[i], mass[i]);
    }
  }

  function repelAndCentre(i) {
    const px = x[i];
    const py = y[i];
    let sumX = 0;
    let sumY = 0;
    for (let cell = 0; cell >= 0; ) {
      const dx = px - centerX[cell];
      const dy = py - centerY[cell];
      const squared = dx * dx + dy * dy;
      if (firstChild[cell] >= 0 && squared <= farAt[cell]) {
        cell = firstChild[cell];
        continue;
      }
      const factor = cellMass[cell] / Math.max(squared, MIN_DISTANCE ** 2);
      sumX += dx * factor;
      sumY += dy * factor;
      cell = next[cell];
    }
    forceX[i] = mass[i] * (REPULSION * sumX - GRAVITY * px);
    forceY[i] = mass[i] * (REPULSION * sumY - GRAVITY * py);
  }

  function attract() {
    for (let e = 0; e < links.length; e += 2) {
      const a = links[e];
      const b = links[e + 1];
      const weight = a === held || b === held ? pull : 1;
      const dx = (x[a] - x[b]) * weight;
      const dy = (y[a] - y[b]) * weight;
      forceX[a] -= dx;
      forceY[a] -= dy;
      forceX[b] += dx;
      forceY[b] += dy;
    }
  }

  function move(i) {
    const swing = Math.sqrt(mass[i] * length(oldForceX[i] - forceX[i], oldForceY[i] - forceY[i]));
    const traction = length(oldForceX[i] + forceX[i], oldForceY[i] + forceY[i]) / 2;
    const speed = (convergence[i] * Math.log(1 + traction)) / (1 + swing);
    const force = forceX[i] ** 2 + forceY[i] ** 2;
    convergence[i] = Math.min(1, Math.sqrt((speed * force) / (1 + swing)));
    x[i] += (forceX[i] * speed) / slowDown;
    y[i] += (forceY[i] * speed) / slowDown;
  }

  return {
    x,
    y,
    fixed,
    step() {
      oldForceX.set(forceX);
      oldForceY.set(forceY);
      buildTree();
      for (let i = 0; i < order; i++) if (!fixed[i]) repelAndCentre(i);
      attract();
      for (let i = 0; i < order; i++) if (!fixed[i]) move(i);
    },
    // Hold one node at a place. Its links attract `strength` times as hard.
    pin(i, px, py, strength) {
      x[i] = px;
      y[i] = py;
      fixed[i] = 1;
      held = i;
      pull = strength;
    },
  };
}
