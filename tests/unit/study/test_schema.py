"""The keys of a study file: k4Opt and the JSON Schema for editors say the same."""

from __future__ import annotations

from pathlib import Path

import jsonschema
import pytest

from k4opt.study import Map, Raw, StudyError, json_schema, parse, read
from k4opt.study.errors import Place
from k4opt.study.schema import read as read_whole
from tests.unit.study.conftest import WORKSPACE

SCHEMA = jsonschema.Draft202012Validator(json_schema())
FILES = sorted(WORKSPACE.glob("*/*.yaml"))


def read_keys(document: Map) -> Map:
    return read_whole(document, Place("study.yaml", 1, 1))


def plain(raw: Raw) -> object:
    """``raw`` as an editor sees it."""
    if isinstance(raw, dict):
        return {key: plain(item) for key, item in raw.items()}
    return [plain(item) for item in raw] if isinstance(raw, list) else raw


def test_the_schema_is_one() -> None:
    jsonschema.Draft202012Validator.check_schema(json_schema())


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_the_examples_are_right_for_both(path: Path) -> None:
    document = read(path)
    read_keys(document)
    assert [error.message for error in SCHEMA.iter_errors(plain(document))] == []


SAMPLE = "samples: {photons: {particle: gamma, theta: 90 deg, "
USE = "measurements: {m: {use: a.py:A, "
OPTIMIZE = "optimize: {parameters: {p: [1, 2]}, strategy: grid, objectives: "


@pytest.mark.parametrize(
    ("text", "code", "column", "words"),
    [
        ("sead: 1", "key-unknown", 1, "did you mean seed?"),
        (SAMPLE + "energie: 1 GeV}}", "key-unknown", 53, "did you mean energy?"),
        (SAMPLE + "events: 5}}", "key-unknown", 53, "did you mean events_per_point?"),
        ("simulation: {physics.list: QGSP}", "key-unknown", 14, "with: {physics.list: ...}"),
        (USE + "threshold: 7 keV}}", "key-unknown", 33, "with: {threshold: ...}"),
        ("simulation: {with: {physics: {list: Q}}}", "key-unknown", 31, "list"),
        (USE + "with: {a: {sample: b, at: null}}}}", "removal-empty", 55, "nothing to remove"),
        (USE + "with: {a: {sample: b, at: {energy: null}}}}}", "removal-empty", 60, "at.energy"),
        ("parameters: {p: {sets: {geometry.x: null}}}", "removal-empty", 25, "nothing to remove"),
        (OPTIMIZE + "[{minimize: null}]}", "removal-empty", 67, "nothing to remove"),
        ("parameters: {p: {sets: {geometry.x: 1}}}", "value-invalid", 25, 'write "1"'),
        ('geometry: ""', "value-invalid", 1, "a path"),
        ('include: "a\\0b.yaml"', "value-invalid", 1, "a path"),
        ("scan: {}", "value-invalid", 1, "names, each with a value"),
        ("parameters: {p: {sets: {}}}", "value-invalid", 18, "names, each with a value"),
        ("geometry: 5", "value-invalid", 1, "geometry takes the keys use, with, got 5"),
        ("title: 5", "value-invalid", 1, 'write "5"'),
        ("samples: photons", "value-invalid", 1, "samples takes names"),
        ("samples: {a.b: {particle: e-}}", "name-invalid", 11, "'a.b' is not a name"),
        ("scan: {a.b: [1]}", "name-invalid", 8, "parameters: {NAME: {sets: a.b}}"),
        ("seed: random", "value-invalid", 1, "a whole number, at least 0, got random"),
        ("seed: -1", "value-invalid", 1, "at least 0, got -1"),
        ("seed: true", "value-invalid", 1, "got true"),
        ("events_per_point: 0", "value-invalid", 1, "at least 1, got 0"),
        ("events_per_point: 1.5", "value-invalid", 1, "got 1.5"),
        (SAMPLE + "energy: 10GeV}}", "number-invalid", 53, "write 10 GeV"),
        (SAMPLE + "energy: [1 GeV, 2 Gev]}}", "unit-unknown", 69, "did you mean 2 GeV?"),
        (SAMPLE + "energy: []}}", "value-invalid", 53, "at least one"),
        (SAMPLE + "energy: {min: 1 GeV}}}", "interval-invalid", 53, "has no max"),
        (SAMPLE + "vertex: [1 mm, 2 mm]}}", "value-invalid", 53, "a list of 3"),
        (SAMPLE + "distribution: flat}}", "value-invalid", 53, "one of uniform, cos(theta), eta"),
        (SAMPLE + "generated: a.hepmc}}", "keys-exclusive", 53, "particle or generated, not both"),
        ("samples: {a: {simulated: x, at: {sqrt_s: [1 GeV]}}}", "value-invalid", 34, "one value"),
        (USE + "with: {a: {sample: b, metric: c.d}}}}", "keys-exclusive", 55, "not both"),
        (USE + "with: {a: {at: {energy: 1 GeV}}}}}", "key-missing", 40, "one of sample, metric"),
        (USE + "with: {a: {sampl: b}}}}", "key-unknown", 44, "did you mean sample?"),
        ("parameters: {p: {sets: {geometry.x: inch}}}", "value-invalid", 25, "one of eV"),
        (
            "parameters: {p: {sets: {reconstruction.file: a.xml, xpath: //a, mode: x}}}",
            "value-invalid",
            65,
            "takes {reconstruction.file: FILE, xpath: EXPRESSION}",
        ),
        ("parameters: {p: {sets: {xpath: //a, unit: mm}}}", "value-invalid", 18, "FILE"),
        ("parameters: {p: {sets: {a.file: x, xpath: //a, unit: inch}}}", "value-invalid", 48, "eV"),
        ("scan: {p: 5 mm}", "value-invalid", 8, "write [1 mm, 2 mm, 5 mm]"),
        ("scan: {p: [1]}\noptimize: {}", "keys-exclusive", 1, "scan or optimize, not both"),
        (OPTIMIZE + "{minimize: a.b}}", "value-invalid", 53, "a list, got"),
        (OPTIMIZE + "[a.b]}", "value-invalid", 66, "minimize"),
        (OPTIMIZE + "[{minimize: a}]}", "value-invalid", 67, "measurement.metric, got a"),
        (OPTIMIZE + "[{at: {energy: 1 GeV}}]}", "key-missing", 66, "one of minimize, maximize"),
        (
            OPTIMIZE + "[{minimize: a.b}], constraints: [{metric: a.b, le: 5}]}",
            "key-unknown",
            112,
            "known: metric",
        ),
        (OPTIMIZE + "[{minimize: a.b}], confirm: {candidates: -1}}", "value-invalid", 94, "0"),
        (
            OPTIMIZE + "[{minimize: a.b}], inner: {confirm: {candidates: 1}}}",
            "key-unknown",
            92,
            "optimize.inner.confirm",
        ),
    ],
)
def test_a_mistake_is_one_for_both(text: str, code: str, column: int, words: str) -> None:
    document = parse(f"k4opt: 1\n{text}\n", "study.yaml")
    with pytest.raises(StudyError) as caught:
        read_keys(document)
    assert (caught.value.code, caught.value.place and caught.value.place.column) == (code, column)
    assert words in str(caught.value)
    assert not SCHEMA.is_valid(plain(document))


@pytest.mark.parametrize(
    "text",
    [
        "events_per_point: 1e4",
        "scan: null\noptimize: {trials: 3}",
        "samples: {a: {particle: null, simulated: x.root}}",
        'samples: {a: {energy: "10 GeV "}}',
        "simulation: {with: {physics.list: null, part.minimalKineticEnergy: 1*MeV}}",
        "reconstruction: {with: {A.b: [1, [x, true]], C.net: {file: models/net.onnx}}}",
        "samples: {a: {particle: [e-, mu-], theta: [9 deg, {min: 1 deg, max: 2 deg}]}}",
        "samples: {a: {skip: 0, generated: [a.hepmc, b.hepmc], at: {tune: monash}}}",
        "parameters: {p: {sets: [geometry.x, {reconstruction.D.U: um, reconstruction.D.V: um}]}}",
        "parameters: {p: {sets: {reconstruction.file: P/S.xml, xpath: \"//a[@n='x']\"}}}",
        "parameters: {p: {sets: [{samples.s.reconstruction.file: S.xml, xpath: //a, unit: mm}]}}",
        "scan: {p: [true, FTFP_BERT, 3 mm], q: {min: 1, max: 3, step: 1}}",
        "optimize: {strategy: {with: {step: 0.2}}, inner: {trials: 3}}",
        OPTIMIZE
        + "[{minimize: a.b}], constraints: [{metric: a.b, at: every, max: 18 % sqrt(GeV)}]}",
        USE
        + "with: {a: {sample: b, at: {energy: 1 GeV}, every: [theta, phi]}, c: {min: 1, max: 2}}}}",
    ],
)
def test_what_is_right_is_right_for_both(text: str) -> None:
    document = parse(f"k4opt: 1\n{text}\n", "study.yaml")
    assert read_keys(document).keys() == document.keys()
    assert [error.message for error in SCHEMA.iter_errors(plain(document))] == []


def test_a_short_form_is_written_out_where_it_stands() -> None:
    document = read_keys(parse("k4opt: 1\ngeometry: CLD.xml\n", "study.yaml"))
    geometry = document["geometry"]
    assert isinstance(geometry, Map) and geometry == {"use": "CLD.xml"}
    assert geometry.places["use"] == document.places["geometry"]


def test_every_key_says_what_it_is_for() -> None:
    def walk(schema: object) -> None:
        if isinstance(schema, dict):
            properties = schema.get("properties", {}) if schema.get("type") == "object" else {}
            if set(properties) - {"min", "max", "step"}:
                assert all(each["description"] for each in properties.values())
            for each in schema.values():
                walk(each)
        elif isinstance(schema, list):
            for each in schema:
                walk(each)

    walk(json_schema())
