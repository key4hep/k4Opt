"""Strict YAML loading, shared by the components that read YAML files.

``yaml.load(text, Loader=UniqueKeyLoader)`` is ``yaml.safe_load`` that rejects duplicate mapping
keys (PyYAML silently keeps the last one, so a repeated key would drop part of what was written)
and reads numbers as people write them: PyYAML follows YAML 1.1, where ``1e-3`` is a text, ``010``
is 8 and ``1:30`` is 90. :func:`dump` writes a document that reads back the same.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from k4opt.errors import ConfigError

_INT, _FLOAT = "tag:yaml.org,2002:int", "tag:yaml.org,2002:float"
# the numbers of YAML 1.2, in its order: what matches neither is a text
_NUMBERS = (
    (_INT, re.compile(r"(?:[-+]?[0-9]+|0x[0-9a-fA-F]+|0o[0-7]+)$")),
    (
        _FLOAT,
        re.compile(
            r"(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
            r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
        ),
    ),
)


class UniqueKeyLoader(yaml.SafeLoader):
    """``yaml.SafeLoader`` that reads the numbers of YAML 1.2 (``1e-3``, ``010`` as 10) and raises
    :class:`yaml.YAMLError` for a duplicate mapping key, and for a value PyYAML recognizes but
    cannot construct (``2026-02-30``, ``!!int abc``), where the base class lets the constructor's
    own exception escape."""

    yaml_implicit_resolvers = {
        first: [(tag, pattern) for tag, pattern in resolvers if tag not in (_INT, _FLOAT)]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def construct_int(self, node: yaml.ScalarNode) -> int:
        text = str(self.construct_scalar(node))
        return int(text, 0) if text.startswith(("0x", "0o")) else int(text)

    def construct_object(self, node: yaml.Node, deep: bool = False) -> Any:
        try:
            return super().construct_object(node, deep)
        except yaml.YAMLError:
            raise
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            kind = node.tag.rpartition(":")[2]
            value = f" {node.value!r}" if isinstance(node, yaml.ScalarNode) else ""
            raise yaml.constructor.ConstructorError(
                None, None, f"invalid {kind}{value}: {exc}", node.start_mark
            ) from exc

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue  # `<<: *anchor` is expanded by the base class; explicit keys win
            # some PyYAML stubs leave `node` unannotated, which strict mypy calls untyped
            construct = cast(Callable[..., Any], self.construct_object)
            key = construct(key_node, deep=True)
            if isinstance(key, Hashable):
                if key in seen:
                    raise yaml.YAMLError(
                        f"duplicate key {key!r} (line {key_node.start_mark.line + 1})"
                    )
                seen.add(key)
        return super().construct_mapping(node, deep)  # rejects unhashable keys itself


class _Dumper(yaml.SafeDumper):
    """``yaml.SafeDumper`` that also quotes a text :class:`UniqueKeyLoader` would read as a number
    (``'1e-3'``); it quotes those of YAML 1.1 already, for any other reader."""


UniqueKeyLoader.add_constructor(_INT, UniqueKeyLoader.construct_int)
for _tag, _pattern in _NUMBERS:
    for _class in (UniqueKeyLoader, _Dumper):
        _class.add_implicit_resolver(_tag, _pattern, list("-+.0123456789"))


@dataclass(frozen=True, slots=True)
class Source:
    """A file that was read: its ``name``, relative to the workspace, where it is (``path``,
    absolute: a location), its size and SHA-256."""

    name: str
    path: str
    bytes: int
    sha256: str


def read(path: Path, root: Path) -> tuple[object, Source]:
    """The document in the file ``path`` (YAML, or JSON if it is called ``.json``), and what file
    that was, in the workspace ``root``. Raises :class:`~k4opt.errors.ConfigError`."""
    name = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        document = json.loads(text) if path.suffix == ".json" else _loaded(text)
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path}: not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"{path}: cannot read: {exc.strerror or exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    except ValueError as exc:
        raise ConfigError(f"{path}: invalid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ConfigError(f"{path}: nested too deeply") from exc
    return document, Source(name, str(path.absolute()), len(raw), hashlib.sha256(raw).hexdigest())


def _loaded(text: str) -> object:
    return yaml.load(text, Loader=UniqueKeyLoader)  # a SafeLoader
