"""Study files joined with what they include, and with the problem they name."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.study import StudyError, load
from tests.unit.study.conftest import WORKSPACE

type Write = Callable[..., Path]
MEASURED = "measurements: {m: {use: m.py:M}}\n"
STUDIES = sorted((WORKSPACE / "studies").glob("*.yaml"))


def refused(study: Path) -> StudyError:
    with pytest.raises(StudyError) as caught:
        load(study)
    return caught.value


@pytest.mark.parametrize("study", STUDIES, ids=lambda path: path.stem)
def test_the_examples_load(study: Path) -> None:
    document = load(study)
    assert document.name == f"studies/{study.name}"
    assert document.replaced == ()
    assert "include" not in document.data and "problem" not in document.data


def test_a_file_wins_over_what_it_includes_and_the_change_is_kept(workspace: Write) -> None:
    study = workspace(
        base="title: base\ngeometry: {use: a.xml, with: {x: 1 mm, y: 2 mm}}\nseed: 1\n",
        study="include: base.yaml\ngeometry: {with: {y: 3 mm, z: 4 mm}}\nseed: 1\n" + MEASURED,
    )
    document = load(study)
    assert document.data["geometry"] == {
        "use": "a.xml",
        "with": {"x": "1 mm", "y": "3 mm", "z": "4 mm"},
    }
    assert "title" not in document.data
    [change] = document.replaced
    assert (change.path, change.old, change.new) == ("geometry.with.y", "2 mm", "3 mm")
    assert (str(change.old_place), str(change.new_place)) == ("base.yaml:3:40", "study.yaml:3:19")


def test_a_list_an_interval_and_a_reference_are_replaced_as_a_whole(workspace: Write) -> None:
    sample = "samples: {{a: {{particle: e-, energy: {}, theta: {}}}}}\n"
    use = "measurements: {{m: {{use: m.py:M, with: {{a: {}}}}}}}\n"
    study = workspace(
        base=sample.format("[1 GeV, 2 GeV]", "{min: 1 deg, max: 5 deg, step: 1 deg}")
        + use.format("{sample: a, every: theta}"),
        study="include: base.yaml\n"
        + sample.format("[5 GeV]", "{min: 2 deg, max: 3 deg}")
        + use.format("{sample: b}"),
    )
    data = load(study).data
    assert data["samples"] == {
        "a": {"particle": "e-", "energy": ["5 GeV"], "theta": {"min": "2 deg", "max": "3 deg"}}
    }
    assert data["measurements"] == {"m": {"use": "m.py:M", "with": {"a": {"sample": "b"}}}}


@pytest.mark.parametrize(
    ("base", "own", "joined"),
    [
        ("{use: a.py, with: {A.b: 1}}", "b.py", {"use": "b.py"}),
        ("{use: a.py, with: {A.b: 1}}", "a.py", {"use": "a.py", "with": {"A.b": 1}}),
        ("{use: a.py}", "{with: {A.b: 1}}", {"use": "a.py", "with": {"A.b": 1}}),
        ("{use: a.py, with: {A.b: 1}}", "{with: {A.b: null}}", {"use": "a.py", "with": {}}),
        ("{use: a.py, with: {A.b: 1}}", "null", None),
    ],
)
def test_another_use_replaces_the_entry_and_null_removes(
    workspace: Write, base: str, own: str, joined: object
) -> None:
    study = workspace(
        base=f"reconstruction: {base}\n",
        study=f"include: base.yaml\nreconstruction: {own}\n{MEASURED}",
    )
    assert load(study).data.get("reconstruction") == joined


def test_a_sample_that_becomes_files_keeps_nothing_of_its_gun(workspace: Write) -> None:
    study = workspace(
        base="samples: {a: {particle: e-, energy: 1 GeV, theta: 90 deg, events_per_point: 5}}\n",
        study="include: base.yaml\nsamples: {a: {simulated: x.root}}\n" + MEASURED,
    )
    assert load(study).data["samples"] == {"a": {"simulated": "x.root"}}
    study = workspace(
        study="include: base.yaml\n"
        "samples: {a: {particle: mu-, energy: null, momentum: 5 GeV}}\n" + MEASURED,
    )
    assert load(study).data["samples"] == {
        "a": {"particle": "mu-", "theta": "90 deg", "events_per_point": 5, "momentum": "5 GeV"}
    }


@pytest.mark.parametrize(
    ("text", "path"),
    [
        ("seed: null\n", "seed"),
        ("geometry: {with: {x: null}}\n", "geometry.with.x"),
        ("samples: {b: {particle: e-, energy: null}}\n", "samples.b.energy"),
        (
            "samples: {b: {particle: e-, simulation: {with: {x.y: null}}}}\n",
            "samples.b.simulation.with.x.y",
        ),
    ],
)
def test_null_with_nothing_to_remove_is_an_error(workspace: Write, text: str, path: str) -> None:
    error = refused(
        workspace(base="geometry: a.xml\n", study=f"include: base.yaml\n{text}{MEASURED}")
    )
    assert error.code == "removal-empty" and error.message.startswith(f"{path}: null")


def test_in_a_sample_null_also_removes_what_all_samples_are_given(workspace: Write) -> None:
    study = workspace(
        study="simulation: {with: {physics.list: Q}}\n"
        "samples: {a: {particle: e-, simulation: {with: {physics.list: null}}}}\n" + MEASURED
    )
    assert load(study).data["samples"] == {
        "a": {"particle": "e-", "simulation": {"with": {"physics.list": None}}}
    }


def test_included_files_that_disagree_wait_for_a_decision(workspace: Write) -> None:
    files = {
        "a": "geometry: {use: a.xml, with: {x: 1}}\nseed: 1\n",
        "b": "geometry: b.xml\nseed: 1\n",
    }
    error = refused(workspace(**files, study="include: [a.yaml, b.yaml]\n" + MEASURED))
    assert (error.code, str(error.place)) == ("include-conflict", "b.yaml:2:1")
    assert error.message == "geometry is also given at a.yaml:2:1"
    assert error.hint == "say in study.yaml which one holds"

    for own in ("geometry: a.xml\n", "geometry: b.xml\n", "geometry: c.xml\n"):
        for order in ("[a.yaml, b.yaml]", "[b.yaml, a.yaml]"):
            study = workspace(**files, study=f"include: {order}\n{own}{MEASURED}")
            assert load(study).data["geometry"] == {"use": own.split()[1]}

    # an option more does not say which detector it is
    study = workspace(
        **files, study="include: [a.yaml, b.yaml]\ngeometry: {with: {y: 2}}\n" + MEASURED
    )
    assert refused(study).code == "include-conflict"


def test_a_decision_names_all_it_was_taken_against(workspace: Write) -> None:
    study = workspace(
        a="seed: 1\n", b="seed: 2\n", study=f"include: [a.yaml, b.yaml]\nseed: 3\n{MEASURED}"
    )
    assert [(each.path, each.old, each.new) for each in load(study).replaced] == [
        ("seed", 1, 3),
        ("seed", 2, 3),
    ]


def test_one_included_file_removes_what_the_other_keeps(workspace: Write) -> None:
    study = workspace(
        base="seed: 1\n",
        a="include: base.yaml\nseed: null\n",
        b="include: base.yaml\n",
        study="include: [a.yaml, b.yaml]\n" + MEASURED,
    )
    assert refused(study).code == "include-conflict"


@pytest.mark.parametrize("order", ["[a.yaml, b.yaml]", "[b.yaml, a.yaml]"])
def test_what_one_included_file_removed_the_study_decides(workspace: Write, order: str) -> None:
    def study(key: str, base: str, own: str) -> Path:
        return workspace(
            base=f"{key}: {base}\n{MEASURED}",
            a=f"include: base.yaml\n{key}: null\n",
            b="include: base.yaml\n",
            study=f"include: {order}\n{own}",
        )

    assert "seed" not in load(study("seed", "1", "seed: null\n")).data
    assert load(study("seed", "1", "seed: 1\n")).data["seed"] == 1
    assert load(study("geometry", "{use: X, with: {x: 1}}", "geometry: X\n")).data["geometry"] == {
        "use": "X"
    }
    # an entry or an option more does not say whether the others are there
    for key, base, own, which in (
        ("samples", "{s: {particle: e-}}", "{t: {particle: mu-}}", "samples.s"),
        ("parameters", "{p: {sets: geometry.x, min: 1}}", "{q: {title: Q}}", "parameters.p"),
        ("simulation", "{with: {x: 1}}", "{with: {y: 2}}", "simulation.with.x"),
    ):
        error = refused(study(key, base, f"{key}: {own}\n"))
        assert error.code == "include-conflict"
        assert error.message == f"{which} is removed at a.yaml:3:1, and given here"
        assert error.hint == "in study.yaml, write null to leave it out, or write it out to keep it"
        assert error.place.file == "base.yaml"
        assert key not in load(study(key, base, f"{key}: null\n")).data
        assert load(study(key, base, f"{key}: {base}\n")).data[key] == load(
            workspace(study=f"{key}: {base}\n{MEASURED}")
        ).data.get(key)


@pytest.mark.parametrize("order", ["a.yaml, b.yaml, c.yaml", "c.yaml, a.yaml, b.yaml"])
def test_a_file_removes_only_what_it_included_itself(workspace: Write, order: str) -> None:
    def study(own: str) -> Path:
        return workspace(
            base="samples: {s: {particle: e-}}\nsimulation: {with: {x: 1}}\n",
            a="samples: {t: {particle: mu-}}\nsimulation: {with: {y: 2}}\n",
            b="samples: {u: {particle: pi-}}\n",
            c="include: base.yaml\nsamples: null\nsimulation: null\n",
            study=f"include: [{order}]\n{own}{MEASURED}",
        )

    data = load(study("")).data
    assert data["samples"] == {"t": {"particle": "mu-"}, "u": {"particle": "pi-"}}
    assert data["simulation"] == {"with": {"y": 2}}
    data = load(study("samples: {u: null}\nsimulation: {with: {x: 3}}\n")).data
    assert data["samples"] == {"t": {"particle": "mu-"}}
    assert data["simulation"] == {"with": {"x": 3, "y": 2}}


SCANS = """\
scan: {p: [1]}
parameters: {p: {sets: geometry.x}}
simulation: {with: {x: 1}}
samples: {s: {generated: a.hepmc, at: {sqrt_s: 1 GeV}}}
"""


@pytest.mark.parametrize(
    "own",
    [
        "scan: null\noptimize: {parameters: {p: [1, 2]}, objectives: [{minimize: m.x}], "
        "strategy: grid}",
        "scan: null",
        "parameters: null\nscan: null",
        "simulation: null",
        "simulation: {with: null}",
        "samples: null",
        "samples: {s: null}",
        "samples: {s: {at: null}}",
        "samples: {s: {at: {sqrt_s: null}}}",
    ],
)
def test_what_a_file_says_is_the_same_two_files_further_up(workspace: Write, own: str) -> None:
    text = f"include: base.yaml\n{own}\n"
    alone = load(workspace(base=SCANS, study=text + MEASURED)).data
    b, c = "include: a.yaml\n", "include: [b.yaml, base2.yaml]\n"
    files = {"base": SCANS, "a": text, "b": b, "c": c, "base2": "seed: 1\n"}
    above = load(workspace(**files, study="include: c.yaml\nseed: null\n" + MEASURED)).data
    assert above == alone
    problem = load(workspace(**files, problem=c + MEASURED, study="problem: problem.yaml\n"))
    assert problem.data == {**alone, "seed": 1}


@pytest.mark.parametrize("gone", ["simulation: null", "simulation: {with: null}"])
@pytest.mark.parametrize("beside", [False, True])
def test_a_sample_without_options_of_its_own_has_those_of_all(
    workspace: Write, gone: str, beside: bool
) -> None:
    more = "samples: {s: {simulation: {with: {j: 2}}}}\n"
    files = {
        "base": "simulation: {with: {k: 5}}\n"
        "samples: {s: {particle: e-, simulation: {with: {k: 1}}}}\n",
        "a": f"include: base.yaml\nsamples: {{s: {{{gone}}}}}\n",
        "b": more,
        "written": "include: base.yaml\nsamples: {s: {simulation: {with: {k: null}}}}\n",
    }
    study = "include: [a.yaml, b.yaml]\n" if beside else f"include: a.yaml\n{more}"
    data = load(workspace(**files, study=study + MEASURED)).data
    assert data["samples"] == {"s": {"particle": "e-", "simulation": {"with": {"j": 2}}}}
    # null written for the option itself also takes back what all samples are given
    for order in ("a.yaml, written.yaml", "written.yaml, a.yaml"):
        study = f"include: [{order}]\n{more}{MEASURED}"
        data = load(workspace(**files, study=study)).data
        assert data["samples"] == {
            "s": {"particle": "e-", "simulation": {"with": {"k": None, "j": 2}}}
        }


@pytest.mark.parametrize("order", ["a.yaml, b.yaml", "b.yaml, a.yaml"])
def test_two_files_that_removed_different_options(workspace: Write, order: str) -> None:
    study = workspace(
        x="simulation: {with: {p: 1}}\n",
        y="simulation: {with: {q: 1}}\n",
        a="include: x.yaml\nsimulation: null\n",
        b="include: y.yaml\nsimulation: null\n",
        d=f"include: [{order}]\n",
        e="simulation: {with: {p: 3}}\n",
        study="include: [d.yaml, e.yaml]\n" + MEASURED,
    )
    assert refused(study).code == "include-conflict"


def test_a_conflict_names_the_key_that_differs(workspace: Write) -> None:
    def error(a: str, b: str) -> StudyError:
        return refused(
            workspace(
                base=SCANS,
                a=f"include: base.yaml\n{a}\n",
                b=f"include: base.yaml\n{b}\n",
                study="include: [a.yaml, b.yaml]\n" + MEASURED,
            )
        )

    found = error("parameters: {p: {min: 1}}", "parameters: {p: {min: 2}}")
    assert found.message == "parameters.p.min is also given at a.yaml:3:18"
    found = error("samples: {s: {at: null}}", "seed: 1")
    assert found.message == "samples.s.at is removed at a.yaml:3:15, and given here"
    # what null for one name would not repair is named as a whole
    found = error("scan: null", "seed: 1")
    assert found.message == "scan is removed at a.yaml:3:1, and given here"


def test_every_value_that_is_lost_is_kept_with_its_place(workspace: Write) -> None:
    files = {
        "a": "geometry: {use: X, with: {m: 1}}\nseed: 1\n",
        "b": "geometry: {use: X, with: {m: 2}}\nseed: 1\n",
        "c": "include: a.yaml\nseed: 3\n",
    }
    for order in ("[a.yaml, b.yaml, c.yaml]", "[c.yaml, b.yaml, a.yaml]"):
        study = workspace(**files, study=f"include: {order}\ngeometry: Y\nseed: 4\n{MEASURED}")
        found = [(each.path, str(each.old_place)) for each in load(study).replaced]
        assert sorted(found) == [
            ("geometry", "a.yaml:2:1"),
            ("geometry", "b.yaml:2:1"),
            ("seed", "a.yaml:3:1"),  # by c.yaml
            ("seed", "a.yaml:3:1"),  # by study.yaml
            ("seed", "b.yaml:3:1"),
            ("seed", "c.yaml:3:1"),
        ]


def test_null_for_an_option_goes_with_the_entry_it_was_in(workspace: Write) -> None:
    study = workspace(
        base="samples: {s: {particle: e-, simulation: {with: {x: 1}}}}\n",
        study="include: base.yaml\n"
        "samples: {s: {particle: null, generated: f, simulation: {with: {x: null}}}}\n" + MEASURED,
    )
    assert load(study).data["samples"] == {"s": {"generated": "f", "simulation": {"with": {}}}}
    # what a sample did without is gone for all samples
    study = workspace(
        base="simulation: {with: {x: 1}}\n"
        "samples: {s: {particle: e-, simulation: {with: {x: null}}}}\n",
        study="include: base.yaml\nsimulation: {with: {x: null}}\n" + MEASURED,
    )
    assert load(study).data["samples"] == {"s": {"particle": "e-", "simulation": {"with": {}}}}


def test_a_scan_becomes_a_search_when_the_study_takes_it_back(workspace: Write) -> None:
    optimize = "optimize: {parameters: {p: [1]}, objectives: [{minimize: m.x}], strategy: grid}\n"
    study = workspace(
        base="scan: {p: [1]}\n", study=f"include: base.yaml\nscan: null\n{optimize}{MEASURED}"
    )
    data = load(study).data
    assert "scan" not in data and "optimize" in data
    error = refused(workspace(study=f"include: base.yaml\n{optimize}{MEASURED}"))
    assert (error.code, str(error.place)) == ("keys-exclusive", "study.yaml:3:1")
    assert error.hint == "scan: null leaves out what an included file says"


def test_the_old_source_of_a_sample_may_be_taken_back_by_name(workspace: Write) -> None:
    study = workspace(
        base="samples: {a: {particle: e-, energy: 1 GeV}}\n",
        study="include: base.yaml\nsamples: {a: {particle: null, simulated: x.root}}\n" + MEASURED,
    )
    assert load(study).data["samples"] == {"a": {"simulated": "x.root"}}


def test_a_study_needs_something_to_measure(workspace: Write) -> None:
    error = refused(workspace(base=MEASURED, study="include: base.yaml\nmeasurements: {m: null}\n"))
    assert (error.code, str(error.place)) == ("key-missing", "study.yaml:1:1")


def test_a_file_included_twice_says_it_once(workspace: Write) -> None:
    study = workspace(
        base="seed: 1\n",
        a="include: base.yaml\nevents_per_point: 5\n",
        b="include: base.yaml\n",
        study="include: [a.yaml, b.yaml, base.yaml]\n" + MEASURED,
    )
    document = load(study)
    assert document.data["seed"] == 1 and document.replaced == ()


def test_one_and_true_are_not_the_same(workspace: Write) -> None:
    study = workspace(
        a="simulation: {with: {x: 1}}\n",
        b="simulation: {with: {x: true}}\n",
        study="include: [a.yaml, b.yaml]\n" + MEASURED,
    )
    assert refused(study).code == "include-conflict"


@pytest.mark.parametrize(
    ("files", "code", "words"),
    [
        ({"study": "include: none.yaml\n"}, "include-invalid", "none.yaml does not exist"),
        ({"study": "include: /etc/passwd\n"}, "include-invalid", "relative to the workspace"),
        ({"study": "include: ../x.yaml\n"}, "include-invalid", "must not go up"),
        ({"study": "include: study.yaml\n"}, "include-invalid", "study.yaml > study.yaml"),
        (
            {"study": "include: a.yaml\n", "a": "include: study.yaml\n"},
            "include-invalid",
            "files include each other: study.yaml > a.yaml > study.yaml",
        ),
        (
            {"study": "include: a.yaml\n", "a": "problem: b.yaml\n"},
            "include-invalid",
            "only the study itself names a problem",
        ),
        ({"study": "seed: 1\n"}, "key-missing", "the study needs measurements"),
        ({"study": MEASURED + "geometry: {with: {x: 1}}\n"}, "key-missing", "geometry needs use"),
    ],
)
def test_files_that_cannot_be_joined(
    workspace: Write, files: dict[str, str], code: str, words: str
) -> None:
    error = refused(workspace(**files))
    assert error.code == code and words in str(error) and error.place is not None


@pytest.mark.parametrize("text", ["title: x\n", "k4opt: 2\n", "k4opt: true\n", "k4opt:\n"])
def test_a_file_says_what_it_is(tmp_path: Path, text: str) -> None:
    (tmp_path / "study.yaml").write_text(text)
    assert refused(tmp_path / "study.yaml").code == "version-unknown"


PROBLEM = """\
title: The problem
geometry: a.xml
samples: {a: {particle: e-, theta: 90 deg}}
parameters: {p: {sets: geometry.x}}
measurements: {m: {use: m.py:M, with: {cut: 1 GeV}}}
events_per_point: 100
"""


@pytest.mark.parametrize(
    ("text", "path", "given"),
    [
        ("geometry: a.xml\n", "geometry", ", at problem.yaml:3:1"),
        ("simulation: {with: {x: 1}}\n", "simulation", ", which leaves it as it is"),
        ("samples: {a: {events_per_point: 5}}\n", "samples.a", ", at problem.yaml:4:11"),
        ("measurements: {m: {with: {cut: 2 GeV}}}\n", "measurements.m", ", at problem.yaml:6:16"),
        ("parameters: {p: {min: 1 mm}}\n", "parameters.p", ", at problem.yaml:5:14"),
        ("events_per_point: 200\n", "events_per_point", ", at problem.yaml:7:1"),
        ("events_per_point: null\n", "events_per_point", ", at problem.yaml:7:1"),
    ],
)
def test_what_the_problem_says_holds(workspace: Write, text: str, path: str, given: str) -> None:
    error = refused(workspace(problem=PROBLEM, study=f"problem: problem.yaml\n{text}"))
    assert (error.code, error.message) == (
        "problem-fixed",
        f"{path} is fixed by the problem{given}",
    )
    assert str(error.place).startswith("study.yaml:3:")


def test_a_study_adds_to_its_problem(workspace: Write) -> None:
    study = workspace(
        problem=PROBLEM,
        study="title: The study\nproblem: problem.yaml\nseed: 5\nevents_per_point: 100\n"
        "samples: {b: {particle: mu-}}\nmeasurements: {n: {use: n.py:N}}\nscan: {p: [1 mm]}\n",
    )
    document = load(study)
    samples, measurements = document.data["samples"], document.data["measurements"]
    assert isinstance(samples, dict) and list(samples) == ["a", "b"]
    assert isinstance(measurements, dict) and list(measurements) == ["m", "n"]
    assert (document.data["title"], document.data["seed"]) == ("The study", 5)
    assert document.problem is not None and document.problem["title"] == "The problem"


def test_what_a_problem_takes_back_is_left_to_the_study(workspace: Write) -> None:
    study = workspace(
        base="seed: 3\nparameters: {p: {sets: geometry.x}}\n",
        problem="include: base.yaml\nseed: null\nparameters: {p: null}\n" + MEASURED,
        study="problem: problem.yaml\nseed: 5\nparameters: {p: {sets: geometry.y}}\n",
    )
    document = load(study)
    assert document.data["seed"] == 5
    assert document.problem is not None
    assert "seed" not in document.problem and "include" not in document.problem


def test_a_study_and_its_problem_may_include_the_same_file(workspace: Write) -> None:
    study = workspace(
        base="samples: {s: {particle: e-}, t: {particle: mu-}}\n",
        problem="include: base.yaml\n" + MEASURED,
        study="problem: problem.yaml\ninclude: base.yaml\n",
    )
    assert load(study).data["samples"] == {"s": {"particle": "e-"}, "t": {"particle": "mu-"}}


def test_the_same_file_may_have_taken_something_back(workspace: Write) -> None:
    study = workspace(
        base="samples: {s: {particle: e-, energy: 1 GeV, theta: 90 deg}}\n",
        a="include: base.yaml\nsamples: {s: {energy: null, momentum: 5 GeV}}\n",
        problem="include: a.yaml\n" + MEASURED,
        study="problem: problem.yaml\ninclude: a.yaml\n",
    )
    samples = {"s": {"particle": "e-", "theta": "90 deg", "momentum": "5 GeV"}}
    assert load(study).data["samples"] == samples


@pytest.mark.parametrize("key", ["seed: null", "samples: {s: null}"])
def test_a_study_cannot_take_back_what_its_problem_says(workspace: Write, key: str) -> None:
    study = workspace(
        base="seed: 1\nsamples: {s: {particle: e-}}\n",
        problem="include: base.yaml\n" + MEASURED,
        study=f"problem: problem.yaml\ninclude: base.yaml\n{key}\n",
    )
    assert refused(study).code == "problem-fixed"


def test_a_file_is_named_by_its_path_from_the_workspace(workspace: Write) -> None:
    study = workspace(
        base="seed: 1\n",
        config="geometry: X\n",
        problem="include: ./config.yaml\n" + MEASURED,
        study="problem: ./problem.yaml\ninclude: [./base.yaml, ./config.yaml]\n",
    )
    with pytest.raises(StudyError) as caught:
        load(study)
    assert caught.value.message == "config.yaml:2:1 says geometry, which is fixed by the problem"
    study.write_text("k4opt: 1\nproblem: ./problem.yaml\ninclude: ./base.yaml\n")
    document = load(study)
    assert document.files == ("study.yaml", "base.yaml", "problem.yaml", "config.yaml")
    assert document.problem is not None
    assert document.problem.places["geometry"].file == "config.yaml"


def test_a_study_with_a_problem_includes_no_configuration(workspace: Write) -> None:
    study = workspace(
        config="geometry: X\n",
        problem="include: config.yaml\n" + MEASURED,
        study="problem: problem.yaml\ninclude: config.yaml\n",
    )
    error = refused(study)
    assert (error.code, str(error.place)) == ("problem-fixed", "study.yaml:3:1")
    assert error.message == "config.yaml:2:1 says geometry, which is fixed by the problem"
    assert error.hint == "leave config.yaml out of include:"


def test_a_file_that_contradicts_the_problem_is_left_out(workspace: Write) -> None:
    study = workspace(
        base="samples: {s: {particle: e-, energy: 1 GeV}}\n",
        a="include: base.yaml\n",
        problem="include: base.yaml\nsamples: {s: {energy: 2 GeV}}\n" + MEASURED,
        study="problem: problem.yaml\ninclude: [a.yaml]\n",
    )
    error = refused(study)
    assert (error.code, str(error.place)) == ("problem-fixed", "study.yaml:3:11")
    assert error.message == "base.yaml:2:11 says samples.s, which is fixed by the problem"
    assert error.hint == "leave a.yaml out of include:"


def test_a_problem_that_scans_is_not_searched(workspace: Write) -> None:
    study = workspace(
        problem="scan: {p: [1]}\n" + MEASURED,
        study="problem: problem.yaml\noptimize: {trials: 1}\n",
    )
    assert refused(study).message == "scan is fixed by the problem, at problem.yaml:2:1"


@pytest.mark.parametrize("path", ["~nobody-has-this-name/study.yaml", "a\0b.yaml"])
def test_a_path_that_cannot_be_is_a_study_error(path: str) -> None:
    assert refused(Path(path)).code == "file-unreadable"


def test_the_title_of_a_problem_is_not_the_study_s(workspace: Write) -> None:
    study = workspace(problem=PROBLEM, study="problem: problem.yaml\ntitle: null\n")
    assert refused(study).code == "removal-empty"


def test_a_file_can_be_read_through_a_link(workspace: Write, tmp_path: Path) -> None:
    study = workspace(study="include: linked.yaml\n" + MEASURED, base="seed: 1\n")
    (tmp_path / "linked.yaml").symlink_to(tmp_path / "base.yaml")
    assert load(study).data["seed"] == 1
