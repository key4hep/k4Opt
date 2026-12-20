import { describe, expect, it } from "vitest";
import { quantitiesOf } from "../src/figure/draw";
import { hasLines } from "../src/figure/parallel";
import {
  firstOf,
  givenTo,
  type Level,
  levelsOf,
  nameOf,
  placeOf,
  roleOf,
  wayTo,
} from "../src/results/levels";
import { readResults, type Trial, trialOf } from "../src/results/read";
import nested from "./fixtures/nested.json";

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
    expect(nameOf(level)).toBe("the inner study of trial 1 › 0");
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
      "Inner study of trial 1 › 0 of nested: Barrel radius 300 mm, Hit threshold 0.5",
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
      "The optimization selected this trial for trial 0 of the study above. It was then measured again there, so the two measurements can differ.",
    );
    expect(role([0], 0)).toBe("The optimization selected trial 1 for trial 0, not this one.");
    expect(role([2], 0)).toBe(
      "The optimization selected no trial here for trial 2: none is feasible.",
    );
  });
  it("says how far an interrupted search got", () => {
    const stop = (change: object) => (data: Any) => Object.assign(data.trials[0], change);
    expect(role([0], 0, stop({ ...interrupted, selected: null }))).toMatch(
      /has not selected .* yet/,
    );
    expect(role([0], 1, stop(interrupted))).toMatch(/still to be measured again there\.$/);
    expect(role([0], 1, stop({ ...interrupted, outcome: "error" }))).toMatch(/was not measured/);
    const failed = { outcome: "failed", assessment: null };
    expect(role([0], 1, stop(failed))).toMatch(/Measuring it again there ended as failed\.$/);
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
