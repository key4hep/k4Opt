import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { nameTone, rgb } from "../src/hub/atlas/ink";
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

it("has names of detectors that can be read in the light theme", () => {
  const light = (color: string) => {
    const [r, g, b] = rgb(color).map((each) =>
      each / 255 <= 0.04045 ? each / 255 / 12.92 : ((each / 255 + 0.055) / 1.055) ** 2.4,
    ) as [number, number, number];
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  for (const { name, colors } of blocks.filter((block) => !block.isDark))
    for (const [key, tone] of colors) {
      if (!key?.startsWith("tone-")) continue;
      const contrast =
        (light(colors.get("bg") ?? "") + 0.05) / (light(nameTone(tone ?? "")) + 0.05);
      expect(contrast, `${name} ${key}`).toBeGreaterThan(4.5);
    }
});
