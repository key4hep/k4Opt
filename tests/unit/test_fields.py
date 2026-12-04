"""``k4opt.fields``: the readers of a configuration document's values, each failing with where
the value is, in the error class of the document's kind."""

from __future__ import annotations

import math
from typing import Any

import pytest

from k4opt.errors import ConfigError
from k4opt.fields import Fields, is_number, join, show


class DocumentError(ConfigError):
    """The error of a kind of document of the tests."""


FIELDS = Fields(DocumentError)


def failure(read: Any, *args: Any, **kwargs: Any) -> DocumentError:
    with pytest.raises(DocumentError) as caught:
        read(*args, **kwargs)
    return caught.value


def test_an_error_says_where_and_holds_the_place() -> None:
    error = FIELDS.fail("parameters.x.bounds", "must be a list")
    assert isinstance(error, DocumentError) and isinstance(error, ConfigError)
    assert str(error) == "parameters.x.bounds: must be a list"
    assert error.path == "parameters.x.bounds"
    top = FIELDS.fail("", "unknown key(s)")
    assert str(top) == "top level: unknown key(s)" and top.path == ""


def test_join_and_show() -> None:
    assert join("", "samples") == "samples" and join("samples", "pi0") == "samples.pi0"
    assert show("x") == "'x'"
    long = show("y" * 100)
    assert len(long) == 60 and long.endswith("...")


@pytest.mark.parametrize(
    ("value", "number"), [(1, True), (1.5, True), (True, False), ("1", False), (None, False)]
)
def test_a_boolean_is_no_number(value: object, number: bool) -> None:
    assert is_number(value) is number


def test_a_mapping_has_string_keys_of_those_allowed_and_those_required() -> None:
    allowed = ("name", "type", "unit")
    given = {"name": "x", "type": "continuous"}
    assert FIELDS.mapping(given, "parameters.x", allowed, ("name",)) is given
    error = failure(FIELDS.mapping, [1], "parameters.x", allowed)
    assert str(error) == "parameters.x: must be a mapping, got list"
    error = failure(FIELDS.mapping, {1: "x"}, "parameters.x", allowed)
    assert str(error) == "parameters.x: keys must be strings, got 1"
    error = failure(FIELDS.mapping, {"bounds": [1, 2]}, "parameters.x", allowed)
    assert str(error) == (
        "parameters.x: unknown key(s) ['bounds']; allowed: ['name', 'type', 'unit']"
    )
    error = failure(FIELDS.mapping, {"unit": "mm"}, "parameters.x", allowed, ("name", "type"))
    assert str(error) == "parameters.x: missing required key(s) ['name', 'type']"
    assert error.path == "parameters.x"


def test_a_sequence_is_a_list_or_a_tuple() -> None:
    assert FIELDS.sequence((1, 2), "a") == [1, 2]
    assert str(failure(FIELDS.sequence, "ab", "a")) == "a: must be a list, got str"


def test_text_is_not_blank_and_a_scalar_where_text_belongs_is_told_to_be_quoted() -> None:
    assert FIELDS.text("x", "name") == "x"
    assert str(failure(FIELDS.text, "  ", "name")) == (
        "name: must be a non-empty string, got a blank string"
    )
    assert str(failure(FIELDS.text, 1.5, "name")) == (
        "name: must be a non-empty string, got float 1.5; quote it if it is text"
    )
    assert str(failure(FIELDS.text, [1], "name")) == "name: must be a non-empty string, got list"
    assert str(failure(FIELDS.text, None, "name")) == (
        "name: must be a non-empty string, got NoneType"
    )


def test_optional_text_and_a_title_of_one_line() -> None:
    assert FIELDS.optional_text({}, "name", "") is None
    assert FIELDS.optional_text({"name": "x"}, "name", "") == "x"
    assert FIELDS.title({"title": "ECAL cell size"}, "parameters.x") == "ECAL cell size"
    assert FIELDS.title({}, "parameters.x") is None
    for title in ("two\nlines", "ends with a break\n"):
        error = failure(FIELDS.title, {"title": title}, "parameters.x")
        assert str(error).startswith("parameters.x.title: must be one line")
        assert error.path == "parameters.x.title"


def test_a_number_is_finite_and_no_boolean() -> None:
    assert FIELDS.number(3, "n") == 3 and FIELDS.number(2.5, "n") == 2.5
    assert str(failure(FIELDS.number, True, "n")) == "n: must be a number, got bool True"
    assert str(failure(FIELDS.number, "3", "n")) == "n: must be a number, got str '3'"
    for value in (math.inf, -math.inf, math.nan):
        assert str(failure(FIELDS.number, value, "n")).startswith("n: must be finite")
    assert FIELDS.number(10**400, "n") == 10**400  # an integer is always finite


def test_seconds_are_positive_and_held_by_a_float() -> None:
    assert FIELDS.seconds(30, "timeout") == 30 and FIELDS.seconds(0.5, "timeout") == 0.5
    for value in (0, -1, 10**400):
        error = failure(FIELDS.seconds, value, "timeout")
        assert str(error).startswith("timeout: must be a positive number of seconds")


def test_an_integer_is_no_boolean_and_may_have_a_minimum() -> None:
    assert FIELDS.integer(3, "trials", minimum=1) == 3
    assert str(failure(FIELDS.integer, True, "trials")) == (
        "trials: must be an integer, got bool True"
    )
    assert str(failure(FIELDS.integer, 2.0, "trials")) == (
        "trials: must be an integer, got float 2.0"
    )
    assert str(failure(FIELDS.integer, 0, "trials", minimum=1)) == "trials: must be >= 1, got 0"


def test_a_choice_is_one_of_those_allowed() -> None:
    allowed = ("minimize", "maximize")
    assert FIELDS.choice("minimize", "direction", allowed) == "minimize"
    assert str(failure(FIELDS.choice, "min", "direction", allowed)) == (
        "direction: must be one of ['minimize', 'maximize'], got 'min'"
    )
    assert "got 1" in str(failure(FIELDS.choice, 1, "direction", allowed))


def test_each_kind_of_document_raises_its_own_error() -> None:
    class OtherError(ConfigError):
        pass

    with pytest.raises(OtherError):
        Fields(OtherError).integer("x", "n")
