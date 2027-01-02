"""What of a study is never published: what looks like a secret, and the paths of the machine it
ran on (``k4opt publish``).

What looks like a secret is found by the rules of :mod:`k4opt.credentials`, and so is a value under
a key that names a credential (``password: hunter2``), which no text of it says alone. A text that a
program or a measurement wrote, why a candidate ended as it did (``why``) or a task's ``message``,
is published as a note when it looks like it holds a secret: its author cannot change it, and
nothing is decided by it. What looks like a secret anywhere else, such as a setting in the study,
stops the publication: the author removes it. Each absolute path outside :data:`PUBLIC`, or
with ``..`` in it, is published as its last part (``…/m.py:16``), also in the address of a file on
EOS (``root://``, ``https://``, ``davs://``): where a file is on the machine of the run says who ran
it, and is of no use to anyone else. Files of the public EOS (``/eos/experiment/...`` and
``/eos/opendata/...``, on any server) are public data, and are published as they are. The name of
the account of the machine is replaced wherever it is part of a path or stands before ``@``, except
in what the author wrote (:data:`WRITTEN`).
"""

from __future__ import annotations

import contextlib
import functools
import getpass
import json
import os
import re
from collections.abc import Callable, Sequence

import yaml

from k4opt.credentials import names_credential, secrets_in
from k4opt.errors import K4OptError

PUBLIC = ("/cvmfs/", "/eos/experiment/", "/eos/opendata/")
"""Where a path is the same for everyone, and is published as it is (unless ``..`` leads out)."""
_PUBLIC_REMOTE = re.compile(
    r"\b(?:x?roots?|davs?|https?)://eospublic\.cern\.ch/([^\s\"'`,;|)\]}<>]*)"
)
"""The address of a file of the public EOS, published as it is if its path is public."""
SAID = ("why", "message")
"""The keys of what programs and measurements wrote, which is withheld if it holds a secret."""
WITHHELD = "[withheld: it looks like it holds {what}]"
KEYED = "a secret, by the key it is under"
"""What a value under a key that names a credential looks like it holds."""

# where a path may start in text: at its start, after a space, a quote or backtick, =, an opening
# bracket, a comma, a colon, ; or |, the > of a tag, after -I or -L, or after the // of an address
# (file:///home); so not in "../data/x", "a/b", "1/mm", "[%/sqrt(GeV)]", "${K4GEO}/x" or the path
# of a web address
_START = r"(?:^|(?<=[\s\"'`=(\[{,:;|>])|(?<=-I)|(?<=-L)|(?<=//))"
# up to a space, a quote, a closing bracket, ... or the : before the next path of a list
# (PATH=/a/b:/home/u/bin)
_REST = r"(?:[^\s\"'`,;:|)\]}<>]|:(?!/))*"
# a path of two parts or more ("10 /cm" is none)
_ABSOLUTE = re.compile(_START + r"/[\w.+-]+/[\w.+-]" + _REST)
# a path in a place people keep their own files in
_PRIVATE = re.compile(
    _START + r"/(?:afs|eos|home|tmp|Users|global|pscratch|pnfs|scratch|data|work)/" + _REST
)
# either, in one pass: a path cut is not read again (/a/b:…/c)
_PATH = re.compile(f"{_PRIVATE.pattern}|{_ABSOLUTE.pattern}")
# the path of a file read over XRootD, wherever it is: root://host//path, also root://host/path;
# and over HTTP or WebDAV from EOS (https://eosuser.cern.ch//eos/...,
# davs://eosuser.cern.ch:443/eos). An account before the host (root://name@host//path) is left out.
_REMOTE = re.compile(
    r"(?:(?<=root://)|(?<=roots://)|(?<=xroot://)|(?<=xroots://))"
    r"(?:[^/\s\"'`@]+@)?([^/\s\"'`]+)/(/?[^\s\"'`,;|)\]}<>]+)"
    r"|(?:(?<=http://)|(?<=https://)|(?<=dav://)|(?<=davs://))"
    r"(?:[^/\s\"'`@]+@)?(eos[\w.-]*(?::\d+)?)/(/?[^\s\"'`,;|)\]}<>]+)"
)
# the home directory of an account, its last part the account's name: /home/NAME, /home/N/NAME
# (so /home/N is none), /Users/NAME, /afs/CELL/user/N/NAME, /global/homes/N/NAME; and on EOS,
# /eos/user/N/NAME, /eos/home-N/NAME
_HOME = re.compile(
    r"/?(?:home/(?:\w/)?[A-Za-z_][\w-]+"
    r"|(?:Users|afs/[^/]+/user/\w|global/homes/\w)/[A-Za-z_][\w-]*)"
)
_EOS_HOME = re.compile(r"/?eos/(?:user/|home-)\w/[A-Za-z_][\w-]*")
# what may follow a path in a sentence or a message: a line number, punctuation
_AFTER = re.compile(r"(.*?)((?::\d+)*[.:!?]*)", re.DOTALL)
# what the name of the machine's account is not replaced in: public paths and web addresses
_PUBLIC_TEXT = re.compile(r"/cvmfs/\S*|/eos/(?:experiment|opendata)/\S*|\b[a-z][a-z0-9+.-]*://\S*")
KEPT = ("xpath",)
"""Keys whose texts are XPaths (/lccdd/define/...), whose steps look like paths: only what they
compare with, in quotes, is cut (``[@ref='…/x.xml']``); so is the ``name`` of a changed value of
the commands (``values``, :func:`cleaned` with ``xpaths``)."""
WRITTEN = ("title", "description", "authors")
"""Keys of what the author wrote, in which only paths are cut: a name before ``@`` is an email
address the author gave (``J. Doe (jdoe@cern.ch)``)."""
_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"")


class SecretError(K4OptError):
    """What would be published looks like it holds a secret, where it cannot be withheld."""


def secret(data: bytes) -> str | None:
    """What ``data`` looks like it holds, such as ``a GitHub token``; ``None`` if nothing."""
    found = secrets_in(data)
    return " and ".join(what for what, _, _ in found) if found else None


def keyed(key: str | None, value: object) -> bool:
    """Whether ``value`` is a credential by the ``key`` it is under: a key that names one
    (:func:`~k4opt.credentials.names_credential`), and a value that is no empty text, nor refers to
    one elsewhere (a path, ``${HF_TOKEN}``, ``~/.token``)."""
    if key is None or isinstance(value, bool) or not isinstance(value, (str, int)):
        return False
    text = str(value).strip()
    return bool(text) and not text.startswith(("/", "$", "~")) and names_credential(key)


def keyed_in(name: str, data: bytes) -> bool:
    """Whether the file ``name``, a YAML or JSON file, holds a credential by the key it is under
    (:func:`keyed`); no other file does."""
    if not name.endswith((".yaml", ".yml", ".json")):
        return False
    try:
        documents = [json.loads(data)] if name.endswith(".json") else list(yaml.safe_load_all(data))
    except (yaml.YAMLError, ValueError):
        return False
    return any(_keyed_within(each, None) for each in documents)


def _keyed_within(value: object, key: str | None) -> bool:
    if isinstance(value, dict):
        return any(_keyed_within(item, str(name)) for name, item in value.items())
    if isinstance(value, list):
        return any(_keyed_within(item, key) for item in value)
    return keyed(key, value)


def accounts() -> tuple[str, ...]:
    """The names of the account of this machine: the user's, and the last part of the home
    directory; none shorter than three letters, or ``root``, which are parts of other paths."""
    found = {os.path.basename(os.path.normpath(os.path.expanduser("~")))}
    with contextlib.suppress(KeyError, OSError):
        found.add(getpass.getuser())
    return tuple(sorted(name for name in found if len(name) >= 3 and name != "root"))


def is_public(path: str) -> bool:
    """Whether the absolute ``path`` is the same for everyone (:data:`PUBLIC`): no ``..`` in it
    leads out (``/cvmfs/../home/...``)."""
    return path.startswith(PUBLIC) and ".." not in path.split("/")


def home_of(path: str) -> bool:
    """Whether the directory ``path`` is the home directory of an account, ``~`` (see
    :data:`_HOME`), or that of this machine's."""
    if not path.strip("/"):
        return False
    path = os.path.normpath(path)
    return bool(_HOME.fullmatch(path)) or path == os.path.normpath(os.path.expanduser("~"))


def is_home(path: str) -> bool:
    """Whether the directory ``path`` is the home of an account (:func:`home_of`, also on EOS), or
    is named after the account of this machine: its last part would say who ran it."""
    name = path.rstrip("/")
    return home_of(path) or bool(_EOS_HOME.fullmatch(name)) or os.path.basename(name) in accounts()


def last_part(path: str) -> str:
    """What the path ``path`` is called in public: its last part, ``home`` for the home of an
    account."""
    return "home" if is_home(path) else path.rstrip("/").rpartition("/")[2]


@functools.cache
def _account(names: tuple[str, ...]) -> re.Pattern[str] | None:
    if not names:
        return None
    named = "|".join(re.escape(name) for name in names)
    return re.compile(
        rf"(?<![\w.-])(?:{named})(?=[/@])|(?<=/)(?:{named})(?![\w.-])"  # jbeirer@CERN.CH
    )


def without_paths(text: str, account: bool = True) -> str:
    """``text`` with each absolute path outside :data:`PUBLIC` as its last part, and, if
    ``account``, the name of the account of this machine as ``home`` wherever it is a part of a
    path or stands before ``@``; the addresses of files of the public EOS as they are
    (:data:`_PUBLIC_REMOTE`)."""
    parts = []
    at = 0
    for public in _public_remote(text):
        parts += [_without_paths(text[at : public.start()], account), public[0]]
        at = public.end()
    return "".join([*parts, _without_paths(text[at:], account)])


def _public_remote(text: str) -> list[re.Match[str]]:
    """The addresses of files of the public EOS in ``text`` whose paths are public."""
    found = _PUBLIC_REMOTE.finditer(text) if "://" in text else ()
    return [each for each in found if is_public(f"/{each[1].lstrip('/')}")]


def _without_paths(text: str, named: bool) -> str:
    def short(found: re.Match[str]) -> str:
        path = found[found.lastindex or 0]
        if is_public(f"/{path.lstrip('/')}"):  # root://host/eos/... names /eos/...
            return path
        match = _AFTER.fullmatch(path)
        assert match is not None
        return f"…/{last_part(match[1]) or match[1]}{match[2]}"

    if "://" in text:
        text = _REMOTE.sub(lambda found: f"{found[1] or found[3]}/{short(found)}", text)
    text = _PATH.sub(short, text)
    account = _account(accounts()) if named else None
    if account is None or not account.search(text):
        return text
    parts = []
    at = 0
    for public in _PUBLIC_TEXT.finditer(text):
        parts += [account.sub("home", text[at : public.start()]), public[0]]
        at = public.end()
    return "".join([*parts, account.sub("home", text[at:])])


def _quoted(found: re.Match[str]) -> str:
    quote = found[0][0]
    return f"{quote}{without_paths(found[1] if found[1] is not None else found[2])}{quote}"


PATHS_READ = 4_000_000
"""So many bytes of a file are looked at for paths of this machine: those of a warning."""


def private_paths(data: bytes) -> list[str]:
    """The absolute paths outside :data:`PUBLIC` that the text ``data`` names in its first
    :data:`PATHS_READ` bytes; none if it is no text."""
    head = data[:PATHS_READ]
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if len(head) == len(data) or exc.start < len(head) - 3:
            return []
        text = head[: exc.start].decode("utf-8")  # a character cut at the end
    for public in reversed(_public_remote(text)):
        text = f"{text[: public.start()]} {text[public.end() :]}"
    found = [m[0] for m in (*_PRIVATE.finditer(text), *_ABSOLUTE.finditer(text))]
    return list(dict.fromkeys(path for path in found if not is_public(path)))


def cleaned(
    value: object, where: str, withheld: Callable[[str], None], xpaths: bool = False
) -> object:
    """The JSON-like ``value`` as it is published (see the module); ``withheld`` is told where a
    text was withheld, and what it looked like; ``xpaths`` whether ``value`` are commands, whose
    changed values are named by XPaths (:data:`KEPT`). Raises :class:`SecretError` for a secret
    that cannot be withheld, naming where it is (``where``, then the keys to it)."""
    return _cleaned(value, where, None, withheld, xpaths)


def _cleaned(
    value: object,
    where: str,
    key: str | None,
    withheld: Callable[[str], None],
    xpaths: bool,
    within: str | None = None,
    said: bool = False,
) -> object:
    """:func:`cleaned`; ``key`` is the key of ``value``, ``within`` that of the list or mapping
    it is in, ``said`` whether it is in what a program or a measurement wrote (:data:`SAID`)."""
    said = said or key in SAID
    what = secret(value.encode()) if isinstance(value, str) else None
    if what is None and keyed(key, value):
        what = KEYED
    if what is not None:
        if said:
            withheld(f"{where} looks like it holds {what}")
            return WITHHELD.format(what=what)
        raise SecretError(
            f"{where} looks like it holds {what}: remove it from the study, then publish"
        )
    if isinstance(value, str):
        if key in KEPT or (xpaths and key == "name" and within == "values"):
            return _QUOTED.sub(_quoted, value)
        return without_paths(value, account=key not in WRITTEN)
    if isinstance(value, dict):
        found = {}
        for name, item in value.items():
            if (what := secret(str(name).encode())) is not None:
                raise SecretError(f"{where} has a key that looks like it holds {what}")
            found[name] = _cleaned(item, f"{where}.{name}", str(name), withheld, xpaths, key, said)
        return found
    if isinstance(value, list):
        return [
            _cleaned(item, f"{where}[{i}]", key, withheld, xpaths, within, said)
            for i, item in enumerate(value)
        ]
    return value


__all__: Sequence[str] = (
    "KEYED",
    "PUBLIC",
    "WITHHELD",
    "WRITTEN",
    "SecretError",
    "accounts",
    "cleaned",
    "home_of",
    "is_home",
    "is_public",
    "keyed",
    "keyed_in",
    "last_part",
    "private_paths",
    "secret",
    "without_paths",
)
