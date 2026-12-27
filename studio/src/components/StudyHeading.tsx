import { useState } from "react";
import { Detector, hrefOf } from "../catalog/Card";
import type { Entry } from "../catalog/entry";
import { find, type Indexed } from "../catalog/search";
import type { Comparison } from "../hub/compare";
import { follow, isPlain } from "../links";
import { count, day } from "../results/format";
import { useMenu } from "../useMenu";
import { Icon } from "./Icon";
import { RecipeChange } from "./RecipeChange";

/** How many studies the menu lists at most: the search finds the others. */
const MOST = 8;

interface Props {
  title: string;
  studies: Indexed[];
  /** The id of the study shown. */
  current: string;
  onChoose: (entry: Entry) => void;
  /** The address of the list of studies as the reader left it, and how to go there. */
  list: string;
  onList: () => void;
  /** The address of what k4OptHub holds of the study, if it does, and how to go there. */
  recipe: string | null;
  onRecipe: (search: string) => void;
  /** How its files compare with those of the run shown, once it is known. */
  comparison: Comparison | null;
}

/** The name of the study shown, after the way back to the list; it opens a search for another one. */
export function StudyHeading(props: Props) {
  const { title, studies, current, onChoose, list, onList, recipe, onRecipe, comparison } = props;
  const { panel, open } = useMenu();
  const [isOpen, setOpen] = useState(false);
  return (
    <>
      <nav className="path" aria-label="Where this is">
        <a href={list || "./"} onClick={(event) => isPlain(event) && follow(event, onList)}>
          Studies
        </a>
        <span aria-hidden="true">/</span>
      </nav>
      <h1>
        <button
          type="button"
          className="chooser"
          aria-expanded={isOpen}
          onClick={(event) => {
            open(event.currentTarget);
            // now, so that the field in it is there for the first key
            setOpen(panel.current?.matches(":popover-open") ?? false);
          }}
          title="Find another study"
        >
          <span>{title}</span>
          <Icon name="down" />
        </button>
      </h1>
      {recipe !== null && (
        <a
          className="recipe"
          href={recipe}
          title="What k4OptHub holds for the same problem, by its name."
          onClick={(event) => isPlain(event) && follow(event, () => onRecipe(recipe))}
        >
          Recipe in k4OptHub
        </a>
      )}
      {recipe !== null && comparison !== null && <RecipeChange comparison={comparison} />}
      <div
        ref={panel}
        popover="auto"
        className="sheet menu"
        role="dialog"
        aria-label="Find another study"
        onToggle={(event) => event.newState === "closed" && setOpen(false)}
      >
        {isOpen && (
          <Found
            studies={studies}
            current={current}
            onChoose={(entry) => {
              panel.current?.hidePopover();
              onChoose(entry);
            }}
          />
        )}
      </div>
    </>
  );
}

function Found({ studies, current, onChoose }: Pick<Props, "studies" | "current" | "onChoose">) {
  const [query, setQuery] = useState("");
  const { found } = find(studies, query, {}, query.trim() === "" ? "newest" : "best");
  const [first] = found;
  return (
    <>
      <input
        // biome-ignore lint/a11y/noAutofocus: the menu is opened to type in it
        autoFocus
        type="search"
        className="narrow shown"
        placeholder="Find another study"
        aria-label="Find another study"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && first && query.trim() !== "") onChoose(first.entry);
        }}
      />
      <ul className="studies">
        {found.slice(0, MOST).map(({ entry }) => (
          <li key={entry.id}>
            <a
              href={hrefOf(entry)}
              aria-current={entry.id === current}
              onClick={(event) => isPlain(event) && follow(event, () => onChoose(entry))}
            >
              <strong>{entry.title}</strong>
              <span>
                <Detector entry={entry} /> {count(entry.trials, "trial")} · {day(entry.published)}
              </span>
            </a>
          </li>
        ))}
      </ul>
      {found.length === 0 && <p className="none">No study matches</p>}
    </>
  );
}
