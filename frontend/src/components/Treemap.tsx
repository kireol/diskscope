import { useMemo } from "react";
import type { Entry } from "../types/api";
import { formatBytes } from "../utils/format";

interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Placed extends Rect {
  entry: Entry;
}

const ASPECT = 3; // layout width / height

function worst(row: number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  const max = Math.max(...row);
  const min = Math.min(...row);
  const s2 = side * side;
  return Math.max((s2 * max) / (sum * sum), (sum * sum) / (s2 * min));
}

/** Squarified treemap (Bruls et al.) over a normalized area. */
export function squarify(values: number[], rect: Rect): Rect[] {
  const total = values.reduce((a, b) => a + b, 0);
  if (total <= 0 || values.length === 0) return [];
  const scale = (rect.w * rect.h) / total;
  const areas = values.map((v) => v * scale);
  const out: Rect[] = [];
  let r = { ...rect };
  let i = 0;
  while (i < areas.length) {
    const side = Math.min(r.w, r.h);
    const row = [areas[i]!];
    i += 1;
    while (i < areas.length && worst([...row, areas[i]!], side) <= worst(row, side)) {
      row.push(areas[i]!);
      i += 1;
    }
    const sum = row.reduce((a, b) => a + b, 0);
    if (r.w >= r.h) {
      const colW = sum / r.h;
      let y = r.y;
      for (const a of row) {
        const h = a / colW;
        out.push({ x: r.x, y, w: colW, h });
        y += h;
      }
      r = { x: r.x + colW, y: r.y, w: r.w - colW, h: r.h };
    } else {
      const rowH = sum / r.w;
      let x = r.x;
      for (const a of row) {
        const w = a / rowH;
        out.push({ x, y: r.y, w, h: rowH });
        x += w;
      }
      r = { x: r.x, y: r.y + rowH, w: r.w, h: r.h - rowH };
    }
  }
  return out;
}

const PALETTE = ["#1f6feb", "#238636", "#8957e5", "#bf8700", "#1b7c83", "#cf222e", "#6e40c9", "#9e6a03"];

export function Treemap({ items, onOpen }: { items: Entry[]; onOpen: (e: Entry) => void }) {
  const placed = useMemo<Placed[]>(() => {
    const top = items.filter((e) => e.total_size > 0).sort((a, b) => b.total_size - a.total_size).slice(0, 60);
    const rects = squarify(
      top.map((e) => e.total_size),
      { x: 0, y: 0, w: ASPECT, h: 1 },
    );
    return rects.map((r, i) => ({ ...r, entry: top[i]! }));
  }, [items]);

  if (placed.length === 0) return <div className="treemap-empty muted">Nothing to visualize yet</div>;
  return (
    <div className="treemap" role="img" aria-label="Treemap of the largest items in this directory">
      {placed.map((p, i) => {
        const big = p.w * p.h > 0.02;
        return (
          <button
            type="button"
            key={p.entry.id}
            className={`tm-cell tm-${p.entry.type}`}
            style={{
              left: `${(p.x / ASPECT) * 100}%`,
              top: `${p.y * 100}%`,
              width: `${(p.w / ASPECT) * 100}%`,
              height: `${p.h * 100}%`,
              background: p.entry.type === "dir" ? PALETTE[i % PALETTE.length] : "#30363d",
            }}
            title={`${p.entry.name}${p.entry.type === "dir" ? "/" : ""} — ${formatBytes(p.entry.total_size)}`}
            onClick={() => onOpen(p.entry)}
            tabIndex={-1}
          >
            {big && (
              <span className="tm-label">
                {p.entry.name}
                <br />
                <small>{formatBytes(p.entry.total_size)}</small>
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
