// Map lettering. Items come in priority order; a label shows when its box is
// clear of those before it, fades instead of popping, and keeps its side.
const clamp = (value) => Math.min(1, Math.max(0, value));

export function createLabels() {
  const live = new Map();
  let at = -1;
  let shown = new Set();
  let forced = "";
  let animating = false;

  return {
    get animating() { return animating; },
    draw(c, items, { w, h, t, dt, max = 24, paper, ink }) {
      const size = (item) => item.size ?? 12;
      const font = (item) => `${item.weight ?? 400} ${size(item)}px "Barlow Semi Condensed", Barlow, sans-serif`;
      const box = (item, side) => {
        c.font = font(item);
        const tw = (item.tw ??= c.measureText(item.text).width);
        const gap = (item.r ?? 4) + 5;
        const x = side === "r" ? item.x + gap : side === "l" ? item.x - gap - tw : item.x - tw / 2;
        const y = side === "t" ? item.y - gap - 2 : item.y + size(item) * 0.34;
        return { x, y, l: x - 4, r: x + tw + 4, t: y - size(item) * 0.95, b: y + size(item) * 0.35 };
      };
      const forceKey = items.filter((item) => item.force).map((item) => item.key).join(",");
      if (t - at > 0.2 || t < at || forceKey !== forced) {
        at = t;
        forced = forceKey;
        shown = new Set();
        const kept = [];
        const hit = (a) => kept.some((k) => a.l < k.r && k.l < a.r && a.t < k.b && k.t < a.b);
        for (const item of items) {
          if (shown.size >= max) break;
          const was = live.get(item.key);
          const sides = item.top ? ["t"] : was ? [was.side, "r", "l"] : item.x < w / 2 ? ["l", "r"] : ["r", "l"];
          for (const side of sides) {
            const b = box(item, side);
            if (!item.force && (b.l < 4 || b.r > w - 4 || b.t < 4 || b.b > h - 4 || hit(b))) continue;
            kept.push(b, { l: item.x - 6, r: item.x + 6, t: item.y - 6, b: item.y + 6 });
            shown.add(item.key);
            if (was) was.side = side;
            else live.set(item.key, { alpha: 0, side });
            break;
          }
        }
      }

      const byKey = new Map(items.map((item) => [item.key, item]));
      animating = false;
      for (const [key, entry] of live) {
        const item = byKey.get(key);
        const target = shown.has(key) && item ? 1 : 0;
        const before = entry.alpha;
        entry.alpha = clamp(entry.alpha + (target ? dt / 0.35 : -dt / 0.2));
        if (entry.alpha !== before) animating = true;
        if (!item || (entry.alpha === 0 && !shown.has(key))) {
          live.delete(key);
          continue;
        }
        const b = box(item, entry.side);
        c.globalAlpha = entry.alpha * (item.alpha ?? 1);
        c.font = font(item);
        c.lineJoin = "round";
        c.strokeStyle = paper;
        c.lineWidth = 4;
        c.strokeText(item.text, b.x, b.y);
        c.fillStyle = item.color ?? ink;
        c.fillText(item.text, b.x, b.y);
      }
      c.globalAlpha = 1;
    },
  };
}
