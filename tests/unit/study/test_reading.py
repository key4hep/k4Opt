"""One study file as data with places."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from k4opt.study import List, Map, Place, StudyError, parse, read


def refused(text: str) -> StudyError:
    with pytest.raises(StudyError) as caught:
        parse(text, "study.yaml")
    return caught.value


@pytest.mark.parametrize(
    ("written", "value"),
    [
        ("true", True),
        ("null", None),
        ("~", None),
        ("", None),
        ("010", 10),
        ("-3", -3),
        ("1e-3", 0.001),
        (".5", 0.5),
        # texts in YAML 1.2, or texts because a study needs no other spelling
        ("yes", "yes"),
        ("on", "on"),
        ("True", "True"),
        ("1:30", "1:30"),
        ("2026-12-30", "2026-12-30"),
        ("0x10", "0x10"),
        ("1_000", "1_000"),
        (".inf", ".inf"),
        ("10 GeV", "10 GeV"),
        ("'10'", "10"),
        ("'null'", "null"),
    ],
)
def test_a_plain_value_is_read_as_people_mean_it(written: str, value: object) -> None:
    read_back = parse(f"a: {written}", "study.yaml")["a"]
    assert (read_back, type(read_back)) == (value, type(value))


def test_every_key_and_item_knows_where_it_was_written() -> None:
    document = parse("a: 1\nb:\n  - {c: 2, d: [3, 4]}\n  - 5\n", "study.yaml")
    items = document["b"]
    assert isinstance(items, List) and isinstance(items[0], Map)
    inner = items[0]["d"]
    assert isinstance(inner, List)
    assert document == {"a": 1, "b": [{"c": 2, "d": [3, 4]}, 5]}
    assert document.places == {"a": Place("study.yaml", 1, 1), "b": Place("study.yaml", 2, 1)}
    assert [str(place) for place in items.places] == ["study.yaml:3:5", "study.yaml:4:5"]
    assert str(items[0].places["d"]) == "study.yaml:3:12"
    assert [place.column for place in inner.places] == [16, 19]


@pytest.mark.parametrize(
    ("text", "code", "line", "column"),
    [
        ("a: [1\nb: 2\n", "yaml-invalid", 2, 2),
        ("a: 1\n\tb: 2\n", "yaml-invalid", 2, 1),
        ("a: 1\nb: x\x07\n", "yaml-invalid", 2, 5),
        ("a: 1\n---\nb: 2\n", "yaml-invalid", 2, 1),
        ("a: 1\nb: 2\na: 3\n", "key-duplicate", 3, 1),
        ("a: {b: 1, b: 1}\n", "key-duplicate", 1, 11),
        ("a:\n  1: x\n", "key-invalid", 2, 3),
        ("true: x\n", "key-invalid", 1, 1),
        ("? [a]\n: x\n", "key-invalid", 1, 3),
        ("a: *x\n", "yaml-invalid", 1, 4),
        ("a: !include b.yaml\n", "yaml-unsupported", 1, 4),
        ("a: !!python/name:os.system x\n", "yaml-unsupported", 1, 4),
        ("a:\n  <<: 1\n", "value-invalid", 2, 3),
        ("a: {<<: {b: 1}, <<: {c: 1}}\n", "key-duplicate", 1, 17),
        ("a: 1e999\n", "number-invalid", 1, 4),
        ("a: [1, 1e-999]\n", "number-invalid", 1, 8),
        ("a: 1e-99999999999999999999\n", "number-invalid", 1, 4),
        (f"a: {'9' * 5000}\n", "number-invalid", 1, 4),
        (f"{'k' * 900}: 1\n{'k' * 900}: 2\n", "key-duplicate", 2, 1),
        ('a: "\\uD800"\n', "yaml-invalid", 1, 4),
        ("- a\n", "value-invalid", 1, 1),
        ("", "value-invalid", 1, 1),
    ],
)
def test_what_a_study_file_does_not_use_is_refused_where_it_stands(
    text: str, code: str, line: int, column: int
) -> None:
    error = refused(text)
    assert (error.code, error.place) == (code, Place("study.yaml", line, column))
    assert str(error).startswith(f"study.yaml:{line}:{column}: ")
    assert len(str(error)) < 300


def test_what_is_shared_is_written_once_and_keeps_its_place() -> None:
    document = parse(
        "a: &halo {radius: 10 mm, bins: 100}\nb: {<<: *halo, bins: 50, signal: g}\nc: [*halo]\n",
        "study.yaml",
    )
    assert document["b"] == {"radius": "10 mm", "bins": 50, "signal": "g"}
    b, c = document["b"], document["c"]
    assert isinstance(b, Map) and isinstance(c, List)
    assert [str(b.places[key]) for key in b] == [
        "study.yaml:1:11",
        "study.yaml:2:16",
        "study.yaml:2:26",
    ]
    assert c == [{"radius": "10 mm", "bins": 100}]
    assert c[0] is not document["a"]  # each place has a value of its own


def test_an_error_in_a_merged_value_also_names_where_it_is_merged() -> None:
    document = parse("a: &x {r: {u: 1}}\nb: {<<: *x}\n", "study.yaml")
    a, b = document["a"], document["b"]
    assert isinstance(a, Map) and isinstance(b, Map) and isinstance(r := b["r"], Map)
    assert a.places["r"].merged is None
    assert str(b.places["r"].merged) == str(r.places["u"].merged) == "study.yaml:2:5"
    error = StudyError("value-invalid", "wrong", b.places["r"], "write 2")
    assert str(error) == "study.yaml:1:8: wrong\n    write 2; merged by << at study.yaml:2:5"


def test_an_error_in_an_aliased_value_also_names_the_alias() -> None:
    document = parse("a: &x {r: {u: 1}}\nb: *x\nc: [*x]\n", "study.yaml")
    a, b, c = document["a"], document["b"], document["c"]
    assert isinstance(a, Map) and isinstance(b, Map) and isinstance(c, List)
    assert a.places["r"].used is None
    error = StudyError("value-invalid", "wrong", b.places["r"], "write 2")
    assert str(error) == "study.yaml:1:8: wrong\n    write 2; used by *x at study.yaml:2:4"
    assert str(StudyError("value-invalid", "wrong", c.places[0])).endswith(
        "used by *x at study.yaml:3:5"
    )


def test_an_error_in_a_value_of_aliases_inside_each_other_names_the_outermost() -> None:
    document = parse("a: &x {r: 1}\nb: &y {s: *x}\nc: *y\n", "study.yaml")
    b, c = document["b"], document["c"]
    assert isinstance(b, Map) and isinstance(c, Map)
    s_of_b, s_of_c = b["s"], c["s"]
    assert isinstance(s_of_b, Map) and isinstance(s_of_c, Map)
    said = [str(StudyError("value-invalid", "wrong", s.places["r"])) for s in (s_of_b, s_of_c)]
    assert said == [
        "study.yaml:1:8: wrong\n    used by *x at study.yaml:2:11",
        "study.yaml:1:8: wrong\n    used by *y at study.yaml:3:4",
    ]


def test_a_long_chain_of_aliases_is_read_at_once() -> None:
    text = "a0: &a0 1\n" + "".join(f"a{n}: &a{n} [*a{n - 1}]\n" for n in range(1, 301))
    began = time.process_time()
    last = parse(text + "b: [*a300]\n", "study.yaml")["b"]
    assert time.process_time() - began < 1
    assert isinstance(last, List) and isinstance(last[0], List)
    used = last[0].places[0].used
    assert used is not None and used[0] == "*a300"


@pytest.mark.parametrize(
    ("text", "column"), [("a: &x 1\nb: &x 2", "2:4"), ("a: &x [1, &x 2]", "1:11")]
)
def test_an_anchor_given_twice_names_the_first(text: str, column: str) -> None:
    assert str(refused(text)) == f"study.yaml:{column}: &x is given twice, first at study.yaml:1:4"


@pytest.mark.parametrize(
    ("text", "column"), [("a: &a [*a]", 8), ("a: &a {b: *a}", 11), ("a: &a {<<: *a}", 12)]
)
def test_an_anchor_used_inside_itself_is_refused_at_the_alias(text: str, column: int) -> None:
    assert str(refused(text)) == f"study.yaml:1:{column}: *a is used inside &a itself"


def test_a_mapping_merges_the_first_of_several_and_its_own_keys_win() -> None:
    document = parse("a: {<<: [{x: 1, y: 1}, {x: 2, z: 2}], y: 3}\n", "study.yaml")
    assert document["a"] == {"x": 1, "y": 3, "z": 2}


def test_aliases_that_make_a_file_too_large_are_refused() -> None:
    text = "a: &a [1, 1, 1, 1, 1, 1, 1, 1, 1, 1]\n"
    text += "".join(
        f"{n}: &{n} [{', '.join([f'*{p}'] * 10)}]\n" for p, n in zip("abcd", "bcde", strict=True)
    )
    error = refused(text)
    assert error.code == "yaml-invalid" and "more than 100000 values" in str(error)


def test_a_mistake_found_late_names_where_it_began() -> None:
    error = refused('title: "never closed\nseed: 1\nk4opt: 1\n')
    assert error.place == Place("study.yaml", 4, 1)
    assert error.hint == "while scanning a quoted scalar, which began at study.yaml:1:8"


@pytest.mark.parametrize("text", [r'a: "\UFFFFFFFF"', f"%YAML 1.{'9' * 5000}\n---\na: 1"])
def test_what_the_yaml_library_fails_on_is_refused(text: str) -> None:
    error = refused(text)
    assert error.code == "yaml-invalid" and error.place is not None and error.place.line == 1


def test_a_key_given_twice_names_the_first() -> None:
    assert str(refused("seed: 1\nseed: 2\n")) == (
        "study.yaml:2:1: 'seed' is given twice, first at study.yaml:1:1"
    )


def test_a_file_nested_without_end_is_refused() -> None:
    assert refused("a: " + "[" * 100_000).code == "yaml-invalid"


def test_a_file_is_called_as_it_is_referenced(tmp_path: Path) -> None:
    (tmp_path / "study.yaml").write_text("k4opt: 1\n")
    document = read(tmp_path / "study.yaml", "studies/study.yaml")
    assert document == {"k4opt": 1}
    assert document.places["k4opt"].file == "studies/study.yaml"


def test_a_file_that_cannot_be_read_says_why(tmp_path: Path) -> None:
    (tmp_path / "latin.yaml").write_bytes(b"title: \xe9t\xe9\n")
    for name, words in [
        ("none.yaml", "none.yaml does not exist"),
        ("latin.yaml", "not a text file in UTF-8"),
        (".", "cannot be read: Is a directory"),
        ("a\0b", "cannot be read: "),
    ]:
        with pytest.raises(StudyError, match=words) as caught:
            read(tmp_path / name, name)
        assert caught.value.code == "file-unreadable"
