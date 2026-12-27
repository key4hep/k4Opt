"""``k4opt.yamlio.compose``: a configuration file made of several, by ``!include`` and ``!join``
in one workspace, as plain data with where each of its parts was written; and what it refuses,
naming the file, the line and the includes that lead there."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from k4opt import yamlio
from k4opt.errors import ConfigError
from k4opt.workspace import ROOT_MARKER
from k4opt.yamlio import CompositionError, compose


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """An empty workspace root."""
    path = tmp_path / "space"
    path.mkdir()
    (path / ROOT_MARKER).touch()
    return path


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def refused(entry: Path, root: Path) -> str:
    with pytest.raises(CompositionError) as caught:
        compose(entry, root)
    assert isinstance(caught.value, ConfigError)
    return str(caught.value)


def test_a_control_character_is_an_error_of_the_file_that_holds_it(root: Path) -> None:
    write(root, "b.yaml", 'title: "a\x01b"\n')  # as pasted from a terminal
    entry = write(root, "a.yaml", "x: !include b.yaml\n")
    message = refused(entry, root)
    assert "b.yaml: invalid YAML" in message and "#x0001" in message


# --- what it composes ----------------------------------------------------------------------------


def test_a_file_without_tags_is_its_document_and_its_only_source(root: Path) -> None:
    text = "name: demo\nparameters: {x: {type: continuous}}\n"
    entry = write(root, "problems/p.yaml", text)
    composed = compose(entry, root)
    assert composed.data == {"name": "demo", "parameters": {"x": {"type": "continuous"}}}
    (source,) = composed.sources
    assert source.name == "problems/p.yaml"  # by its path from the root
    assert source.path == str(entry.absolute())
    assert source.bytes == len(text.encode())
    assert source.sha256 == hashlib.sha256(text.encode()).hexdigest()


def test_an_include_stands_for_the_content_of_its_file_relative_to_the_root(root: Path) -> None:
    write(root, "samples/pi0.yaml", "pi0:\n  generation: {particle: pi0}\n")
    write(root, "parameters/cell.yaml", "type: continuous\nunit: mm\n")
    entry = write(
        root,
        "problems/p.yaml",
        "samples: !include samples/pi0.yaml\nparameters:\n  cell: !include parameters/cell.yaml\n",
    )
    composed = compose(entry, root)
    assert composed.data == {
        "samples": {"pi0": {"generation": {"particle": "pi0"}}},
        "parameters": {"cell": {"type": "continuous", "unit": "mm"}},
    }
    assert [s.name for s in composed.sources] == [
        "problems/p.yaml",
        "samples/pi0.yaml",
        "parameters/cell.yaml",
    ]


def test_includes_are_followed_to_any_depth_each_relative_to_the_root(root: Path) -> None:
    write(root, "c/leaf.yaml", "[1, 2]\n")
    write(root, "b/middle.yaml", "leaf: !include c/leaf.yaml\n")
    entry = write(root, "a/top.yaml", "middle: !include b/middle.yaml\n")
    composed = compose(entry, root)
    assert composed.data == {"middle": {"leaf": [1, 2]}}
    assert composed.includes == (("a/top.yaml", "b/middle.yaml"), ("b/middle.yaml", "c/leaf.yaml"))


def test_a_file_included_twice_is_read_once_and_a_source_once(root: Path) -> None:
    write(root, "unit.yaml", "{value: 1, unit: GeV}\n")
    entry = write(root, "p.yaml", "a: !include unit.yaml\nb: !include unit.yaml\n")
    composed = compose(entry, root)
    assert composed.data == {"a": {"value": 1, "unit": "GeV"}, "b": {"value": 1, "unit": "GeV"}}
    assert composed.data["a"] is not composed.data["b"]  # plain data, nothing shared
    assert [s.name for s in composed.sources] == ["p.yaml", "unit.yaml"]
    assert composed.includes == (("p.yaml", "unit.yaml"),)


def test_a_file_included_under_two_names_is_a_source_under_each(root: Path) -> None:
    write(root, "unit.yaml", "{value: 1, unit: GeV}\n")
    (root / "alias.yaml").symlink_to("unit.yaml")  # in the workspace: the same file
    entry = write(root, "p.yaml", "a: !include unit.yaml\nb: !include alias.yaml\n")
    composed = compose(entry, root)
    assert composed.data == {"a": {"value": 1, "unit": "GeV"}, "b": {"value": 1, "unit": "GeV"}}
    assert [s.name for s in composed.sources] == ["p.yaml", "unit.yaml", "alias.yaml"]
    assert composed.sources[1].sha256 == composed.sources[2].sha256


def test_join_puts_lists_one_after_another(root: Path) -> None:
    write(root, "a.yaml", "[1, 2]\n")
    entry = write(root, "p.yaml", "items: !join [!include a.yaml, [3], !include a.yaml]\n")
    assert compose(entry, root).data == {"items": [1, 2, 3, 1, 2]}


def test_join_puts_mappings_side_by_side_in_order(root: Path) -> None:
    write(root, "parameters/geometry.yaml", "cell: {type: continuous}\n")
    write(root, "parameters/pandora.yaml", "threshold: {type: continuous}\n")
    entry = write(
        root,
        "p.yaml",
        "parameters: !join\n"
        "  - !include parameters/geometry.yaml\n"
        "  - !include parameters/pandora.yaml\n"
        "  - {extra: {type: integer}}\n",
    )
    parameters = compose(entry, root).data["parameters"]  # type: ignore[index]
    assert list(parameters) == ["cell", "threshold", "extra"]


def test_a_key_two_joined_mappings_give_is_refused_naming_both(root: Path) -> None:
    write(root, "a.yaml", "x: 1\n")
    write(root, "b.yaml", "x: 2\n")
    entry = write(root, "p.yaml", "top:\n  m: !join [!include a.yaml, !include b.yaml]\n")
    message = refused(entry, root)
    assert message.startswith("p.yaml, line 2: !join: 'x' is given by a.yaml and by b.yaml")
    assert "one place only" in message


def test_a_key_given_by_an_included_and_a_written_mapping_is_refused(root: Path) -> None:
    write(root, "a.yaml", "x: 1\n")
    entry = write(root, "p.yaml", "m: !join [!include a.yaml, {x: 2}]\n")
    assert "'x' is given by a.yaml and by item 1 of !join at p.yaml, line 1" in refused(entry, root)


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ("[[1], {a: 1}]", "all of one kind, not dict, list"),
        ("[1, 2]", "not int"),
        ("[]", "at least"),
    ],
)
def test_join_takes_lists_or_mappings_of_one_kind(root: Path, items: str, expected: str) -> None:
    entry = write(root, "p.yaml", f"m: !join {items}\n")
    assert expected in refused(entry, root)


def test_join_takes_a_list_of_what_it_joins(root: Path) -> None:
    entry = write(root, "p.yaml", "m: !join {a: 1}\n")
    assert "!join takes a list of what it joins" in refused(entry, root)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1e-3", 0.001),
        ("1e3", 1000.0),
        ("1.0E3", 1000.0),
        ("-.5", -0.5),
        ("5.", 5.0),
        ("010", 10),  # not 8, as PyYAML reads it
        ("+7", 7),
        ("0x1F", 31),
        ("0o17", 15),
        ("-.inf", float("-inf")),
        # no numbers: a text, not 90, 3600.5 and 1000
        ("1:30", "1:30"),
        ("1:00:00.5", "1:00:00.5"),
        ("1_000", "1_000"),
        ("1e", "1e"),
        ("1.2.3", "1.2.3"),
        (".", "."),
        ("-", None),  # an empty item of a list
        ("'1e-3'", "1e-3"),
    ],
)
def test_a_number_is_read_as_people_write_it(root: Path, text: str, value: object) -> None:
    data = compose(write(root, "p.yaml", f"x:\n  {text}\n"), root).data
    assert isinstance(data, dict)
    read = data["x"]
    if text == "-":
        read = read[0]
    assert read == value and type(read) is type(value)


def test_what_is_dumped_reads_back_the_same(root: Path) -> None:
    document = {
        "texts": ["1e-3", "010", "1:30", "1_000", "true", "10", "é"],
        "numbers": [1e-3, 1e-7, 1e22, 10, -3, 0.5, float("inf")],
        "others": [True, None],
    }
    data = compose(write(root, "p.yaml", yamlio.dump(document)), root).data
    assert data == document
    assert isinstance(data, dict)
    assert [type(n) for n in data["numbers"]] == [type(n) for n in document["numbers"]]


def test_aliases_are_expanded_as_plain_data(root: Path) -> None:
    entry = write(root, "p.yaml", "a: &gun {particle: pi0}\nb: *gun\n")
    data = compose(entry, root).data
    assert data == {"a": {"particle": "pi0"}, "b": {"particle": "pi0"}}


# --- where each part was written -----------------------------------------------------------------


def test_each_mapping_and_list_knows_its_file_and_line(root: Path) -> None:
    write(root, "samples/pi0.yaml", "# the pi0\npi0:\n  generation:\n    particle: pi0\n")
    entry = write(root, "p.yaml", "name: x\nsamples: !include samples/pi0.yaml\nlist: [1]\n")
    composed = compose(entry, root)
    assert composed.origin("samples.pi0.generation.particle") == ("samples/pi0.yaml", 4)
    assert composed.origin("samples.pi0") == ("samples/pi0.yaml", 3)
    assert composed.origin("list[0]") == ("p.yaml", 3)
    assert composed.origin("name") == ("p.yaml", 1)  # the top level's
    assert composed.located("samples.pi0.generation") == " (in samples/pi0.yaml, line 4)"
    assert composed.located("list") == ""  # the entry needs no saying
    assert composed.located(None) == ""


def test_the_items_of_joined_lists_are_where_their_own_file_wrote_them(root: Path) -> None:
    write(root, "a.yaml", "- {x: 1}\n- {x: 2}\n")
    write(root, "b.yaml", "# b\n- {y: 1}\n")
    entry = write(root, "p.yaml", "items: !join [!include a.yaml, !include b.yaml]\n")
    composed = compose(entry, root)
    assert composed.data == {"items": [{"x": 1}, {"x": 2}, {"y": 1}]}
    assert composed.origin("items[0].x") == ("a.yaml", 1)
    assert composed.origin("items[1].x") == ("a.yaml", 2)
    assert composed.origin("items[2].y") == ("b.yaml", 2)  # not a.yaml's item 0
    assert composed.located("items[2]") == " (in b.yaml, line 2)"


# --- what it refuses -----------------------------------------------------------------------------


def test_a_cycle_of_includes_is_refused_with_the_chain(root: Path) -> None:
    write(root, "b.yaml", "back: !include a.yaml\n")
    write(root, "a.yaml", "next: !include b.yaml\n")
    message = refused(root / "a.yaml", root)
    assert message.splitlines() == [
        "a.yaml: included again by what it includes: a.yaml -> b.yaml -> a.yaml",
        "  included at b.yaml, line 1",
        "  included at a.yaml, line 1",
    ]


def test_a_file_that_includes_itself_is_a_cycle(root: Path) -> None:
    entry = write(root, "p.yaml", "me: !include p.yaml\n")
    assert "included again by what it includes: p.yaml -> p.yaml" in refused(entry, root)


def test_a_control_character_is_refused_by_its_place(root: Path) -> None:
    entry = write(root, "p.yaml", "name: a\bb\n")
    assert "p.yaml: invalid YAML: unacceptable character #x0008" in refused(entry, root)


def test_a_recursive_alias_is_refused(root: Path) -> None:
    entry = write(root, "p.yaml", "a: &x\n  b: *x\n")
    message = refused(entry, root)
    assert message.startswith("p.yaml, line 1: a.b: a YAML alias refers to a value that contains")


def test_a_document_that_expands_beyond_the_bound_is_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # aliases of aliases: each level ten times the one below
    lines = ["l0: &l0 [0, 0, 0, 0, 0, 0, 0, 0, 0, 0]"]
    lines += [f"l{i}: &l{i} [{', '.join([f'*l{i - 1}'] * 10)}]" for i in range(1, 4)]
    entry = write(root, "p.yaml", "\n".join(lines) + "\n")
    assert compose(entry, root).data is not None  # some 11,000 values: within the bound
    monkeypatch.setattr(yamlio, "MAX_NODES", 5_000)
    message = refused(entry, root)
    assert message == (
        "p.yaml: the document holds more than 5000 values once its aliases and includes are "
        "expanded"
    )


def test_the_bound_counts_what_includes_bring(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(root, "big.yaml", "[" + ", ".join(["1"] * 50) + "]\n")
    entry = write(root, "p.yaml", "a: !include big.yaml\nb: !include big.yaml\n")
    monkeypatch.setattr(yamlio, "MAX_NODES", 80)
    assert "more than 80 values" in refused(entry, root)


@pytest.mark.parametrize(
    "merged",
    ["!include f.yaml", "!join [{a: 1}, {b: 2}]", "*b"],
    ids=["include", "join", "alias"],
)
def test_a_merge_key_is_refused(root: Path, merged: str) -> None:
    write(root, "f.yaml", "y: 2\n")
    entry = write(root, "p.yaml", f"base: &b {{x: 1}}\nm:\n  <<: {merged}\n  x: 1\n")
    message = refused(entry, root)
    assert "'<<' (a YAML merge key) is not read" in message and "use !join" in message
    assert "line 3" in message


def test_nested_merges_are_refused_before_they_grow(root: Path) -> None:
    # each level merges the one below twice: 2**30 keys from a few lines, were they expanded
    lines = ["l0: &l0 {k: 1}"] + [
        f"l{level}: &l{level} {{<<: [*l{level - 1}, *l{level - 1}], k{level}: 1}}"
        for level in range(1, 31)
    ]
    entry = write(root, "p.yaml", "\n".join(lines) + "\n")
    assert "'<<' (a YAML merge key) is not read" in refused(entry, root)


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("../outside.yaml", "must not go up with '..'"),
        ("a/../b.yaml", "must not go up with '..'"),
        ("/etc/hosts", "must be a path relative to the workspace root"),
        ("~/x.yaml", "must be a path relative to the workspace root"),
        ("$HOME/x.yaml", "must be a path relative to the workspace root"),
        ("missing.yaml", "no such file in the workspace"),
    ],
)
def test_an_include_is_a_file_of_the_workspace_named_from_its_root(
    root: Path, reference: str, expected: str
) -> None:
    entry = write(root, "problems/p.yaml", f"name: x\nsamples: !include {reference}\n")
    message = refused(entry, root)
    assert message.startswith(f"problems/p.yaml, line 2: !include {reference}: ")
    assert expected in message


def test_an_include_names_one_path(root: Path) -> None:
    entry = write(root, "p.yaml", "a: !include [f.yaml]\n")
    assert "!include takes one path" in refused(entry, root)


def test_an_include_of_a_number_names_the_file_so_called(root: Path) -> None:
    entry = write(root, "p.yaml", "a: !include 3\n")
    # a scalar is read as the text it is written as: "3" names no file of the workspace
    assert "!include 3: no such file in the workspace" in refused(entry, root)


def test_an_include_linked_out_of_the_workspace_is_refused(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("x: 1\n")
    (root / "linked.yaml").symlink_to(outside)
    entry = write(root, "p.yaml", "a: !include linked.yaml\n")
    message = refused(entry, root)
    assert message.startswith("p.yaml, line 1: !include linked.yaml: ")
    assert "outside the workspace" in message


def test_an_include_of_another_workspace_nested_in_the_root_is_refused(root: Path) -> None:
    write(root, "vendor/.k4opt-root", "")
    write(root, "vendor/samples.yaml", "x: 1\n")
    entry = write(root, "p.yaml", "a: !include vendor/samples.yaml\n")
    assert "belongs to the workspace" in refused(entry, root)


def test_an_error_in_an_included_file_names_it_its_line_and_the_includes_that_lead_there(
    root: Path,
) -> None:
    write(root, "samples/inner.yaml", "x: 1\ny: !include ../up.yaml\n")
    write(root, "samples/pi0.yaml", "# pi0\npi0: !include samples/inner.yaml\n")
    entry = write(root, "problems/p.yaml", "name: x\n\nsamples: !include samples/pi0.yaml\n")
    message = refused(entry, root)
    lines = message.splitlines()
    assert lines[0].startswith("samples/inner.yaml, line 2: !include ../up.yaml: must not go up")
    assert lines[1:] == [
        "  included at samples/pi0.yaml, line 2",
        "  included at problems/p.yaml, line 3",
    ]


def test_invalid_yaml_in_an_included_file_names_that_file(root: Path) -> None:
    write(root, "broken.yaml", "a: [1, 2\n")
    entry = write(root, "p.yaml", "a: !include broken.yaml\n")
    message = refused(entry, root)
    assert message.startswith("broken.yaml: invalid YAML")
    assert message.endswith("included at p.yaml, line 1")


def test_a_key_given_twice_in_an_included_file_is_refused(root: Path) -> None:
    write(root, "twice.yaml", "x: 1\nx: 2\n")
    entry = write(root, "p.yaml", "a: !include twice.yaml\n")
    message = refused(entry, root)
    assert message.startswith("twice.yaml: invalid YAML") and "duplicate key" in message


def test_an_included_file_that_is_not_utf8_is_refused(root: Path) -> None:
    (root / "latin.yaml").write_bytes(b"x: \xe9\n")
    entry = write(root, "p.yaml", "a: !include latin.yaml\n")
    assert refused(entry, root).startswith("latin.yaml: not valid UTF-8")


def test_a_missing_entry_is_refused(root: Path) -> None:
    assert refused(root / "none.yaml", root).endswith("none.yaml: file not found")


def test_composition_executes_nothing(root: Path, tmp_path: Path) -> None:
    sentinel = tmp_path / "ran"
    entry = write(
        root,
        "p.yaml",
        f"a: !!python/object/apply:os.system ['touch {sentinel}']\n",
    )
    assert "invalid YAML" in refused(entry, root)
    assert not sentinel.exists()


def test_includes_nested_too_deep_are_refused(root: Path) -> None:
    depth = yamlio.MAX_DEPTH
    for level in range(depth):
        write(root, f"f{level}.yaml", f"next: !include f{level + 1}.yaml\n")
    write(root, f"f{depth}.yaml", "end: 1\n")
    entry = write(root, "p.yaml", "start: !include f1.yaml\n")  # as deep as may be
    assert compose(entry, root).data is not None
    deeper = write(root, "q.yaml", "start: !include f0.yaml\n")
    message = refused(deeper, root)
    assert f"includes are nested more than {depth} deep" in message
    assert message.startswith(f"f{depth - 1}.yaml, line 1: !include f{depth}.yaml")


def test_an_entry_of_another_workspace_is_not_read_against_this_root(
    root: Path, tmp_path: Path
) -> None:
    # its references would be read against a root it does not belong to
    other = tmp_path / "other"
    other.mkdir()
    (other / ROOT_MARKER).touch()
    write(root, "samples.yaml", "pi0: {}\n")
    entry = write(other, "p.yaml", "samples: !include samples.yaml\n")
    message = refused(entry, root)
    assert "entry:" in message and "outside the workspace" in message
    inner = root / "nested"
    inner.mkdir()
    (inner / ROOT_MARKER).touch()  # a workspace of its own, inside this one
    assert "entry:" in refused(write(inner, "p.yaml", "a: 1\n"), root)
    assert compose(write(root, "p.yaml", "a: 1\n"), root).data == {"a": 1}
