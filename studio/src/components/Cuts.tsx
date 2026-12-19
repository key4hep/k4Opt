import { type FormEvent, useEffect, useRef, useState } from "react";
import type { Quantity } from "../figure/draw";
import { type Cut, cutText, EVERYTHING, type Filter, parsed, unitsOf, withCut } from "../filter";
import { count, exact, type Scalar } from "../results/format";
import type { Trial } from "../results/read";
import { Icon } from "./Icon";

interface Props {
  quantities: Quantity[];
  trials: Trial[];
  filter: Filter;
  /** The numbers of the trials it keeps; `null` for all. */
  matching: ReadonlySet<number> | null;
  onChange: (filter: Filter) => void;
}

/** How many trials the reader keeps, by which cuts, and how to make, change and undo one. */
export function Cuts({ quantities, trials, filter, matching, onChange }: Props) {
  const list = useRef<HTMLUListElement>(null);
  const editor = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState({ key: "", time: 0 });
  const [folded, setFolded] = useState(0);
  const [isWhole, setWhole] = useState(false);
  const cuts = quantities.flatMap((quantity) => {
    const cut = filter.cuts.get(quantity.key);
    return cut ? [{ quantity, cut }] : [];
  });

  // one line of cuts, so that the plot keeps its height: those that fall below it are counted, never
  // just out of sight
  // biome-ignore lint/correctness/useExhaustiveDependencies: another cut moves the others
  useEffect(() => {
    const element = list.current;
    if (!element) return;
    const measure = () => {
      const items = [...element.children] as HTMLElement[];
      const top = items[0]?.offsetTop ?? 0;
      setFolded(items.filter((item) => item.offsetTop > top + 4).length);
    };
    const resized = new ResizeObserver(measure);
    resized.observe(element);
    measure();
    return () => resized.disconnect();
  }, [filter.cuts]);

  const edit = (key: string, from: HTMLElement) => {
    const panel = editor.current;
    if (!panel) return;
    setEditing({ key, time: Date.now() }); // its fields start from the cut there is
    const { bottom, left } = from.getBoundingClientRect();
    panel.style.top = `${bottom + 6}px`;
    panel.style.left = `${Math.max(12, Math.min(left, window.innerWidth - 332))}px`;
    panel.showPopover();
  };
  return (
    <div className="cuts" data-whole={isWhole}>
      <p aria-live="polite">
        {matching === null ? (
          `All ${count(trials.length, "trial")}`
        ) : (
          <>
            <strong>{matching.size}</strong> of {count(trials.length, "trial")} match
            {matching.size === 0 && ". Remove or relax a cut."}
          </>
        )}
      </p>
      {cuts.length > 0 && (
        <ul ref={list} aria-label="Cuts">
          {cuts.map(({ quantity, cut }) => {
            const text = cutText(quantity, cut, unitsOf(quantity, trials)[0] ?? null);
            return (
              <li key={quantity.key}>
                <button
                  type="button"
                  title="Change this cut"
                  onClick={(event) => edit(quantity.key, event.currentTarget)}
                >
                  {text}
                </button>
                <button
                  type="button"
                  aria-label={`Remove the cut ${text}`}
                  title="Remove this cut"
                  onClick={() => onChange(withCut(filter, quantity.key, null))}
                >
                  <Icon name="close" />
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {(folded > 0 || isWhole) && (
        <button
          type="button"
          className="button quiet small fold"
          onClick={() => setWhole(!isWhole)}
        >
          {isWhole ? "Fewer" : `+${folded} more`}
        </button>
      )}
      <button
        type="button"
        className="button quiet small"
        onClick={(event) => edit(quantities[0]?.key ?? "", event.currentTarget)}
      >
        <Icon name="add" />
        Cut
      </button>
      {matching !== null && (
        <>
          <button
            type="button"
            className="button quiet small"
            onClick={() => onChange({ ...EVERYTHING, showsExcluded: filter.showsExcluded })}
          >
            Clear
          </button>
          <label className="check">
            <input
              type="checkbox"
              checked={filter.showsExcluded}
              onChange={(event) => onChange({ ...filter, showsExcluded: event.target.checked })}
            />
            Show excluded trials
          </label>
        </>
      )}
      <div ref={editor} popover="auto" className="sheet editor" role="dialog" aria-label="Cut">
        <Editor
          key={editing.time}
          start={editing.key}
          quantities={quantities}
          trials={trials}
          cuts={filter.cuts}
          onCut={(key, cut) => {
            onChange(withCut(filter, key, cut));
            editor.current?.hidePopover();
          }}
        />
      </div>
    </div>
  );
}

/** The cut on one quantity, written: by keyboard and by touch as by mouse, and to any digit. */
function Editor(props: {
  start: string;
  quantities: Quantity[];
  trials: Trial[];
  cuts: Filter["cuts"];
  onCut: (key: string, cut: Cut | null) => void;
}) {
  const { start, quantities, trials, cuts, onCut } = props;
  const [key, setKey] = useState(start);
  const [problem, setProblem] = useState<string | null>(null);
  const quantity = quantities.find((each) => each.key === key);
  if (!quantity) return null;
  const units = unitsOf(quantity, trials);
  const unit = units[0] ?? null;
  const cut = cuts.get(key);
  const choices = quantity.isCategorical ? choicesOf(quantity, trials) : [];

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (quantity.isCategorical) {
      const held = new Set(form.getAll("choice").map((at) => choices[Number(at)] as Scalar));
      onCut(key, held.size === choices.length ? null : { choices: held });
      return;
    }
    const [low, high] = ["low", "high"].map((name) => {
      const text = String(form.get(name) ?? "").trim();
      return text === "" ? null : (parsed(text, unit) ?? Number.NaN);
    }) as [number | null, number | null];
    if (Number.isNaN(low) || Number.isNaN(high))
      setProblem(
        `Write a number, such as ${unit === null ? "0.5, 1.5e8 or 150 M" : "0.5 or 1e3"}.`,
      );
    else if (low !== null && high !== null && low > high)
      setProblem("The lower end is above the upper one.");
    else onCut(key, low === null && high === null ? null : { low, high });
  };
  return (
    <form onSubmit={submit} key={key}>
      <label className="field">
        Keep trials by
        <select
          value={key}
          onChange={(event) => {
            setKey(event.target.value);
            setProblem(null);
          }}
        >
          {quantities.map((each) => (
            <option key={each.key} value={each.key}>
              {each.called}
            </option>
          ))}
        </select>
      </label>
      {units.length > 1 ? (
        <p>It is recorded in several units, which no one range compares.</p>
      ) : quantity.isCategorical ? (
        <fieldset aria-label={quantity.called}>
          {choices.map((choice, at) => (
            <label className="check" key={exact(choice)}>
              <input
                type="checkbox"
                name="choice"
                value={at}
                defaultChecked={!cut || ("choices" in cut && cut.choices.has(choice))}
              />
              {exact(choice)} {unit}
            </label>
          ))}
        </fieldset>
      ) : (
        <div className="range">
          {(["low", "high"] as const).map((end) => (
            <label className="field" key={end}>
              {end === "low" ? "From" : "To"}
              {unit !== null && ` [${unit}]`}
              <input
                name={end}
                type="text"
                autoComplete="off"
                placeholder="any"
                defaultValue={cut && end in cut ? written((cut as never)[end]) : ""}
              />
            </label>
          ))}
        </div>
      )}
      {problem !== null && <p role="alert">{problem}</p>}
      {trials.some((trial) => quantity.uncertainty(trial) !== null) && (
        <p>By the measured value, without its uncertainty.</p>
      )}
      <div className="actions">
        {cut && (
          <button type="button" className="button" onClick={() => onCut(key, null)}>
            Remove
          </button>
        )}
        <button type="submit" className="button primary" disabled={units.length > 1}>
          Apply
        </button>
      </div>
    </form>
  );
}

const written = (end: number | null) => (end === null ? "" : exact(end));

/** The names there are to choose from, in the order of the figure's axis. */
function choicesOf(quantity: Quantity, trials: Trial[]): Scalar[] {
  const values = [...new Set(trials.map(quantity.value))].filter((value) => value !== null);
  if (values.every((value) => typeof value === "number")) values.sort((a, b) => a - b);
  return values;
}
