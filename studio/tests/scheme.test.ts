import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { SCHEMES } from "../src/hub/scheme";

const css = readFileSync(new URL("../src/styles/schemes.css", import.meta.url)).toString();
const blocks = [...css.matchAll(/^(.*)\[data-scheme="(\w+)"\] \{([^}]*)\}/gm)].map(
  ([, theme, name, body]) => ({
    name,
    isDark: theme !== "",
    colors: new Map(
      [...(body ?? "").matchAll(/--([\w-]+): (.*);/g)].map(([, key, value]) => [key, value]),
    ),
  }),
);

it("has the same colors in every scheme, for both themes", () => {
  for (const isDark of [false, true]) {
    const all = blocks.filter((block) => block.isDark === isDark);
    expect(all.map(({ name }) => name)).toEqual(Object.keys(SCHEMES));
    for (const { name, colors } of all) {
      expect([...colors.keys()], name).toEqual([...(all[0]?.colors.keys() ?? [])]);
      for (const value of colors.values()) expect(value).toMatch(/^#[0-9a-f]{6}$/); // as ink.ts reads it
    }
  }
});
