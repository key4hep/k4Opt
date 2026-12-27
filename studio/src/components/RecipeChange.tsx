import type { Change, Comparison } from "../hub/compare";
import { useMenu } from "../useMenu";
import { Icon } from "./Icon";

const VERDICTS = {
  same: "Same files as this run",
  different: "Different from this run",
  unknown: "Cannot tell if it changed",
};
const CHANGES: [Change, string][] = [
  ["modified", "Modified since"],
  ["moved", "Moved, same content"],
  ["added", "Added since"],
  ["removed", "No longer used"],
  ["unknown", "Cannot be compared"],
  ["same", "Same"],
];
/** How many files of a group are named. */
const MOST = 12;

/** Whether the recipe in k4OptHub is still the one of the run shown, with the files that say so. */
export function RecipeChange({ comparison }: { comparison: Comparison }) {
  const { verdict, files, repository, revision } = comparison;
  const { panel, open } = useMenu();
  return (
    <>
      <button
        type="button"
        className="recipe change"
        aria-haspopup="dialog"
        onClick={(event) => open(event.currentTarget)}
      >
        {VERDICTS[verdict]}
        <Icon name="down" />
      </button>
      <div
        ref={panel}
        popover="auto"
        className="sheet menu changes"
        role="dialog"
        aria-label={VERDICTS[verdict]}
      >
        <p>
          The files of this run, compared with k4OptHub at <code>{revision.slice(0, 7)}</code>. The
          software and the detector can differ as well.
        </p>
        {CHANGES.map(([change, title]) => {
          const those = files.filter((file) => file.change === change);
          if (those.length === 0) return null;
          return (
            <section key={change}>
              <h2>
                {title} <span>{those.length}</span>
              </h2>
              <ul>
                {those.slice(0, MOST).map(({ name, isThere }) => (
                  <li key={name}>
                    {isThere ? (
                      <a
                        href={`${repository}/blob/${revision}/${name}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {name}
                      </a>
                    ) : (
                      name
                    )}
                  </li>
                ))}
                {those.length > MOST && <li>and {those.length - MOST} more</li>}
              </ul>
            </section>
          );
        })}
      </div>
    </>
  );
}
