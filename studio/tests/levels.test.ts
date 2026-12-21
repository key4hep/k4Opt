import { describe, expect, it } from "vitest";
import { quantitiesOf } from "../src/figure/draw";
import { hasLines } from "../src/figure/parallel";
import {
  firstOf,
  givenTo,
  introOf,
  type Level,
  levelsOf,
  nameOf,
  placeOf,
  roleOf,
  tuning,
  wayTo,
} from "../src/results/levels";
import { readResults, type Trial, trialOf } from "../src/results/read";
import nested from "./fixtures/nested.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;
const read = (change: (data: Any) => void = () => {}) => {
  const data = structuredClone(nested) as Any;
  change(data);
  return levelsOf(readResults(data));
};
/** The study that the trials `path` lead to. */
const at = (levels: ReadonlyMap<string, Level>, ...path: number[]): Level => {
  const found = [...levels.values()].find((l) => l.results.scope.path.join() === path.join());
  if (!found) throw new Error(`no study at ${path}`);
  return found;
};
const trialAt = ({ results }: Level, number: number) =>
  trialOf(results, [results.id, number]) as Trial;

/** A trial of which an interruption left no result. */
const interrupted = {
  status: "running",
  outcome: "running",
  pareto: false,
  assessment: null,
  elapsed_seconds: null,
  message: null,
  tasks: {},
  record: null,
};

describe("the studies of a file", () => {
  const levels = read();

  it("are found by their ids, the trials 0 of each apart", () => {
    expect(levels.size).toBe(1 + 3 + 6);
    const value = (...path: number[]) => {
      const { results } = at(levels, ...path);
      const [objective] = trialAt(at(levels, ...path), 0).objectives.values();
      expect(levels.get(results.id)?.results).toBe(results);
      return objective?.value;
    };
    expect([value(), value(0), value(1), value(0, 0), value(0, 1), value(1, 0)]).toEqual([
      33, 36, 22, 43, 27, 22,
    ]);
  });

  it("know the way back, whatever the order of their trials", () => {
    const shuffled = read((data) => data.trials.reverse());
    const level = at(shuffled, 1, 0);
    expect(wayTo(level).map((l) => l.above?.trial.number)).toEqual([undefined, 1, 0]);
    expect(wayTo(level)[0]?.results.id).toBe(nested.study.id);
    expect(nameOf(level)).toBe("the tuning of trial 1 › 0");
  });

  it("are told apart by the values the levels above gave them", () => {
    const given = (...path: number[]) => givenTo(at(levels, ...path)).map((p) => [p.name, p.held]);
    expect(given()).toEqual([]);
    expect(given(0)).toEqual([["radius", 200]]);
    expect(given(1, 0)).toEqual([
      ["radius", 300],
      ["threshold", 0.5],
    ]);
    expect(placeOf(at(levels))).toBeNull();
    expect(placeOf(at(levels, 1, 0))).toBe(
      "Settings tried for trial 1 › 0 of nested: Barrel radius 300 mm, Hit threshold 0.5",
    );
  });

  it("do not take a value the whole study holds for one that tells them apart", () => {
    const level = at(
      read((data) => {
        const hold = (study: Any) => {
          study.study.problem.definition.parameters.field = { type: "continuous", unit: "T" };
          study.study.scope.fixed.field = 2;
          for (const { inner } of study.trials) if (inner) hold(inner);
        };
        hold(data);
      }),
      1,
    );
    expect(givenTo(level).map((p) => p.name)).toEqual(["radius"]);
  });

  it("have their own axes, too few for lines at the last level", () => {
    const keys = (...path: number[]) => quantitiesOf(at(levels, ...path).results);
    expect(keys().filter((q) => q.kind === "objective")).toHaveLength(2);
    expect(keys(0).filter((q) => q.kind === "objective")).toHaveLength(1);
    expect([hasLines(keys()), hasLines(keys(0)), hasLines(keys(0, 0))]).toEqual([
      true,
      true,
      false,
    ]);
  });

  it("may be opened from the file of an inner one alone, as a top study", () => {
    const inner = levelsOf(readResults(nested.trials[1]?.inner));
    const [top] = inner.values();
    expect(inner.size).toBe(3);
    expect([top?.above, top && givenTo(top)]).toEqual([null, []]);
  });
});

describe("what is said of a study to a reader who knows nothing of its levels", () => {
  it("names what was tried for each trial, as its record calls it", () => {
    const levels = read();
    expect(introOf(at(levels))).toBe(
      "For each trial, several settings of Cluster size and Hit threshold were tried, and the best is used.",
    );
    expect([introOf(at(levels, 0)), introOf(at(levels, 0, 0))]).toEqual([null, null]);
  });
  it("lists a few parameters, counts many, and is nothing where none is tuned", () => {
    const also = (...names: string[]) =>
      read((data) => {
        const { parameters } = data.study.problem.definition;
        for (const name of names) parameters[name] = { type: "continuous" };
      });
    expect(introOf(at(also("p1")))).toContain("of Cluster size, Hit threshold and p1 were tried");
    expect(introOf(at(also("p1", "p2", "p3")))).toContain("settings of 5 parameters were tried");
    const none = read((data) => data.study.scope.searched.push("threshold", "size"));
    expect(introOf(at(none))).toBeNull();
    const plain = levelsOf(readResults(synthetic));
    expect([...plain.values()].map(introOf)).toEqual([null]);
  });
});

describe("the trial shown first", () => {
  it("is the one the optimization selected, not the first on the front", () => {
    const levels = read((data) => {
      // all alike, as of a geometry that measures nothing: each is on the front
      for (const trial of data.trials[0].inner.trials) trial.pareto = true;
    });
    expect(firstOf(at(levels, 0))).toBe(1);
  });
  it("is otherwise a place to start: on the front, or the first there is", () => {
    const levels = read((data) => {
      Object.assign(data.trials[0], interrupted, { selected: null });
      data.trials[1].inner.trials = [];
      Object.assign(data.trials[1], interrupted, { selected: null });
    });
    expect(firstOf(at(levels, 0))).toBe(1); // the one on the front
    expect(firstOf(at(levels, 2))).toBe(0); // none is feasible
    expect(firstOf(at(levels, 1))).toBeNull();
  });
});

describe("what a trial is to the one above", () => {
  const role = (path: number[], number: number, change?: (data: Any) => void) => {
    const level = at(read(change), ...path);
    return roleOf(level, trialAt(level, number));
  };
  it("is what the record says, whichever trial is looked at", () => {
    expect(role([], 0)).toBeNull();
    expect(role([0], 1)).toBe(
      "Chosen as the best settings for trial 0, and used there. They were evaluated on independent events there, so the two results can differ.",
    );
    expect(role([0], 0)).toBe(
      "Tried for trial 0, but not used: trial 1 here was chosen as the best.",
    );
    expect(role([2], 0)).toBe(
      "Tried for trial 2. None of its settings is feasible, so none is used.",
    );
  });
  it("says how far an interrupted search got", () => {
    const stop = (change: object) => (data: Any) => Object.assign(data.trials[0], change);
    expect(role([0], 0, stop({ ...interrupted, selected: null }))).toMatch(/is not chosen yet\.$/);
    expect(role([0], 1, stop(interrupted))).toMatch(
      /still to be evaluated on independent events\.$/,
    );
    expect(role([0], 1, stop({ ...interrupted, outcome: "error" }))).toMatch(/were not evaluated/);
    const failed = { outcome: "failed", assessment: null };
    expect(role([0], 1, stop(failed))).toMatch(
      /Evaluating them on independent events ended as failed\.$/,
    );
  });
  it("compares nothing where the settings are chosen by what the trial above has no objective of", () => {
    const apart = read((data) => {
      data.study.optimization.objectives.shift(); // Cells hit, by which all settings are chosen
      for (const { assessment } of data.trials) assessment?.objectives.shift();
    });
    const [top, inner] = [at(apart), at(apart, 0)];
    expect([...trialAt(top, 0).objectives.values()].map((o) => o.value)).toEqual([0.005]);
    const said = [tuning(top.results, trialAt(top, 0)), roleOf(inner, trialAt(inner, 1))];
    expect(said).toEqual([
      "2 settings tried. The best (trial 1 of them) is used here. It was chosen by Cells hit, which is not an objective of this trial. The objectives above were measured afterwards.",
      "Chosen as the best settings for trial 0, and used there. They were chosen by Cells hit, which is not an objective of trial 0: its own objectives were measured afterwards.",
    ]);
    // a level further down, both have it
    expect(tuning(inner.results, trialAt(inner, 1))).toMatch(/can differ from the one/);
    expect(roleOf(at(apart, 0, 1), trialAt(at(apart, 0, 1), 0))).toMatch(/results can differ/);
  });
  it("leaves the two measurements of one configuration apart", () => {
    const level = at(read(), 0);
    const label = level.results.objectives[0]?.label ?? "";
    expect(trialAt(level, 1).objectives.get(label)?.value).toBe(31); // in the search
    expect(level.above?.trial.objectives.get(label)?.value).toBe(33); // for trial 0
  });
});

describe("a file whose studies do not belong together is refused", () => {
  it.each<[string, (data: Any) => void, RegExp]>([
    [
      "two of one id",
      (d) => {
        const { trials } = d.trials[0].inner;
        trials[1].inner.study.id = trials[0].inner.study.id;
        trials[1].selected.study = trials[0].inner.study.id;
      },
      /two of its studies have the id/,
    ],
    [
      "an inner study with the id of the whole",
      (d) => {
        d.trials[2].inner.study.id = d.study.id;
        for (const { inner } of d.trials[2].inner.trials)
          inner.study.scope.parent.study = d.study.id;
      },
      /two of its studies have the id/,
    ],
    [
      "one of another trial",
      (d) => {
        d.trials[0].inner.study.scope.parent.trial = 1;
      },
      /^trial 0 holds an inner study that was recorded for another trial/,
    ],
    [
      "one of another study",
      (d) => {
        d.trials[1].inner.trials[0].inner.study.scope.parent.study = d.study.id;
      },
      /^trial 1 › 0 holds an inner study that was recorded for another trial/,
    ],
    [
      "one reached another way",
      (d) => {
        d.trials[1].inner.trials[0].inner.study.scope.path = [0, 0];
      },
      /^trial 1 › 0 holds an inner study/,
    ],
    [
      "one of another level",
      (d) => {
        d.trials[1].inner.study.scope.level = 2;
      },
      /^trial 1 holds an inner study/,
    ],
    [
      "an inner study where the study has no level below",
      (d) => {
        const [last, below] = [
          d.trials[0].inner.trials[0].inner,
          d.trials[0].inner.trials[1].inner,
        ];
        Object.assign(below.study.optimization.inner.inner, {
          inner: structuredClone(below.study.optimization.inner.inner), // a level of its own alone
        });
        const { id } = last.study;
        Object.assign(below.study.scope, {
          level: 3,
          path: [0, 0, 0],
          parent: { study: id, trial: 0 },
        });
        last.trials[0].inner = below;
      },
      /^trial 0 › 0 › 0 has an inner study, of a study that has none/,
    ],
    [
      "a selection of a trial that is not there",
      (d) => {
        d.trials[0].selected.trial = 7;
      },
      /^trial 0 selected trial 7, which its inner study does not have/,
    ],
    [
      "a selection from another study",
      (d) => {
        d.trials[0].selected.study = d.trials[1].selected.study;
      },
      /^trial 0 selected a trial of a study that is not its inner study/,
    ],
    [
      "a selection without an inner study",
      (d) => {
        d.trials[0].inner = null;
      },
      /^trial 0 selected a trial of an inner study, but has none/,
    ],
  ])("%s", (_, change, message) => expect(() => read(change)).toThrow(message));

  it("but not for what an interruption leaves", () => {
    const levels = read((d) => {
      Object.assign(d.trials[0], interrupted, { inner: null, selected: null });
      Object.assign(d.trials[1], interrupted);
    });
    expect(levels.size).toBe(1 + 2 + 4);
  });
});
