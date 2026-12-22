// Marching squares over a coarse grid, one set of line segments per tone.
// Points carry { x, y, weight, spread }; returns flat segment arrays
// [x1, y1, x2, y2, ...], with every fifth contour level thick.
const GRID = 7;
const STEP = 0.2;

export function contourLines(points, { width, height }) {
  const nx = Math.ceil(width / GRID) + 2;
  const ny = Math.ceil(height / GRID) + 2;
  const field = new Float32Array(nx * ny);
  for (const p of points) {
    const radius = p.spread * 3;
    const q = 1 / (2 * p.spread * p.spread);
    const x0 = Math.max(0, ((p.x - radius) / GRID) | 0);
    const x1 = Math.min(nx - 1, Math.ceil((p.x + radius) / GRID));
    const y0 = Math.max(0, ((p.y - radius) / GRID) | 0);
    const y1 = Math.min(ny - 1, Math.ceil((p.y + radius) / GRID));
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        field[y * nx + x] += p.weight * Math.exp(-((x * GRID - p.x) ** 2 + (y * GRID - p.y) ** 2) * q);
      }
    }
  }

  const thin = [];
  const thick = [];
  for (let y = 0; y < ny - 1; y++) {
    for (let x = 0; x < nx - 1; x++) {
      const i = y * nx + x;
      const a = field[i];
      const b = field[i + 1];
      const d = field[i + nx + 1];
      const e = field[i + nx];
      const lo = Math.min(a, b, d, e);
      const hi = Math.max(a, b, d, e);
      for (let n = Math.max(1, Math.ceil(lo / STEP)); n * STEP < hi; n++) {
        const v = n * STEP;
        const crossings = [];
        const out = n % 5 ? thin : thick;
        if (a < v !== b < v) crossings.push([x + (v - a) / (b - a), y]);
        if (b < v !== d < v) crossings.push([x + 1, y + (v - b) / (d - b)]);
        if (e < v !== d < v) crossings.push([x + (v - e) / (d - e), y + 1]);
        if (a < v !== e < v) crossings.push([x, y + (v - a) / (e - a)]);
        for (let m = 0; m + 1 < crossings.length; m += 2) {
          out.push(
            crossings[m][0] * GRID,
            crossings[m][1] * GRID,
            crossings[m + 1][0] * GRID,
            crossings[m + 1][1] * GRID,
          );
        }
      }
    }
  }
  return { thin, thick };
}
