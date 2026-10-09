import type { Crumb } from "../types/api";
import { routeHref } from "../utils/route";

export function Breadcrumbs({ rootId, rootName, crumbs }: { rootId: number; rootName: string; crumbs: Crumb[] }) {
  return (
    <nav className="breadcrumbs" aria-label="Path">
      {crumbs.map((c, i) => {
        const label = i === 0 ? rootName : c.name;
        const last = i === crumbs.length - 1;
        return (
          <span key={c.id} className="crumb">
            {i > 0 && <span className="crumb-sep">/</span>}
            {last ? (
              <span aria-current="page">{label}</span>
            ) : (
              <a href={routeHref({ page: "browse", rootId, dirId: i === 0 ? null : c.id, focus: null })}>{label}</a>
            )}
          </span>
        );
      })}
    </nav>
  );
}
