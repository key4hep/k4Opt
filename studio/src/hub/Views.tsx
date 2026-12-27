import { follow, isPlain } from "../links";
import { ARRANGEMENTS, type Arrangement, linkToHub } from "./link";

const NAMES = { map: "Map", columns: "Columns", groups: "Groups" };

interface Props {
  /** `null` for the list. */
  at: Arrangement | null;
  linkOf: (view: Arrangement) => string;
  onView: (view: Arrangement | null) => void;
}

/** The ways to look at the Hub: its list, and the arrangements of its map. */
export function Views({ at, linkOf, onView }: Props) {
  return (
    <nav className="views hub-views" aria-label="View" data-over>
      {[null, ...ARRANGEMENTS].map((view) => (
        <a
          key={view}
          href={view === null ? linkToHub({ query: "", kind: "study" }) : linkOf(view)}
          aria-current={view === at ? "page" : undefined}
          onClick={(event) => {
            if (isPlain(event)) follow(event, () => view !== at && onView(view));
          }}
        >
          {view === null ? "List" : NAMES[view]}
        </a>
      ))}
    </nav>
  );
}
