import { describe, expect, it } from "vitest";
import { squarify } from "../components/Treemap";
import { formatBytes, formatCount, formatDate, formatIn, percent } from "../utils/format";
import { parseRoute, routeHref } from "../utils/route";

describe("format", () => {
  it("formats binary sizes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1023)).toBe("1023 B");
    expect(formatBytes(1024)).toBe("1.00 KiB");
    expect(formatBytes(14.2 * 2 ** 30)).toBe("14.2 GiB");
    expect(formatBytes(1.82 * 2 ** 40)).toBe("1.82 TiB");
    expect(formatBytes(null)).toBe("--");
  });
  it("formats counts and percent", () => {
    expect(formatCount(1284)).toBe("1,284");
    expect(percent(1, 4)).toBe(25);
    expect(percent(1, 0)).toBe(0);
  });
  it("formats countdowns", () => {
    const now = 1_000_000;
    expect(formatIn(null, now)).toBe("--");
    expect(formatIn(now + 30, now)).toBe("any moment");
    expect(formatIn(now + 35 * 60 - 10, now)).toBe("in 35 min");
    expect(formatIn(now + 3600, now)).toBe("in 1 h");
    expect(formatIn(now + 5400, now)).toBe("in 1 h 30 min");
    expect(formatIn(now + 3 * 86400, now)).toBe("in 3 d");
  });
  it("formats dates ls-style", () => {
    const now = new Date(2026, 8, 21, 12, 0).getTime();
    expect(formatDate(new Date(2026, 8, 20, 14, 3).getTime(), now)).toBe("Sep 20 14:03");
    expect(formatDate(new Date(2024, 0, 5).getTime(), now)).toBe("Jan  5  2024");
    expect(formatDate(null)).toBe("--");
  });
});

describe("routes", () => {
  it("round-trips", () => {
    const routes = [
      { page: "browse", rootId: 3, dirId: 17, focus: 99 },
      { page: "browse", rootId: 1, dirId: null, focus: null },
      { page: "search", q: "a b", rootId: null, cs: true },
      { page: "settings", section: null },
    ] as const;
    for (const r of routes) expect(parseRoute(routeHref(r))).toEqual(r);
  });
  it("rejects junk", () => {
    expect(parseRoute("#/browse/abc")).toEqual({ page: "home" });
    expect(parseRoute("#/browse/1?dir=-5").page).toBe("browse");
    expect((parseRoute("#/browse/1?dir=-5") as { dirId: number | null }).dirId).toBeNull();
  });
});

describe("treemap", () => {
  it("fills the area proportionally", () => {
    const rects = squarify([6, 6, 4, 3, 2, 2, 1], { x: 0, y: 0, w: 6, h: 4 });
    expect(rects).toHaveLength(7);
    const area = rects.reduce((a, r) => a + r.w * r.h, 0);
    expect(area).toBeCloseTo(24);
    expect(rects[0]!.w * rects[0]!.h).toBeCloseTo(6);
  });
});
