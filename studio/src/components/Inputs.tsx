import { FIRST, MOST } from "../figure/effects";
import type { Parameter } from "../results/read";
import { useMenu } from "../useMenu";
import { Icon } from "./Icon";

interface Props {
  /** Those there are to choose from. */
  inputs: Parameter[];
  /** Those shown, in their order. */
  shown: Parameter[];
  onChange: (names: string[] | null) => void;
}

/** Which parameters have a panel, and in which order. */
export function Inputs(props: Props) {
  return props.inputs.length < 2 ? null : <Choice {...props} />;
}

function Choice({ inputs, shown, onChange }: Props) {
  const { panel, open } = useMenu();
  const names = shown.map((p) => p.name);
  const others = inputs.filter((p) => !names.includes(p.name));
  const first = inputs.slice(0, FIRST).map((p) => p.name);
  const swap = (at: number) => {
    const next = [...names];
    [next[at - 1], next[at]] = [next[at] as string, next[at - 1] as string];
    onChange(next);
  };
  const row = ({ name, called }: Parameter, at: number | null) => (
    <div className="input" key={name}>
      <label className="check">
        <input
          type="checkbox"
          checked={at !== null}
          disabled={at === null ? names.length >= MOST : names.length === 1}
          onChange={() =>
            onChange(at === null ? [...names, name] : names.filter((n) => n !== name))
          }
        />
        {called}
      </label>
      {at !== null && at > 0 && (
        <button
          type="button"
          className="button square quiet"
          aria-label={`Move ${called} up`}
          title="Move up"
          onClick={() => swap(at)}
        >
          <Icon name="up" />
        </button>
      )}
    </div>
  );
  return (
    <>
      <button
        type="button"
        className="button quiet small choose-axes"
        title="Choose the parameters"
        onClick={(event) => open(event.currentTarget)}
      >
        Parameters{" "}
        <span>
          {shown.length < inputs.length ? `${shown.length} of ${inputs.length}` : shown.length}
        </span>
        <Icon name="down" />
      </button>
      <div
        ref={panel}
        popover="auto"
        className="sheet editor"
        role="dialog"
        aria-label="Parameters"
      >
        <fieldset className="choices">
          <legend>
            {inputs.length > MOST ? `Parameters, at most ${MOST} at a time` : "Parameters"}
          </legend>
          {shown.map(row)}
          {others.map((parameter) => row(parameter, null))}
        </fieldset>
        {names.join("\n") !== first.join("\n") && (
          <button type="button" className="button" onClick={() => onChange(null)}>
            Back to the first ones
          </button>
        )}
      </div>
    </>
  );
}
