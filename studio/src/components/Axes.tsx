import type { Quantity } from "../figure/draw";
import { axesOf, inOrder } from "../figure/parallel";
import { useMenu } from "../useMenu";
import { Icon } from "./Icon";

interface Props {
  quantities: Quantity[];
  axes: string[];
  onChange: (axes: string[]) => void;
}

/** Which axes the lines run through. */
export function Axes({ quantities, axes, onChange }: Props) {
  const { panel, open } = useMenu();
  const held = new Set(axes);
  const all = quantities.filter((quantity) => quantity.varies).length;
  const first = axesOf(quantities);
  const isFirst = first.length === axes.length && first.every((key) => held.has(key));
  const groups = [
    ["Objectives", (q: Quantity) => q.kind === "objective"],
    ["Measured", (q: Quantity) => q.kind === "measured"],
    ["Parameters", (q: Quantity) => q.kind === "parameter" && q.varies],
    ["The same for every trial", (q: Quantity) => q.kind === "parameter" && !q.varies],
    ["Order", (q: Quantity) => q.kind === "trial"],
  ] as const;
  return (
    <>
      <button
        type="button"
        className="button quiet small choose-axes"
        title="Choose the axes"
        onClick={(event) => open(event.currentTarget)}
      >
        Axes <span>{axes.length < all ? `${axes.length} of ${all}` : axes.length}</span>
        <Icon name="down" />
      </button>
      <div ref={panel} popover="auto" className="sheet editor" role="dialog" aria-label="Axes">
        {groups.map(([name, is]) => {
          const found = quantities.filter(is);
          return (
            found.length > 0 && (
              <fieldset key={name} className="choices">
                <legend>{name}</legend>
                {found.map(({ key, apart }) => (
                  <label className="check" key={key}>
                    <input
                      type="checkbox"
                      checked={held.has(key)}
                      disabled={held.has(key) && held.size <= 2} // a line needs two
                      onChange={(event) => {
                        const next = new Set(held);
                        if (event.target.checked) next.add(key);
                        else next.delete(key);
                        onChange(inOrder(quantities, next));
                      }}
                    />
                    {apart}
                  </label>
                ))}
              </fieldset>
            )
          );
        })}
        {!isFirst && (
          <button type="button" className="button" onClick={() => onChange(first)}>
            Back to the first ones
          </button>
        )}
      </div>
    </>
  );
}
