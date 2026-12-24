import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import type { Entry } from "./entry";
import { type Asked, FACETS, type Indexed, shownAs } from "./search";
import { type Offered, suggest, valuesOf } from "./suggest";
import { toneOf } from "./words";

interface Props {
  studies: Indexed[];
  asked: Asked;
  onAsk: (asked: Asked) => void;
  onOpen: (entry: Entry) => void;
  /** A study is about to be opened, as far as one can tell. */
  onNear: () => void;
}

type Option = { key: string; kind: string } & ({ value: Offered } | { study: Indexed });

/** The field the studies are searched with, and below it what the search may go on with: a value to
 * filter by, or a study to open. */
export function SearchField({ studies, asked, onAsk, onOpen, onNear }: Props) {
  const { query, chosen } = asked;
  const field = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const [isOpen, setOpen] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const values = useMemo(() => valuesOf(studies), [studies]);
  const options = useMemo((): Option[] => {
    if (!isOpen) return [];
    const { offered, titled } = suggest(studies, values, query, chosen);
    return [
      ...offered.map((value) => ({
        key: `${value.facet} ${value.value}`,
        kind: FACETS[value.facet].called,
        value,
      })),
      ...titled.map((study) => ({ key: study.entry.id, kind: "Study", study })),
    ];
  }, [isOpen, studies, values, query, chosen]);
  const at = options.findIndex(({ key }) => key === active);
  const isShown = options.length > 0;

  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target instanceof Element && event.target.closest("input, select, textarea"))
        return;
      event.preventDefault();
      field.current?.focus();
      field.current?.select();
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, []);

  const close = () => {
    setOpen(false);
    setActive(null);
  };
  const take = (option: Option) => {
    close();
    if ("study" in option) return onOpen(option.study.entry);
    const { facet, value, rest } = option.value;
    onAsk({
      ...asked,
      query: rest,
      chosen: { ...chosen, [facet]: [...(chosen[facet] ?? []), value] },
    });
  };
  const move = (step: 1 | -1) => {
    if (!isOpen) return setOpen(true);
    const from = at === -1 && step === -1 ? options.length : at;
    // past either end the field itself has its turn
    const next = options[from + step] ?? null;
    setActive(next?.key ?? null);
    if (next) list.current?.children[from + step]?.scrollIntoView({ block: "nearest" });
  };
  const press = (event: React.KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      move(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Enter") {
      const option = options[at];
      if (option) take(option);
      else close();
    } else if (event.key === "Escape") {
      event.preventDefault(); // some browsers clear the field themselves
      if (isShown) close();
      else if (query !== "") onAsk({ ...asked, query: "" });
      else field.current?.blur();
      if (!isShown) close();
    }
  };
  return (
    <div className="search">
      <label>
        <Icon name="search" />
        <span className="hidden">Search the studies</span>
        <input
          ref={field}
          type="search"
          className="shown"
          value={query}
          placeholder="Search detector, sample, evaluator, author …"
          autoComplete="off"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={isShown}
          aria-controls={id}
          aria-activedescendant={at === -1 ? undefined : `${id} ${at}`}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onBlur={close}
          onChange={(event) => {
            setOpen(true);
            setActive(null);
            onAsk({ ...asked, query: event.target.value });
          }}
          onKeyDown={press}
        />
        <kbd title="Press / to search">/</kbd>
      </label>
      <div
        ref={list}
        id={id}
        className="sheet suggestions"
        role="listbox"
        aria-label="Suggestions"
        hidden={!isShown}
        onPointerDown={(event) => event.preventDefault()} // the field keeps the keyboard
        onMouseDown={(event) => event.preventDefault()}
        onPointerOver={onNear}
      >
        {options.map((option, i) => (
          // biome-ignore lint/a11y/useKeyWithClickEvents: the field takes the keys
          <div
            key={option.key}
            id={`${id} ${i}`}
            role="option"
            tabIndex={-1}
            aria-selected={i === at}
            data-first={option.kind !== options[i - 1]?.kind}
            onClick={() => take(option)}
            onPointerMove={() => i !== at && setActive(option.key)}
          >
            <Shown option={option} />
          </div>
        ))}
      </div>
    </div>
  );
}

function Shown({ option }: { option: Option }) {
  if ("study" in option) {
    const { title, detector } = option.study.entry;
    return (
      <>
        <span className="kind">{option.kind}</span>
        <span>{title}</span>
        <span className="n on">{detector.model}</span>
      </>
    );
  }
  const { value } = option;
  return (
    <>
      <span className="kind">{option.kind}</span>
      {value.facet === "detector" ? (
        <span>
          <span className="detector" data-tone={toneOf(value.concept)}>
            {value.value}
          </span>
        </span>
      ) : (
        <span>{shownAs(value.facet, value.value)}</span>
      )}
      <span className="n">
        {value.n}
        <span className="hidden"> {value.n === 1 ? "study" : "studies"}</span>
      </span>
    </>
  );
}
