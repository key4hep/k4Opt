// What a problem writes into its geometry besides its parameters, for the page of the Hub and the
// details of the map: in words first, with what DD4hep reads to open.

import type { GeometryDefinition, Settings } from "./geometry";

/** Whether there is anything to say of `geometry` but its file. */
export const isExplained = ({ description, changes, settings }: GeometryDefinition) =>
  description !== null || changes.length > 0 || settings.length > 0;

/** The words are the author's. Whether a setting depends on a parameter is not known: only DD4hep
 * evaluates them. */
export function GeometrySettings({ geometry }: { geometry: GeometryDefinition }) {
  const { description, changes, settings } = geometry;
  return (
    <div className="geometry-said">
      {description !== null && <p>{description}</p>}
      {changes.length > 0 && (
        <div className="geometry-changes">
          <div className="geometry-heads" aria-hidden="true">
            <span>Geometry modification</span>
            <span>Description</span>
          </div>
          {changes.map((change, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the changes of a file never move
            <details className="geometry-settings" key={i}>
              <summary>
                <span className="geometry-change">
                  <b>{change.title}</b>{" "}
                  {change.description !== null && <span>{change.description}</span>}
                </span>
              </summary>
              <Written settings={change.settings} />
            </details>
          ))}
        </div>
      )}
      {settings.length > 0 && (
        <>
          <p>
            These settings are applied to every candidate. Expressions are evaluated by DD4hep using
            the candidate’s geometry.
          </p>
          <details className="geometry-settings">
            <summary>DD4hep settings</summary>
            <Written settings={settings} />
          </details>
        </>
      )}
    </div>
  );
}

const Written = ({ settings }: { settings: Settings }) => (
  <dl>
    {settings.map(([target, value]) => (
      <div key={target}>
        <dt>{target}</dt>
        <dd>{value}</dd>
      </div>
    ))}
  </dl>
);
