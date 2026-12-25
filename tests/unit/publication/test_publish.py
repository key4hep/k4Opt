"""``k4opt publish``: a study's snapshot, whole and never changed, then its catalog entry, which
only a later state of the study replaces; the study itself is only read."""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import jsonio
from k4opt.cli import main
from k4opt.credentials import KEYED, secrets_in
from k4opt.evaluation import Measurement
from k4opt.frozen import freeze, thaw
from k4opt.optimization import (
    About,
    OptimizationError,
    StudyResults,
    TrialResult,
    load_about,
    load_results,
)
from k4opt.optimization.about import correct
from k4opt.publication import (
    CATALOG_NAME,
    Catalog,
    PublicationError,
    local_paths,
    offer,
    open_publication,
    publish,
)
from k4opt.publication.catalog import _detector, _included, _key4hep
from k4opt.publication.exposure import WITHHELD, _snapshot_found, exposed, public_snapshot
from k4opt.publication.write import check_target
from k4opt.record.results import recorded_message
from k4opt.software import Build
from tests.support.common import tree_digest
from tests.support.evaluators import trade_off
from tests.support.problems import ABOUT
from tests.support.software import LABEL
from tests.support.studies import TRADE, mixed_study, nested_study, optimize_problem, study
from tests.unit.optimization.conftest import evaluator_from


def files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def test_a_study_is_published_as_its_json_form_and_named_in_its_catalog(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s"))
    before = tree_digest(tmp_path / "s")
    entry = publish(results, tmp_path / "pub")
    assert tree_digest(tmp_path / "s") == before  # the study is only read
    snapshot = f"studies/{results.id}/snapshots/{entry.snapshot.sha256[:16]}.json"
    assert entry.software is not None
    assert sorted(files(tmp_path / "pub")) == sorted(
        [CATALOG_NAME, snapshot, entry.software.path]
    )  # and no lock left
    data = (tmp_path / "pub" / snapshot).read_bytes()
    # what k4opt study export --format json writes, but for what the catalog alone says
    whole = json.loads(results.to_json())
    assert whole["study"].pop("about") == ABOUT
    assert data == (json.dumps(whole, indent=2) + "\n").encode()
    assert (entry.snapshot.path, entry.snapshot.bytes) == (snapshot, len(data))
    assert (entry.id, entry.name, entry.problem, entry.created) == (
        results.id,
        results.name,
        "trade",
        results.created,
    )
    assert entry.trials == 8
    assert entry.outcomes == results.outcomes and entry.finished == 8
    assert Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes()) == Catalog((entry,))


def test_publishing_the_same_state_again_at_the_same_check_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.software import readiness

    monkeypatch.setattr(readiness, "_now", lambda: "2026-11-01T10:00:00+00:00")
    results = load_results(mixed_study(tmp_path / "s"))
    first = publish(results, tmp_path / "pub")
    held = files(tmp_path / "pub")
    assert publish(load_results(tmp_path / "s"), tmp_path / "pub") == first
    assert files(tmp_path / "pub") == held  # nor the catalog's time


def test_a_later_state_gets_its_own_snapshot_and_an_earlier_one_is_refused(
    tmp_path: Path,
) -> None:
    output = mixed_study(tmp_path / "s", trials=4)
    earlier = load_results(output)
    first = publish(earlier, tmp_path / "pub")
    old = (tmp_path / "pub" / first.snapshot.path).read_bytes()
    optimize_problem(tmp_path / "s.yaml", [trade_off()], output, more=2, resume=True)
    later = publish(load_results(output), tmp_path / "pub")
    assert later.snapshot != first.snapshot and later.trials == 6
    assert (tmp_path / "pub" / first.snapshot.path).read_bytes() == old  # never changed
    catalog = (tmp_path / "pub" / CATALOG_NAME).read_bytes()
    with pytest.raises(PublicationError, match=r"holds a later state of study .*: 6 trials"):
        publish(earlier, tmp_path / "pub")  # a publisher that read the study before
    assert (tmp_path / "pub" / CATALOG_NAME).read_bytes() == catalog
    assert Catalog.from_json(catalog).studies == (later,)


def test_studies_share_a_catalog_each_by_its_id(tmp_path: Path) -> None:
    one = publish(load_results(mixed_study(tmp_path / "one", trials=2)), tmp_path / "pub")
    two = publish(load_results(mixed_study(tmp_path / "two", trials=3)), tmp_path / "pub")
    catalog = Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes())
    assert catalog.studies == tuple(sorted((one, two), key=lambda entry: entry.id))


def test_a_publication_inside_the_study_is_refused(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    os.symlink(tmp_path / "s", tmp_path / "link")
    for inside in (tmp_path / "s" / "pub", tmp_path / "link" / "pub"):
        with pytest.raises(PublicationError, match="in the study directory"):
            publish(results, inside)
    assert not (tmp_path / "s" / "pub").exists()


def test_a_malformed_catalog_is_refused_and_left_as_it_is(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    (tmp_path / "pub").mkdir()
    (tmp_path / "pub" / CATALOG_NAME).write_text('{"format": "k4opt.catalog/1", "studies": [1]}')
    with pytest.raises(PublicationError, match=r"is left as it is: .*studies\[0\] is not an obj"):
        publish(results, tmp_path / "pub")
    held = (tmp_path / "pub" / CATALOG_NAME).read_text()
    assert held == '{"format": "k4opt.catalog/1", "studies": [1]}'
    assert not (tmp_path / "pub" / ".catalog.lock").exists()


def test_a_held_lock_refuses_and_stays(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    (tmp_path / "pub").mkdir()
    (tmp_path / "pub" / ".catalog.lock").touch()
    with pytest.raises(PublicationError, match=r"\.catalog\.lock exists: another publication"):
        publish(results, tmp_path / "pub")
    assert (tmp_path / "pub" / ".catalog.lock").exists()  # another's: never taken over
    assert not (tmp_path / "pub" / CATALOG_NAME).exists()


def test_the_lock_is_made_the_way_that_is_exclusive_across_machines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On AFS only a hard link is (:func:`jsonio.publish`): two machines both got the lock, and
    the catalog lost the entry of one."""
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    real, made = jsonio.publish, []

    def recorded(path: Path, text: str | bytes, private: bool = False) -> None:
        made.append(path.name)
        real(path, text, private)

    monkeypatch.setattr("k4opt.jsonio.publish", recorded)
    publish(results, tmp_path / "pub")
    assert made[0] == ".catalog.lock"
    assert not (tmp_path / "pub" / ".catalog.lock").exists()


def test_a_catalog_that_cannot_be_written_stays_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = publish(load_results(mixed_study(tmp_path / "one", trials=2)), tmp_path / "pub")
    catalog = (tmp_path / "pub" / CATALOG_NAME).read_bytes()

    def failing(path: Path, text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("k4opt.jsonio.replace", failing)
    with pytest.raises(PublicationError, match=r"cannot write .*catalog\.json: disk full"):
        publish(load_results(mixed_study(tmp_path / "two", trials=2)), tmp_path / "pub")
    assert (tmp_path / "pub" / CATALOG_NAME).read_bytes() == catalog
    assert Catalog.from_json(catalog).studies == (first,)
    assert not (tmp_path / "pub" / ".catalog.lock").exists()


def test_an_interruption_after_the_catalog_was_replaced_keeps_every_file_it_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The catalog is the commit: an interruption once it is replaced (as the call returns) leaves
    the files it names, so that the publication stays readable."""
    from k4opt import jsonio

    real = jsonio.replace

    def replaced_then_interrupted(path: Path, text: str | bytes, private: bool = False) -> None:
        real(path, text, private)
        raise KeyboardInterrupt

    monkeypatch.setattr("k4opt.jsonio.replace", replaced_then_interrupted)
    with pytest.raises(KeyboardInterrupt):
        publish(load_results(mixed_study(tmp_path / "s", trials=2)), tmp_path / "pub")
    publication = open_publication(tmp_path / "pub")
    (entry,) = publication.catalog().studies
    assert publication.study(entry).id == entry.id  # its snapshot is there
    assert publication.software(entry) is not None  # and its software sheet
    assert not (tmp_path / "pub" / ".catalog.lock").exists()


def test_an_interruption_before_the_catalog_was_replaced_leaves_nothing_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = publish(load_results(mixed_study(tmp_path / "one", trials=2)), tmp_path / "pub")
    before = files(tmp_path / "pub")

    def interrupted(path: Path, text: str | bytes, private: bool = False) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("k4opt.jsonio.replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        publish(load_results(mixed_study(tmp_path / "two", trials=2)), tmp_path / "pub")
    assert files(tmp_path / "pub") == before  # no file of the second, the catalog as it was
    assert open_publication(tmp_path / "pub").catalog().studies == (first,)


def test_a_catalog_a_reader_would_refuse_for_its_size_is_never_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A catalog grown beyond what a reader reads would hide every study of the publication."""
    first = publish(load_results(mixed_study(tmp_path / "one", trials=2)), tmp_path / "pub")
    before = files(tmp_path / "pub")
    size = len((tmp_path / "pub" / CATALOG_NAME).read_bytes())
    monkeypatch.setattr("k4opt.publication.write.MAX_CATALOG_BYTES", size + 100)
    with pytest.raises(PublicationError, match=rf"more than the {size + 100} a reader reads"):
        publish(load_results(mixed_study(tmp_path / "two", trials=2)), tmp_path / "pub")
    assert files(tmp_path / "pub") == before
    assert open_publication(tmp_path / "pub").catalog().studies == (first,)


def test_a_file_in_place_of_a_snapshot_is_never_replaced(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    entry = publish(results, tmp_path / "elsewhere")
    path = tmp_path / "pub" / entry.snapshot.path
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    with pytest.raises(PublicationError, match="exists with other bytes"):
        publish(results, tmp_path / "pub")
    assert path.read_text() == "{}" and not (tmp_path / "pub" / CATALOG_NAME).exists()


PROBE = """
    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        settings = {"x": float, "calibration": str}
        metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

        def evaluate(self, request):
            x = request.settings["x"]
            if x < 200:
                self.invalid(f"x = {x}: see /home/me/logs/ddsim.log, set up by /cvmfs/sw/setup.sh")
            return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""


def test_the_local_paths_a_snapshot_carries_are_listed_before_anything_is_published(
    tmp_path: Path,
) -> None:
    probe = evaluator_from(tmp_path / "evaluators", "probe", PROBE)
    output = study(
        tmp_path / "s",
        6,
        implementations=[probe],
        parameter={
            "targets": {"geometry": "Study_radius"},
            "type": "categorical",
            "choices": [300, 170],
        },
        evaluators=[TRADE | {"settings": {"calibration": "/eos/user/m/me/calibration.json"}}],
    )
    results = load_results(output)
    invalid = [t.number for t in results.trials if t.status == "invalid"]
    expected = [
        (
            "the problem's definition.evaluators.test.trade_off.settings.calibration",
            "/eos/user/m/me/calibration.json",
        ),
        *(
            (f"trial {number}'s task test.trade_off", "/home/me/logs/ddsim.log")
            for number in invalid
        ),
    ]
    assert invalid and local_paths(results) == expected  # not /cvmfs, which is public; nor "1/mm"
    assert list(offer(results).paths) == expected  # what its author reviews
    # without a release no offer was reviewed: publish tells what one would have listed
    told: list[str] = []
    publish(results, tmp_path / "api", warn=told.append)
    assert told == [
        f"{where} holds the local path {path}; it is published" for where, path in expected
    ]
    told.clear()
    publish(results, tmp_path / "reviewed", warn=told.append, release=offer(results).release())
    assert told == []  # its offer listed them
    out = io.StringIO()
    command = ["publish", str(output), "--output", str(tmp_path / "pub"), "--yes"]
    assert main(command, stdout=out, stderr=io.StringIO()) == 0
    listed = out.getvalue()
    said = f"trial {invalid[0]}'s task test.trade_off holds the local path /home/me/logs/ddsim.log"
    assert said in listed and listed.index(said) < listed.index("published   ")


def test_a_local_path_anywhere_in_study_json_is_listed_once_and_a_locator_is_none(
    tmp_path: Path,
) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    document = thaw(results.document)
    assert isinstance(document, dict)
    locators = [target["locator"] for target in document["geometry"]["targets"]]
    assert all(locator.startswith("/") for locator in locators)  # XPaths, no paths
    reference = "/home/alice/private-geometry/calibration.xml"  # as the geometry's XML writes it
    document["geometry"].setdefault("externals", {})[reference] = {"sha256": None}
    first, second = results.trials
    inner = dataclasses.replace(results, document=document, trials=(second,))
    nested = dataclasses.replace(
        results, document=document, trials=(dataclasses.replace(first, inner=inner),)
    )
    expected = [("the study's geometry.externals", reference)]  # not again at the level below
    assert local_paths(nested) == expected
    assert list(public_snapshot(nested).paths) == expected


# the secret is put together when the evaluator runs: its code, offered beside the snapshot, holds
# none of it
LEAKY = """
    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        settings = {"x": float}
        metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

        def evaluate(self, request):
            x = request.settings["x"]
            if x < 200:
                self.invalid("login failed with pass" + 'word = "' + "hunter2" * 2 + '"')
            return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""


def test_a_message_that_looks_like_it_holds_a_secret_is_published_as_a_note(
    tmp_path: Path,
) -> None:
    leaky = evaluator_from(tmp_path / "evaluators", "leaky", LEAKY)
    output = study(
        tmp_path / "s",
        6,
        implementations=[leaky],
        parameter={
            "targets": {"geometry": "Study_radius"},
            "type": "categorical",
            "choices": [300, 170],
        },
        evaluators=[TRADE],
    )
    results = load_results(output)
    invalid = [t.number for t in results.trials if t.status == "invalid"]
    assert invalid and '\\"hunter2hunter2\\"' in results.to_json()  # escaped, as JSON writes it
    found = offer(results)
    assert not found.findings  # the study itself holds none: it is published
    what = "a secret assigned in the open"
    assert [(w.label, w.what, w.line) for w in found.withheld] == [
        (f"trial {number}'s task test.trade_off", what, 1) for number in invalid
    ]
    entry = publish(results, tmp_path / "pub", release=found.release(code=True))
    assert entry.snapshot.sha256 == found.snapshot  # what was reviewed is what was published
    assert "hunter2" not in (tmp_path / "pub" / entry.snapshot.path).read_text()
    published = open_publication(tmp_path / "pub").study(entry)  # a reader reads it, checked
    told: list[str] = []
    publish(results, tmp_path / "api", warn=told.append)  # no offer reviewed: it is told
    assert told == [
        f"trial {number}'s task test.trade_off looks like it holds {what}: published as a note "
        "saying so"
        for number in invalid
    ]
    note = WITHHELD.format(what=what)  # in the task, and in the trial's message made of it
    assert [t.message for t in published.trials] == [
        f"test.trade_off invalid: {note}" if t.number in invalid else t.message
        for t in results.trials
    ]
    assert [t.tasks["test.trade_off"].message for t in published.trials if t.number in invalid]
    assert all(
        t.tasks["test.trade_off"].message == note for t in published.trials if t.number in invalid
    )
    out = io.StringIO()
    command = ["publish", str(output), "--output", str(tmp_path / "pub2"), "--yes"]
    assert main(command, stdout=out, stderr=io.StringIO()) == 0
    withheld = f"withheld    trial {invalid[0]}'s task test.trade_off looks like it holds {what}"
    assert withheld in out.getvalue()


def test_a_secret_in_a_trial_is_found_at_every_level() -> None:
    token = "ghp_" + "a1" * 18

    def level(held: str | None, inner: object = None) -> dict[str, object]:
        return {"study": {"name": "s"}, "trials": [{"number": 4, "x": held, "inner": inner}]}

    def labels(data: dict[str, object]) -> list[str]:
        return [f.label for f, _ in _snapshot_found(data, "the study's", "")]

    assert labels(level(None, level(None))) == []
    assert labels(level(token, level(None))) == ["trial 4's x"]
    assert labels(level(None, level(token))) == ["trial 4's inner trial 4's x"]


def test_a_secret_in_the_study_itself_blocks_publishing_it(tmp_path: Path) -> None:
    probe = evaluator_from(tmp_path / "evaluators", "probe", PROBE)
    token = "ghp_" + "a1" * 18
    output = study(
        tmp_path / "s",
        2,
        implementations=[probe],
        evaluators=[TRADE | {"settings": {"calibration": f"https://example.org/c.json?{token}"}}],
    )
    results = load_results(output)
    found = offer(results)
    (finding,) = found.findings  # once, wherever study.json repeats it
    assert finding.snapshot and finding.what == "a GitHub token"
    assert finding.label.startswith(
        "the study's problem.definition.evaluators.test.trade_off.settings"
    )
    with pytest.raises(PublicationError, match="in the study itself: a study is published as it"):
        found.release()
    with pytest.raises(PublicationError, match="in the study itself"):
        publish(results, tmp_path / "pub")
    assert not (tmp_path / "pub").exists()
    out = io.StringIO()
    command = ["publish", str(output), "--output", str(tmp_path / "pub"), "--yes"]
    assert main(command, stdout=out, stderr=io.StringIO()) == 1
    assert f"blocked:    {finding.label}:1: a GitHub token" in out.getvalue()
    assert "a study is published as it is, so this one is not" in out.getvalue()
    assert not (tmp_path / "pub").exists()
    # a study read from its JSON form offers nothing beside its snapshot, which is checked alike
    form = StudyResults.from_dict(json.loads(results.to_json()))
    assert offer(form).findings == found.findings


def test_what_a_study_says_of_itself_is_listed_before_it_is_published(tmp_path: Path) -> None:
    said = {
        "title": "Radius and cells",
        "description": "How large?",
        "authors": ["Ada Example", "Ben Example"],
        "topics": ["tracking"],
    }
    output = study(tmp_path / "s", 1, about=said)
    origin = {
        "repository": "https://github.com/key4hep/k4OptHub",
        "commit": "ab" * 20,
        "folder": "tracking",
        "changed": ["studies/s.yaml"],
    }
    document = json.loads((output / "study.json").read_text())
    document["origin"] = {"study": origin, "problem": origin | {"changed": []}}
    (output / "study.json").write_text(json.dumps(document))
    out = io.StringIO()
    command = ["publish", str(output), "--output", str(tmp_path / "pub"), "--yes", "--no-effects"]
    assert main(command, stdout=out, stderr=io.StringIO()) == 0
    assert out.getvalue().splitlines()[:6] == [
        "title       Radius and cells",
        "            How large?",
        "topics      tracking",
        "authors     Ada Example, Ben Example",
        "from        https://github.com/key4hep/k4OptHub, tracking at commit abababababab",
        "            changed since that commit: studies/s.yaml",
    ]


def test_a_secret_in_what_a_study_says_of_itself_blocks_publishing_it(tmp_path: Path) -> None:
    token = "ghp_" + "a1" * 18
    output = study(tmp_path / "s", 1, about={"description": f"see {token}"})
    results = load_results(output)
    with pytest.raises(PublicationError, match="the study's description looks like it holds"):
        publish(results, tmp_path / "pub")
    said = said_in(tmp_path / "said.yaml", "Corrected")
    # corrected, it is published: nothing published holds what the study was started with
    publish(results, tmp_path / "pub", about=load_about(said))
    files = [path for path in (tmp_path / "pub").rglob("*") if path.is_file()]
    assert len(files) > 1 and not [path for path in files if token.encode() in path.read_bytes()]


def test_a_credential_under_a_key_that_names_one_blocks_publishing_too(tmp_path: Path) -> None:
    probe = evaluator_from(
        tmp_path / "evaluators", "probe", PROBE.replace('"calibration": str', '"db_password": str')
    )
    plain = "correct" + "horsebattery"  # no token of any provider: only its key says what it is
    output = study(
        tmp_path / "s",
        2,
        implementations=[probe],
        evaluators=[TRADE | {"settings": {"db_password": plain}}],
    )
    results = load_results(output)
    assert plain in results.to_json() and not secrets_in(plain.encode())
    (finding,) = offer(results).findings
    assert (finding.what, finding.snapshot) == (KEYED, True)
    assert finding.label.startswith(
        "the study's problem.definition.evaluators.test.trade_off.settings"
    )
    assert finding.label.endswith(".db_password")
    with pytest.raises(PublicationError, match="in the study itself"):
        publish(results, tmp_path / "pub")


SECRET = "correct" + "horsebattery"


@pytest.mark.parametrize(
    "value",
    [
        {"password": SECRET},
        {"db_password": SECRET},
        {"githubToken": SECRET},
        {"client-secret": SECRET},
        {"auth": {"api_key": SECRET}},
        [{"token": SECRET}],
        {"credentials": int("123456789012")},
        {"secret_key": SECRET},  # Django's
        {"JWT_SECRET_KEY": SECRET},
        {"signingKey": SECRET},
        {"encryption-key": SECRET},
    ],
)
def test_a_value_is_a_credential_by_the_key_it_is_under(value: object) -> None:
    assert [finding.what for finding in exposed(value, "the software sheet's")] == [KEYED]


@pytest.mark.parametrize(
    "value",
    [
        {"password": "/run/secrets/db"},  # where it is, not what it is
        {"api_key": "${API_KEY}"},
        {"token": "short"},
        {"token": "a sentence, no credential"},
        {"password": True},
        {"author": SECRET},
        {"tokenizer": SECRET},
        {"secret_level": SECRET},
        {"candidate_key": SECRET},
        {"public_key": SECRET},  # whose last words name no secret
    ],
)
def test_a_key_that_names_no_credential_or_a_value_that_is_none_is_left_alone(
    value: object,
) -> None:
    assert exposed(value, "the software sheet's") == []


@pytest.mark.parametrize(
    ("said", "key"),
    [  # put together here, so that no line of this file holds one
        ('authentication failed: {"github' + 'Token": "' + "hunter2" * 2 + '"}', "githubToken"),
        ("{'private" + "_key': 'abcdefgh" + "1234'}", "private_key"),  # a dict, no key of PEM
        ("login with client" + "-secret=" + "hunter2" * 2, "client-secret"),
        ("settings: SECRET" + '_KEY = "thisIsAnActual' + 'Secret012345"', "SECRET_KEY"),
    ],
)
def test_a_message_that_names_a_credential_is_withheld_as_a_mapping_would_be(
    tmp_path: Path, said: str, key: str
) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    first, second = results.trials
    shown = dataclasses.replace(
        results,
        trials=(
            dataclasses.replace(first, tasks={}, message=said),  # a trial without a record
            saying(second, said),
        ),
    )
    public = public_snapshot(shown)
    assert [w.label for w in public.withheld] == [
        f"trial {first.number}'s message",
        f"trial {second.number}'s task test.trade_off",
    ]
    assert said not in public.text and not public.findings
    # the same names as keys of a mapping are found by the key they are under
    assert [f.what for f in exposed({key: "hunter2" * 2}, "the study's")] == [KEYED]


def test_a_study_is_published_however_many_values_it_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt import frozen

    monkeypatch.setattr(frozen, "_MAX_VALUES", 10)  # of the aliases of a YAML file, not of a study
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    entry = publish(results, tmp_path / "pub")
    assert len(open_publication(tmp_path / "pub").study(entry).trials) == 2


def test_a_snapshot_a_reader_would_refuse_is_not_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))

    def refuse(data: object) -> StudyResults:
        raise OptimizationError("the JSON form of a study: no")

    monkeypatch.setattr(StudyResults, "from_dict", refuse)
    with pytest.raises(PublicationError, match=r"would not read back, so it is not published"):
        publish(results, tmp_path / "pub")
    assert not (tmp_path / "pub").exists() or files(tmp_path / "pub") == {}


def saying(trial: TrialResult, message: str) -> TrialResult:
    """``trial`` with its evaluation ``invalid`` for ``message``, and the trial's message made of
    it, as a record says it."""
    task = dataclasses.replace(trial.tasks["test.trade_off"], status="invalid", message=message)
    tasks = {**trial.tasks, "test.trade_off": task}
    return dataclasses.replace(trial, tasks=tasks, message=recorded_message(tasks.values()))


def test_a_local_path_in_a_measurement_no_objective_names_is_listed(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    first, second = results.trials
    task = first.tasks["test.trade_off"]
    extra = Measurement("analysis", "from /home/me/calibration.json", 1.0, "/home/me/units.txt")
    tasks = {
        **first.tasks,
        "test.trade_off": dataclasses.replace(task, measurements=(*task.measurements, extra)),
    }
    shown = dataclasses.replace(results, trials=(dataclasses.replace(first, tasks=tasks), second))
    own = f"trial {first.number}'s task test.trade_off"
    assert local_paths(shown) == [
        (f"{own} measurements[2].metric", "/home/me/calibration.json"),
        (f"{own} measurements[2].unit", "/home/me/units.txt"),
    ]
    assert list(public_snapshot(shown).paths) == local_paths(shown)


def test_the_messages_of_the_studies_of_a_nested_study_are_checked_too(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    first, second = results.trials
    inner = dataclasses.replace(
        results,
        trials=(
            saying(first, "see /home/me/inner.log"),
            saying(second, "auth_token" + ": abc123456789"),
        ),
    )
    nested = dataclasses.replace(results, trials=(dataclasses.replace(first, inner=inner), second))
    public = public_snapshot(nested)
    within = f"trial {first.number}'s inner trial"
    assert [(w.label, w.what) for w in public.withheld] == [
        (f"{within} {second.number}'s task test.trade_off", "a secret assigned in the open")
    ]
    assert (f"{within} {first.number}'s task test.trade_off", "/home/me/inner.log") in public.paths
    assert "abc123456789" not in public.text and not public.findings


def test_a_software_sheet_that_would_hold_a_secret_is_never_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.publication import write

    results = load_results(mixed_study(tmp_path / "s", trials=2))
    made = write.public_form

    def leaky(*args: Any, **kwargs: Any) -> Any:
        sheet = made(*args, **kwargs)
        cloned = "cloned from https://me:" + "hunter2" * 2 + "@gitlab.cern.ch/me/x"
        return dataclasses.replace(sheet, gaps=(*sheet.gaps, cloned))

    monkeypatch.setattr(write, "public_form", leaky)
    with pytest.raises(
        PublicationError, match=r"a URL with a password \(the software sheet's gaps"
    ):
        publish(results, tmp_path / "pub")
    assert files(tmp_path / "pub") == {}  # nor its lock


def test_k4opt_publish_says_what_it_published_and_reads_the_study_as_k4opt_study_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.software import keep

    # k4opt's own checkout may hold edits at any moment: they are not this test's to publish
    monkeypatch.setattr(keep, "checkout", lambda path, release, excluded=(): None)
    output = mixed_study(tmp_path / "s")
    out, err = io.StringIO(), io.StringIO()
    command = ["publish", str(output), "--output", str(tmp_path / "pub"), "--yes"]
    assert main(command, stdout=out, stderr=err) == 0  # the mini geometry is local code
    (entry,) = Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes()).studies
    assert f"{entry.name} (snapshot {entry.snapshot.sha256[:8]}): code of " in out.getvalue()
    assert "8 trials (" in out.getvalue()
    assert out.getvalue().rstrip().endswith(f"as {tmp_path / 'pub'}/{entry.snapshot.path}")
    assert err.getvalue() == ""
    (tmp_path / "s" / "study.json").write_text(json.dumps({"schema": "other"}))
    err = io.StringIO()
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert err.getvalue().startswith("k4opt: error: ")


def test_a_study_whose_id_is_no_uuid_is_never_written_anywhere(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    crafted = dataclasses.replace(results, id="../../outside")  # a study.json made to escape
    with pytest.raises(PublicationError, match="is not the id of a study"):
        publish(crafted, tmp_path / "pub")
    assert not (tmp_path / "outside").exists() and not (tmp_path / "pub").exists()


def test_a_snapshot_larger_than_a_reader_reads_is_never_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    monkeypatch.setattr("k4opt.publication.write.MAX_SNAPSHOT_BYTES", 1000)
    with pytest.raises(PublicationError, match=r"would be \d+ bytes, more than the 1000"):
        publish(results, tmp_path / "pub")
    assert not (tmp_path / "pub").exists()


def test_the_state_a_strategy_keeps_is_never_published(tmp_path: Path) -> None:
    """What a strategy of one's own keeps privately (``checkpoint``) is the study's to resume
    with: neither the snapshot, the software sheet nor anything an offer lists holds it."""
    import sys
    import uuid

    import yaml

    from k4opt.optimization import load_strategy
    from tests.unit.optimization.conftest import problem_document
    from tests.unit.optimization.test_checkpoint import STATEFUL
    from tests.unit.optimization.test_custom_strategy import strategy_file

    path = strategy_file(tmp_path / "code", STATEFUL, "stateful_published")
    stateful = load_strategy(f"{path}:Stateful")
    control = sys.modules[stateful.__module__].CONTROL
    marker = control["marker"] = f"private-{uuid.uuid4().hex}"  # in no source
    problem = tmp_path / "problem.yaml"
    problem.write_text(yaml.safe_dump(problem_document()), encoding="utf-8")
    try:
        optimize_problem(problem, [trade_off()], tmp_path / "s", trials=2, strategy=stateful)
    finally:
        control.clear()
    kept = [p.read_bytes() for p in (tmp_path / "s" / "strategy").iterdir()]
    assert any(marker.encode() in data for data in kept)  # kept privately
    results = load_results(tmp_path / "s")
    held = offer(results)
    assert marker not in json.dumps(thaw(results.to_dict()))
    assert marker not in repr(held) and f"{tmp_path / 's' / 'strategy'}" not in repr(held)
    publish(results, tmp_path / "pub")
    published = files(tmp_path / "pub")
    assert published and not [name for name, data in published.items() if marker.encode() in data]


def test_an_xpath_is_no_local_path_but_a_path_it_writes_as_a_string_is() -> None:
    from k4opt.publication.exposure import _literals, _without_xpaths

    xpath = "//calibration[@source='/home/me/private/calibration.xml']/Scale"
    assert _literals(xpath) == ["/home/me/private/calibration.xml"]
    definition = {
        "parameters": {
            "scale": {
                "type": "continuous",
                "targets": {
                    "reconstruction": [{"file": "c.xml", "xpath": xpath}, "cms"],
                    "geometry": "X",
                },
            }
        }
    }
    scanned = _without_xpaths(definition)
    assert scanned["parameters"]["scale"]["targets"]["reconstruction"] == [  # type: ignore[index]
        {"file": "c.xml", "xpath": ["/home/me/private/calibration.xml"]},
        "cms",
    ]
    assert "/pandora" not in str(
        _without_xpaths(
            {
                "parameters": {
                    "p": {
                        "targets": {
                            "reconstruction": {
                                "file": "s.xml",
                                "xpath": "/pandora/algorithm[@type='A']/Cut",
                            }
                        }
                    }
                }
            }
        )
    )


def test_an_earlier_state_of_a_nested_study_is_refused_though_its_top_level_is_alike(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the top trial runs in both states; only its inner study went on
    from tests.support import simulation
    from tests.unit.optimization.conftest import problem_document
    from tests.unit.optimization.test_nested import (
        Stop,
        nested_problem,
        run,
        stop_at_settle,
        stop_in,
    )

    def write_problem(**changes: Any) -> Path:
        path = tmp_path / "problem.yaml"
        path.write_text(json.dumps(problem_document(**changes)), encoding="utf-8")
        return path

    simulation.install(monkeypatch)
    problem, output = nested_problem(write_problem), tmp_path / "s"
    for stop, resume in ((stop_at_settle(1, 2), False), (stop_in("_score"), True)):
        with monkeypatch.context() as patched:
            stop(patched)
            with pytest.raises(Stop):
                run(problem, output, 0 if resume else 1, "grid", resume=resume)
        (output / ".lock").unlink(missing_ok=True)  # a kill leaves it
        if not resume:
            earlier = load_results(output)
    later = load_results(output)
    assert [t.status for t in earlier.trials] == [t.status for t in later.trials] == ["running"]
    first = publish(later, tmp_path / "pub")
    with pytest.raises(PublicationError, match=r"holds a later state .*4 trials, 3 ended"):
        publish(earlier, tmp_path / "pub")
    assert Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes()).studies == (first,)


def test_an_earlier_state_of_a_nested_study_that_had_selected_nothing_yet_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # as many trials ended in both; only the later one selected the inner study's best trial
    from tests.support import simulation
    from tests.unit.optimization.conftest import problem_document
    from tests.unit.optimization.test_nested import (
        Stop,
        nested_problem,
        run,
        stop_before_the_new_events,
        stop_in,
    )

    def write_problem(**changes: Any) -> Path:
        path = tmp_path / "problem.yaml"
        path.write_text(json.dumps(problem_document(**changes)), encoding="utf-8")
        return path

    simulation.install(monkeypatch)
    problem, output = nested_problem(write_problem), tmp_path / "s"
    states = []
    for stop, resume in ((stop_in("_score"), False), (stop_before_the_new_events, True)):
        with monkeypatch.context() as patched:
            stop(patched)
            with pytest.raises(Stop):
                run(problem, output, 0 if resume else 1, "grid", resume=resume)
        (output / ".lock").unlink(missing_ok=True)  # a kill leaves it
        states.append(load_results(output))
    earlier, later = states
    assert earlier.trials[0].selected is None and later.trials[0].selected is not None
    first = publish(later, tmp_path / "pub")
    with pytest.raises(PublicationError, match=r"holds a later state .* 1 selected"):
        publish(earlier, tmp_path / "pub")
    assert Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes()).studies == (first,)


@pytest.mark.parametrize("nested", [False, True])
def test_a_state_from_before_the_strategy_was_exhausted_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nested: bool
) -> None:
    # as many trials ended in both; only the later one says that the search is over
    made = nested_study(tmp_path / "s", monkeypatch) if nested else mixed_study(tmp_path / "s", 2)
    results = load_results(made)

    def state(exhausted: bool) -> StudyResults:
        if not nested:
            return dataclasses.replace(results, exhausted=exhausted)
        first, *others = results.trials
        assert first.inner is not None
        inner = dataclasses.replace(first.inner, exhausted=exhausted)
        return dataclasses.replace(
            results, trials=(dataclasses.replace(first, inner=inner), *others)
        )

    publish(state(False), tmp_path / "pub")
    later = publish(state(True), tmp_path / "pub")
    with pytest.raises(PublicationError, match=r"holds a later state .* exhausted strategies"):
        publish(state(False), tmp_path / "pub")
    assert Catalog.from_json((tmp_path / "pub" / CATALOG_NAME).read_bytes()).studies == (later,)


# --- what the catalog says of a study --------------------------------------------------------


def entry_of(root: Path) -> dict[str, Any]:
    (entry,) = json.loads((root / CATALOG_NAME).read_bytes())["studies"]
    assert isinstance(entry, dict)
    return entry


def test_the_catalog_says_what_a_study_is_built_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All a list of studies is searched by comes from the study itself; a nested one is named
    with what each of its levels does."""
    publish(load_results(nested_study(tmp_path / "s", monkeypatch)), tmp_path / "pub")
    entry = entry_of(tmp_path / "pub")
    assert {key: entry[key] for key in ABOUT} == ABOUT and entry["authors"] == []
    # the mini geometry is of no detector k4geo has: named by its file alone
    assert entry["detector"] == {"concept": None, "model": "det_v1"}
    assert entry["key4hep"] == {
        "kind": "nightly",
        "date": "2026-11-07",
        "platform": "x86_64-el9-gcc16-opt",
        "label": LABEL,
    }
    assert entry["samples"] == [{"name": "gamma", "title": "gamma", "particle": "gamma"}]
    assert entry["parameters"] == [
        {"name": "radius", "title": "radius", "level": 0},
        {"name": "x", "title": "x", "level": 1},
    ]
    assert entry["objectives"] == [
        {
            "label": "gamma/test.cell_count/simulation/ecal_barrel.mean_hit_cells",
            "title": "ecal_barrel.mean_hit_cells",
            "metric": "ecal_barrel.mean_hit_cells",
            "direction": "minimize",
            "level": 0,
        },
        {
            "label": "test.candidate_check/analysis/seen",
            "title": "seen",
            "metric": "seen",
            "direction": "minimize",
            "level": 1,
        },
    ]
    assert entry["levels"] == [
        {"strategy": "grid", "class": None, "trials": 2},
        {"strategy": "grid", "class": None, "trials": 3},
    ]
    assert entry["problem"] == "trade" and entry["files"] == []
    assert entry["evaluators"] == [
        {"binding": "test.cell_count", "name": "test.cell_count", "class": "CellCount"},
        {
            "binding": "test.candidate_check",
            "name": "test.candidate_check",
            "class": "CandidateCheck",
        },
    ]
    assert not any("path" in (entry[key] or {}) for key in ("snapshot", "software", "effects"))


@pytest.mark.parametrize(
    ("geometry", "detector"),
    [
        ("FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml", ("CLD", "CLD_o2_v09")),
        ("FCCee/ILD_FCCee/compact/ILD_FCCee_v01/mine.xml", ("ILD_FCCee", "ILD_FCCee_v01")),
        ("/home/me/k4geo/FCCee/IDEA/compact/IDEA_o1_v04/x.xml", ("IDEA", "IDEA_o1_v04")),
        ("compact/det_v1/det_v1.xml", (None, "det_v1")),
        ("geometry/Sandwich.v2.xml", (None, "Sandwich.v2")),
        ("Calo.xml", (None, "Calo")),
        ("/compact/det_v1/det_v1.xml", (None, "det_v1")),
        ("../compact/det_v1/det_v1.xml", (None, "det_v1")),
    ],
)
def test_a_detector_is_named_by_where_its_geometry_lies(
    geometry: str, detector: tuple[str | None, str]
) -> None:
    concept, model = detector
    assert _detector(geometry) == {"concept": concept, "model": model}


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (("lcg", "devkey-head", "Tue Dec  8 02:09:23 2026"), ("nightly", "2026-12-08")),
        (("lcg", "devkey-head", "Tue Dec 18 02:09:23 CET 2026"), ("nightly", "2026-12-18")),
        (("lcg", "devkey-head", "some day"), ("nightly", None)),
        (("release", "2026-04-08", None), ("release", "2026-04-08")),
        (("unrecognized", None, None), ("unrecognized", None)),
    ],
)
def test_a_key4hep_build_is_named_by_its_kind_and_date(
    build: tuple[Any, str | None, str | None], expected: tuple[str, str | None]
) -> None:
    kind, release, built = build
    found = _key4hep(Build(kind, release, "x86_64-el9-gcc16-opt", built, {}))
    assert (found["kind"], found["date"]) == expected


def test_the_files_a_study_shares_are_named_but_not_its_own() -> None:
    sources = [
        {"role": "study", "name": "studies/a.yaml"},
        {"role": "study", "name": "parameters/ecal.yaml"},
        {"role": "problem", "name": "problems/a.yaml"},
        {"role": "problem", "name": "samples/photons.yaml"},
        {"role": "problem", "name": "parameters/ecal.yaml"},
    ]
    assert _included({"sources": sources}) == ["parameters/ecal.yaml", "samples/photons.yaml"]
    assert _included({}) == []


def said_in(path: Path, title: str) -> str:
    """A file that says ``title`` of a study, as its author would edit it."""
    says = {"title": title, "description": "Said anew.", "authors": ["Ada Example"]}
    path.write_text(yaml.safe_dump(ABOUT | says))
    return str(path)


def test_a_correction_is_kept_with_the_study_and_never_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Published, corrected, resumed, published again, exported and published elsewhere: the
    catalog says what its author said last, and nothing published what it was started with."""
    from k4opt.publication import write
    from k4opt.software import keep

    monkeypatch.setattr(keep, "checkout", lambda path, release, excluded=(): None)
    days = iter(range(1, 9))

    class Clock:
        @staticmethod
        def now(zone: Any) -> datetime:
            return datetime(2026, 12, next(days), tzinfo=zone)

    monkeypatch.setattr(write, "datetime", Clock)
    study, pub = mixed_study(tmp_path / "s", trials=4), tmp_path / "pub"

    def run(*args: str, root: Path = pub) -> dict[str, Any]:
        out, err = io.StringIO(), io.StringIO()
        command = ["publish", str(study), "--output", str(root), "--yes", "--no-effects", *args]
        assert main(command, stdout=out, stderr=err) == 0, err.getvalue()
        entry = entry_of(root)
        assert f"title       {entry['title']}" in out.getvalue()  # said before it is published
        return entry

    def read(root: Path = pub) -> StudyResults:
        publication = open_publication(root)
        (entry,) = publication.catalog().studies
        return publication.study(entry)

    first = run()
    assert first["title"] == ABOUT["title"] and first["published"][:10] == "2026-12-01"
    document = (study / "study.json").read_bytes()
    second = run("--about", said_in(tmp_path / "said.yaml", "Corrected"))
    assert second["title"] == "Corrected" and second["authors"] == ["Ada Example"]
    # the same results: the same snapshot, and not published anew
    assert (second["snapshot"], second["published"]) == (first["snapshot"], first["published"])
    assert (study / "study.json").read_bytes() == document
    for path in pub.rglob("*.json"):
        assert ABOUT["title"] not in (text := path.read_text())
        assert ABOUT["description"] not in text
    optimize_problem(tmp_path / "s.yaml", [trade_off()], study, more=2, resume=True)
    third = run()  # not said again
    assert third["title"] == "Corrected" and third["snapshot"] != first["snapshot"]
    assert third["trials"] == 6 and third["published"] > first["published"]
    # a reader of a published study has what the catalog says of it, and passes it on
    about = load_results(study).about
    assert about is not None and about.title == "Corrected" and read().about == about
    publish(read(), tmp_path / "again")
    assert read(tmp_path / "again").about == about
    # an export stands alone, so it says what the catalog would
    out = io.StringIO()
    command = ["study", "export", str(study), "--format", "json", "--no-effects"]
    assert main(command, stdout=out, stderr=io.StringIO()) == 0
    exported = StudyResults.from_dict(json.loads(out.getvalue()))
    assert exported.about is not None and exported.about.title == "Corrected"
    elsewhere = tmp_path / "elsewhere"
    assert run(root=elsewhere)["title"] == "Corrected"


def test_a_correction_made_while_a_study_is_published_is_not_taken_back(tmp_path: Path) -> None:
    study, pub = mixed_study(tmp_path / "s", trials=2), tmp_path / "pub"
    first = About("First", "What?", ("tests",), ("Ada Example", "Ben Example"))
    publish(load_results(study), pub, about=first)
    early = load_results(study)  # one who publishes reads the study, and makes its averages
    export = StudyResults.from_dict(json.loads(early.to_json()))
    second = dataclasses.replace(first, authors=("Ada Example",))
    publish(load_results(study), pub, about=second)  # meanwhile, another corrects it
    for results in (early, export):
        with pytest.raises(PublicationError, match="nothing was published"):
            publish(results, pub)
        with pytest.raises(PublicationError, match="nothing was published"):
            check_target(results, pub, "0" * 64)
        assert entry_of(pub)["authors"] == ["Ada Example"]
    publish(load_results(study), pub)
    publish(export, pub, about=second)  # said, it is what holds
    assert entry_of(pub)["authors"] == ["Ada Example"]


def test_an_older_copy_of_a_study_takes_no_correction_back(tmp_path: Path) -> None:
    study, copy, pub = mixed_study(tmp_path / "s", trials=2), tmp_path / "copy", tmp_path / "pub"
    first = About("First", "What?", ("tests",), ("Ada Example", "Ben Example"))
    second = dataclasses.replace(first, authors=("Ada Example",))
    shutil.copytree(study, copy)
    publish(load_results(study), pub, about=first)
    for kept in (None, first):  # the copy says what the study was started with, or the first
        if kept is not None:
            correct(copy, kept)
            publish(load_results(study), pub, about=second)
        before = entry_of(pub)
        for refused in (
            lambda: publish(load_results(copy), pub),
            lambda: check_target(load_results(copy), pub, "0" * 64),
        ):
            with pytest.raises(PublicationError, match=r"says something else.*--about FILE"):
                refused()
        assert entry_of(pub) == before
    publish(load_results(copy), pub, about=second)
    publish(load_results(copy), pub)  # kept in the copy, too
    assert entry_of(pub)["authors"] == ["Ada Example"]


def test_a_study_says_what_was_corrected_wherever_it_is_written(tmp_path: Path) -> None:
    study = mixed_study(tmp_path / "s", trials=2)
    about = About("Corrected", "What?", ("tests",))
    correct(study, about)
    results = load_results(study)
    assert StudyResults.from_dict(results.to_dict()).about == results.about == about
    assert ABOUT["title"] not in results.to_json()
    recorded = results.document["about"]
    assert isinstance(recorded, Mapping) and recorded["title"] == ABOUT["title"]


def test_a_study_that_says_nothing_is_published_once_it_does(tmp_path: Path) -> None:
    results = load_results(mixed_study(tmp_path / "s", trials=2))
    document = {k: v for k, v in results.document.items() if k != "about"}  # as an older one
    (tmp_path / "s" / "study.json").write_text(json.dumps(thaw(freeze(document, "s", ValueError))))
    command = ["publish", str(tmp_path / "s"), "--output", str(tmp_path / "pub")]
    err = io.StringIO()
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert "has no title, description or topics" in err.getvalue() and "--about" in err.getvalue()
    assert not (tmp_path / "pub").exists()
    said = said_in(tmp_path / "said.yaml", "Now it does")
    command += ["--about", said, "--yes", "--no-effects"]
    assert main(command, stdout=io.StringIO(), stderr=err) == 0
    assert entry_of(tmp_path / "pub")["title"] == "Now it does"


def test_a_correction_that_cannot_be_published_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    study = mixed_study(tmp_path / "s", trials=2)
    path = tmp_path / "said.yaml"
    command = ["publish", str(study), "--output", str(tmp_path / "pub"), "--about", str(path)]
    for text, message in (
        ("title: Only a title\n", "missing description, topics"),
        ("- a list\n", "must be a mapping"),
        (yaml.safe_dump(ABOUT | {"description": f"password={'hunter2' * 3}"}), "looks like it"),
    ):
        path.write_text(text)
        err = io.StringIO()
        assert main(command, stdout=io.StringIO(), stderr=err) == 1
        assert message in err.getvalue()
        assert not (study / "about.json").exists() and not (tmp_path / "pub").exists()

    # nor one whose publication fails, whatever stops it; the one kept before stays
    kept = study / "about.json"
    pub = tmp_path / "pub"
    said_in(path, "First")
    assert main([*command, "--yes", "--no-effects"], stdout=io.StringIO(), stderr=err) == 0
    before = kept.read_bytes()
    said_in(path, "Second")

    def refused(message: str, root: Path = pub) -> None:
        err = io.StringIO()
        again = ["publish", str(study), "--output", str(root), "--about", str(path)]
        assert main([*again, "--yes", "--no-effects"], stdout=io.StringIO(), stderr=err) == 1
        assert message in err.getvalue()
        assert kept.read_bytes() == before and entry_of(pub)["title"] == "First"

    (pub / ".catalog.lock").touch()
    refused(".catalog.lock")
    (pub / ".catalog.lock").unlink()
    refused("is in the study directory", study / "pub")
    refused("cannot make", tmp_path / "said.yaml" / "pub")

    def full(path: Path, text: object) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(jsonio, "replace", full)
        refused("cannot write")
    with monkeypatch.context() as patch:  # published, but it cannot be kept: said, not hidden
        real = jsonio.replace
        patch.setattr(jsonio, "replace", lambda p, t: (full if p == kept else real)(p, t))
        again = [*command, "--yes", "--no-effects"]
        err = io.StringIO()
        assert main(again, stdout=io.StringIO(), stderr=err) == 1
        assert "say --about again" in err.getvalue() and entry_of(pub)["title"] == "Second"
        assert kept.read_bytes() == before
    with pytest.raises(PublicationError, match="says something else"):  # not back to the first
        publish(load_results(study), pub)
    kept.write_text("{}")
    with pytest.raises(OptimizationError, match=r"cannot read .*about\.json: about"):
        load_results(study)
