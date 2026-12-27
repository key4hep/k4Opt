import { useMenu } from "../../useMenu";
import { ORDER } from "../link";
import { KindMark } from "../parts";
import { SCHEMES, type Scheme } from "../scheme";

interface Props {
  scheme: Scheme;
  onScheme: (scheme: Scheme) => void;
}

/** Chooses the colors of the Hub; each is shown by the marks of the kinds in it. */
export function Colors({ scheme, onScheme }: Props) {
  const { panel, open } = useMenu();
  return (
    <>
      <button
        type="button"
        aria-haspopup="dialog"
        onClick={(event) => {
          open(event.currentTarget);
          // the keyboard goes on within, and Escape leads back to the button
          panel.current?.querySelector<HTMLElement>(":checked")?.focus({ preventScroll: true });
        }}
      >
        Colors
      </button>
      <div
        ref={panel}
        popover="auto"
        className="sheet editor atlas-colors"
        role="dialog"
        aria-label="Colors"
      >
        <fieldset>
          <legend className="hidden">Colors of the Hub</legend>
          {(Object.keys(SCHEMES) as Scheme[]).map((each) => (
            <label key={each} data-scheme={each}>
              <input
                type="radio"
                name="colors"
                className="hidden"
                checked={each === scheme}
                onChange={() => onScheme(each)}
              />
              <span>
                {ORDER.map((kind) => (
                  <KindMark key={kind} kind={kind} />
                ))}
              </span>
              {SCHEMES[each]}
            </label>
          ))}
        </fieldset>
      </div>
    </>
  );
}
