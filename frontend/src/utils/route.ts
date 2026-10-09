/** Tiny hash router: #/browse/<root>?dir=<id>&focus=<id>, #/search?q=..., #/settings */

export type Route =
  | { page: "home" }
  | { page: "browse"; rootId: number; dirId: number | null; focus: number | null }
  | { page: "search"; q: string; rootId: number | null; cs: boolean | null }
  | { page: "settings"; section: string | null };

function int(v: string | null): number | null {
  if (v === null || v === "") return null;
  const n = Number(v);
  return Number.isInteger(n) && n >= 0 ? n : null;
}

export function parseRoute(hash: string): Route {
  const raw = hash.replace(/^#/, "") || "/";
  const [path = "/", query = ""] = raw.split("?", 2);
  const sp = new URLSearchParams(query);
  const parts = path.split("/").filter(Boolean);
  if (parts[0] === "browse" && parts[1] !== undefined) {
    const rootId = int(parts[1]);
    if (rootId !== null) return { page: "browse", rootId, dirId: int(sp.get("dir")), focus: int(sp.get("focus")) };
  }
  if (parts[0] === "search") {
    const cs = sp.get("cs");
    return {
      page: "search",
      q: sp.get("q") ?? "",
      rootId: int(sp.get("root")),
      cs: cs === null ? null : cs === "1",
    };
  }
  if (parts[0] === "settings") return { page: "settings", section: parts[1] ?? null };
  return { page: "home" };
}

export function routeHref(route: Route): string {
  switch (route.page) {
    case "home":
      return "#/";
    case "browse": {
      const sp = new URLSearchParams();
      if (route.dirId !== null) sp.set("dir", String(route.dirId));
      if (route.focus !== null) sp.set("focus", String(route.focus));
      const q = sp.toString();
      return `#/browse/${route.rootId}${q ? `?${q}` : ""}`;
    }
    case "search": {
      const sp = new URLSearchParams({ q: route.q });
      if (route.rootId !== null) sp.set("root", String(route.rootId));
      if (route.cs !== null) sp.set("cs", route.cs ? "1" : "0");
      return `#/search?${sp.toString()}`;
    }
    case "settings":
      return `#/settings${route.section ? `/${route.section}` : ""}`;
  }
}

export function navigate(route: Route, replace = false): void {
  const href = routeHref(route);
  if (replace) {
    window.history.replaceState(null, "", href);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else {
    window.location.hash = href;
  }
}
