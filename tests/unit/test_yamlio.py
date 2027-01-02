"""Strict YAML: what a file says is read as people write it, or refused."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from k4opt import yamlio
from k4opt.errors import ConfigError


def read(tmp_path: Path, text: str, name: str = "p.yaml") -> object:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return yamlio.read(path, tmp_path)[0]


def test_a_file_is_its_document_and_its_source(tmp_path: Path) -> None:
    text = "name: demo\nparameters: {x: {type: continuous}}\n"
    path = tmp_path / "problems" / "p.yaml"
    path.parent.mkdir()
    path.write_text(text)
    document, source = yamlio.read(path, tmp_path)
    assert document == {"name": "demo", "parameters": {"x": {"type": "continuous"}}}
    assert (source.name, source.path) == ("problems/p.yaml", str(path))
    assert (source.bytes, source.sha256) == (len(text), hashlib.sha256(text.encode()).hexdigest())


def test_json_is_read_as_json(tmp_path: Path) -> None:
    document = {"a": [1, 0.001, None, "1e-3"]}
    assert read(tmp_path, json.dumps(document), "p.json") == document
    with pytest.raises(ConfigError, match="invalid JSON"):
        read(tmp_path, "a: 1", "p.json")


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
def test_a_number_is_read_as_people_write_it(tmp_path: Path, text: str, value: object) -> None:
    data = read(tmp_path, f"x:\n  {text}\n")
    assert isinstance(data, dict)
    found = data["x"][0] if text == "-" else data["x"]
    assert found == value and type(found) is type(value)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: 1\na: 2\n", "duplicate key 'a'"),
        ('title: "a\x01b"\n', "#x0001"),  # as pasted from a terminal
        ("day: 2026-02-30\n", "invalid timestamp"),
        ("a: [1\n", "invalid YAML"),
        ("a: !include b.yaml\n", "could not determine a constructor for the tag"),
    ],
)
def test_what_is_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        read(tmp_path, text)


def test_a_file_that_cannot_be_read(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read: No such file"):
        yamlio.read(tmp_path / "gone.yaml", tmp_path)
    (tmp_path / "p.yaml").write_bytes(b"a: \xff\n")
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        yamlio.read(tmp_path / "p.yaml", tmp_path)
