import { exact, parameterText } from "../results/format";
import { givenTo, type Level, wayTo } from "../results/levels";
import { shortName } from "../results/read";
import { Icon } from "./Icon";

interface Props {
  level: Level;
  onGo: (study: string, trial: number | null) => void;
}

/** Which inner study this is: the trials that lead to it from the top, each a way back, and the values
 * it was given, which tell it from the studies beside it. None for a top study. */
export function Breadcrumbs({ level, onGo }: Props) {
  if (level.above === null) return null;
  const way = wayTo(level);
  const { level: parent, trial } = level.above;
  const given = givenTo(level);
  return (
    <nav className="crumbs" aria-label="Levels of the study">
      <button
        type="button"
        className="button small"
        title="Back to the trial these settings were tried for"
        onClick={() => onGo(parent.results.id, trial.number)}
      >
        <Icon name="leave" />
        Back to trial {trial.number}
      </button>
      <ol>
        {way.map(({ results, above }, depth) => {
          const below = way[depth + 1]?.above?.trial;
          const name = above === null ? shortName(results) : "Settings tried";
          if (below === undefined)
            return (
              <li key={results.id}>
                <strong aria-current="page" tabIndex={-1}>
                  {name}
                </strong>
              </li>
            );
          const back = () => onGo(results.id, below.number);
          return [
            <li key={results.id}>
              <button type="button" onClick={back}>
                {name}
              </button>
            </li>,
            <li key={`${results.id} ${below.number}`}>
              <button type="button" onClick={back}>
                Trial {below.number}
              </button>
            </li>,
          ];
        })}
      </ol>
      {given.length > 0 && (
        <p>
          for{" "}
          {given.map((p, index) => (
            <span key={p.name} title={`${p.name} = ${exact(p.held ?? "")}, for every trial here`}>
              {index > 0 && ", "}
              {p.called} <strong>{parameterText(p, p.held ?? "")}</strong>
            </span>
          ))}
        </p>
      )}
    </nav>
  );
}
