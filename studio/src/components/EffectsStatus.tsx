import { type Asked, explained, STATUS, statusOf } from "../figure/effectsText";
import type { Status } from "../results/effects";
import type { Fact } from "../results/read";
import { useMenu } from "../useMenu";
import { Copy } from "./Copy";
import { Icon } from "./Icon";

/** What the averages are, and how far to trust them: in two words, and in a few facts once it is opened. */
export function EffectsStatus(asked: Asked) {
  const status = statusOf(asked);
  return status === null ? (
    <span className="effect-status" role="status">
      Loading the averages…
    </span>
  ) : (
    <Known {...asked} status={status} />
  );
}

function Known({ status, ...asked }: Asked & { status: Status }) {
  const { panel, open } = useMenu();
  const { averages } = asked;
  const { mark, name } = STATUS[status];
  const made = averages.state === "there" ? averages.effects : null;
  const { summary, facts, caution } = explained(asked);
  const isModel = status === "predicted" || status === "limited";
  const model = isModel ? made?.settings.find((fact) => fact.name === "model") : undefined;
  return (
    <>
      <button
        type="button"
        className="button quiet small effect-status"
        data-status={status}
        title="How far to trust these averages"
        onClick={(event) => open(event.currentTarget)}
      >
        <b aria-hidden="true">{mark}</b>
        {name}
        <Icon name="down" />
      </button>
      {averages.state === "there" && averages.newer !== null && (
        <a
          className="button quiet small"
          href={averages.newer}
          title="This link shows earlier averages. Open the latest ones."
        >
          Newer averages
        </a>
      )}
      <div
        ref={panel}
        popover="auto"
        className="sheet editor explained"
        role="dialog"
        aria-label={name}
      >
        <h2>
          <b aria-hidden="true">{mark}</b> {name}
        </h2>
        <p>{summary}</p>
        {facts.length > 0 && (
          <dl>
            {facts.map((fact) => (
              <div key={fact.name}>
                <dt>{fact.name}</dt>
                <dd>
                  {fact.value}
                  {fact.hint && <small>{fact.hint}</small>}
                </dd>
              </div>
            ))}
          </dl>
        )}
        {caution && <p>{caution}</p>}
        {asked.effect && made && (
          <details>
            <summary>{model ? "Model and software" : "Software"}</summary>
            <dl>
              {model && <Row {...model} />}
              {made.madeWith.map((fact) => (
                <Row key={fact.name} {...fact} />
              ))}
            </dl>
          </details>
        )}
      </div>
    </>
  );
}

function Row({ name, value, digest }: Fact) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>
        {value}
        {digest !== undefined && <Copy name={`digest of ${name}`} text={digest} />}
      </dd>
    </div>
  );
}
