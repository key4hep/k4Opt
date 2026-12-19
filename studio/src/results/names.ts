// What parameters, samples, objectives and constraints are called: the rules of
// k4opt/problem/names.py, which tests/expected.json checks these against. Change both together.

/** For each key, the first of its options no other key is called by: keys called alike each take
 * their next option, until none are. */
export function distinct(options: Map<string, string[]>): Map<string, string> {
  const level = new Map([...options.keys()].map((key) => [key, 0]));
  for (;;) {
    const called = new Map<string, string>();
    const alike = new Map<string, number>();
    for (const [key, choices] of options) {
      const name = choices[level.get(key) ?? 0] ?? key;
      called.set(key, name);
      alike.set(name, (alike.get(name) ?? 0) + 1);
    }
    const clash = [...options].filter(
      ([key, choices]) =>
        (alike.get(called.get(key) ?? "") ?? 0) > 1 && (level.get(key) ?? 0) < choices.length - 1,
    );
    if (clash.length === 0) return called;
    for (const [key] of clash) level.set(key, (level.get(key) ?? 0) + 1);
  }
}

/** What parameters or samples may be called: the title, then the title and the name. */
export function titled(items: { name: string; title: string | null }[]): Map<string, string> {
  return distinct(
    new Map(items.map((i) => [i.name, i.title ? [i.title, `${i.title} (${i.name})`] : [i.name]])),
  );
}

export interface Measured {
  label: string;
  metric: string;
  title: string | null;
  sample: string | null;
}

/** What objectives or constraints may be called: the title or metric, then with the sample, then
 * the whole label. */
export function measured(items: Measured[], samples: Map<string, string>): Map<string, string> {
  const options = new Map<string, string[]>();
  for (const { label, metric, title, sample } of items) {
    if (options.has(label)) continue;
    const called = title ?? metric;
    const on = sample === null ? [] : [`${called} · ${samples.get(sample) ?? sample}`];
    options.set(label, [...new Set([called, ...on, label])]);
  }
  return distinct(options);
}
