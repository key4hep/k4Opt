// What a problem writes into its geometry besides its parameters, for the page of the Hub and the
// details of the map: in words first, with what DD4hep reads to open.

/** `settings` are the attributes of the geometry and what is written there. Whether one depends on a
 * parameter is not known: only DD4hep evaluates them. */
export function GeometrySettings({ settings }: { settings: [string, string][] }) {
  return (
    <>
      <p>
        These settings are applied to every candidate. Expressions are evaluated by DD4hep using the
        candidate’s geometry.
      </p>
      <details className="geometry-settings">
        <summary>DD4hep settings</summary>
        <dl>
          {settings.map(([target, value]) => (
            <div key={target}>
              <dt>{target}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}
