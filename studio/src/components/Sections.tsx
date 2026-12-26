import { follow, isPlain } from "../links";

export type Section = "results" | "hub";

export interface Sections {
  /** The one shown, if it is one of them. */
  current?: Section;
  /** The address of each, as the reader left it. */
  results: string;
  hub: string;
  /** Go there without loading the page anew. */
  onGo?: (to: Section) => void;
  /** Go to all published studies. */
  onHome?: () => void;
}

const CALLED: Record<Section, string> = { results: "Results", hub: "Hub" };

/** The parts of Studio, in its header: the published results, and what k4OptHub offers to reuse. */
export function SectionLinks({ sections }: { sections: Sections }) {
  const { current, onGo } = sections;
  return (
    <nav className="sections" aria-label="Studio">
      {(["results", "hub"] as const).map((each) => (
        <a
          key={each}
          href={sections[each] || "./"}
          aria-current={each === current ? "page" : undefined}
          onClick={(event) => {
            if (onGo && isPlain(event)) follow(event, () => onGo(each));
          }}
        >
          {CALLED[each]}
        </a>
      ))}
    </nav>
  );
}
