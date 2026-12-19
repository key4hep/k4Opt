import { useEffect, useRef, useState } from "react";
import type { Theme, View } from "../figure/figure";
import { Plot, type PlotActions } from "../figure/Plot";
import type { TrialRef } from "../results/read";
import { Icon } from "./Icon";

interface Props {
  views: View[];
  /** Which opening of which result these views belong to. */
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  onHover: (ref: TrialRef | null) => void;
}

/** The figures of a study, one at a time, with the controls of the plot. */
export function FigurePanel({ views, opening, theme, ...shared }: Props) {
  const panel = useRef<HTMLElement>(null);
  const [shown, setShown] = useState(0);
  const [dragmode, setDragmode] = useState<"zoom" | "pan">("zoom");
  const [actions, setActions] = useState<PlotActions | null>(null);
  const [full, setFull] = useState(false);

  useEffect(() => {
    const changed = () => setFull(document.fullscreenElement !== null);
    document.addEventListener("fullscreenchange", changed);
    return () => document.removeEventListener("fullscreenchange", changed);
  }, []);

  const view = views[shown];
  if (view === undefined) return null;
  const toggle = () => void (full ? document.exitFullscreen() : panel.current?.requestFullscreen());
  return (
    <section className="figure" aria-label="Figure" ref={panel}>
      <div className="toolbar">
        <fieldset className="views">
          <legend className="hidden">View</legend>
          {views.map((each, index) => (
            <label key={each.title}>
              <input
                type="radio"
                name="view"
                checked={index === shown}
                onChange={() => setShown(index)}
              />
              <span>{each.title}</span>
            </label>
          ))}
        </fieldset>
        <div className="tools">
          {(["zoom", "pan"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              className="button square quiet"
              aria-pressed={dragmode === mode}
              aria-label={mode === "zoom" ? "Drag to zoom" : "Drag to pan"}
              title={mode === "zoom" ? "Drag to zoom" : "Drag to pan"}
              onClick={() => setDragmode(mode)}
            >
              <Icon name={mode} />
            </button>
          ))}
          <Tool name="reset" label="Reset the axes" onClick={() => actions?.reset()} />
          <Tool
            name="download"
            label="Download as PNG"
            onClick={() => actions?.download(`k4opt ${view.title}`.replaceAll(/\W+/g, "-"))}
          />
          <Tool
            name={full ? "shrink" : "expand"}
            label={full ? "Leave full screen" : "Full screen"}
            onClick={toggle}
          />
        </div>
      </div>
      <Plot
        {...shared}
        figure={view[theme]}
        theme={theme}
        revision={`${opening}/${shown}`}
        dragmode={dragmode}
        label={`${view.title}. Every trial is also in the table.`}
        onReady={setActions}
      />
    </section>
  );
}

function Tool(props: {
  name: Parameters<typeof Icon>[0]["name"];
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="button square quiet"
      aria-label={props.label}
      title={props.label}
      onClick={props.onClick}
    >
      <Icon name={props.name} />
    </button>
  );
}

const DRAW = `import json
from k4opt.optimization import StudyResults
from k4opt.visualization import trials_figure

study = StudyResults.from_dict(json.load(open("result.json")))  # checks it
trials_figure(study).show()`;

/** Said in place of the figures of a result that comes without any. */
export function NoFigure() {
  const [copied, setCopied] = useState(false);
  return (
    <section className="no-figure" aria-label="Figure">
      <p>
        <strong>This file holds no figure.</strong> k4Opt draws the figures of a study in Python;
        these lines also check the file:
      </p>
      <pre>{DRAW}</pre>
      <button
        type="button"
        className="button"
        onClick={() => void navigator.clipboard.writeText(DRAW).then(() => setCopied(true))}
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </section>
  );
}
