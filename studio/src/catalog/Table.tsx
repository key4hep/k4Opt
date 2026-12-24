import { Icon } from "../components/Icon";
import { day } from "../results/format";
import { Detector, hrefOf, Why } from "./Card";
import { MiniPlot } from "./MiniPlot";
import { type Indexed, isDescribed, type Sort } from "./search";
import { buildOf, byOf, few, listed, optimized, samplesOf, tuned, varied } from "./words";

/** The columns, and the order a click on the name of one gives. */
const COLUMNS: { name: string; of: string; sort?: Sort }[] = [
  { name: "Results", of: "plot" },
  { name: "Study", of: "title", sort: "name" },
  { name: "Varies", of: "varies" },
  { name: "Optimizes", of: "goals" },
  { name: "Detector", of: "detector" },
  { name: "Samples", of: "samples" },
  { name: "Key4hep", of: "build" },
  { name: "Trials", of: "trials", sort: "trials" },
  { name: "Published", of: "day", sort: "newest" },
];

interface Props {
  studies: Indexed[];
  query: string;
  sort: Sort;
  onSort: (sort: Sort) => void;
}

/** The studies to compare: a row for each, the same in every column. */
export function Table({ studies, query, sort, onSort }: Props) {
  return (
    <table className="study-table">
      <thead>
        <tr>
          {COLUMNS.map(({ name, of, sort: by }) => {
            const way = by === "name" ? "ascending" : "descending";
            return (
              <th
                key={of}
                data-of={of}
                aria-sort={by === undefined ? undefined : by === sort ? way : "none"}
              >
                {by === undefined ? (
                  name
                ) : (
                  <button type="button" onClick={() => onSort(by)}>
                    {name}
                    {by === sort && <Icon name={by === "name" ? "up" : "down"} />}
                  </button>
                )}
              </th>
            );
          })}
        </tr>
      </thead>
      <tbody>
        {studies.map((study) => (
          <Line key={study.entry.id} study={study} query={query} />
        ))}
      </tbody>
    </table>
  );
}

function Line({ study, query }: { study: Indexed; query: string }) {
  const { entry } = study;
  const tunes = tuned(entry);
  return (
    <tr>
      <td data-of="plot">
        <MiniPlot entry={entry} isBare />
      </td>
      <td data-of="title">
        <a href={hrefOf(entry)} data-study={entry.id}>
          {entry.title}
        </a>
        <span>{byOf(entry)}</span>
        {isDescribed(study, query) && (
          <p className="table-about" title={entry.description}>
            {entry.description}
          </p>
        )}
        <Why study={study} query={query} />
      </td>
      <td data-of="varies">
        {few(varied(entry), 2)}
        {tunes.length > 0 && <span>tunes {listed(tunes, 1)}</span>}
      </td>
      <td data-of="goals">
        <Lines of={optimized(entry)} />
      </td>
      <td data-of="detector">
        <Detector entry={entry} />
      </td>
      <td data-of="samples">
        <Lines of={samplesOf(entry)} />
      </td>
      <td data-of="build">{buildOf(entry)}</td>
      <td data-of="trials">{entry.trials.toLocaleString("en-US")}</td>
      <td data-of="day">{day(entry.published)}</td>
    </tr>
  );
}

/** Each of a few below the other, and how many more there are. */
function Lines({ of }: { of: string[] }) {
  const shown = of.length > 4 ? 3 : 4;
  return (
    <>
      {of.slice(0, shown).map((each) => (
        <div key={each}>{each}</div>
      ))}
      {of.length > shown && <span>{of.length - shown} more</span>}
    </>
  );
}
