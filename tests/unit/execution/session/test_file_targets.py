"""Values in files of a reconstruction that parameters set: found when the session opens, set in
each candidate's own copy of the job's directory, recorded, signed and reused (the fake ddsim and
the fake k4run of ``tests/support/fake_stack``, a real process)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import k4run
from k4opt.errors import XmlError
from k4opt.evaluation import EvaluationContractError
from k4opt.execution import EvaluationSession, ProvenanceError, Rejected, RunError, _session
from k4opt.problem import Domain
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError, unverified_edits
from tests.support import simulation
from tests.support.common import accepted
from tests.support.evaluators import reco_cells
from tests.support.problems import statistics
from tests.support.simulation import COLLECTION, events_with
from tests.support.stack import install_k4run
from tests.support.studies import evaluation_study
from tests.support.tracing import OBSERVE, needs_tracing
from tests.unit.execution.session.conftest import RADIUS

SETTINGS = "PandoraSettingsCLD/Settings.xml"
CUT = "/pandora/algorithm[@type='A']/Cut"
XML = """<!--
-- the license header of a file of the stack, with "--" in its comment
  -->
<pandora>
  <algorithm type = "A">
    <Cut>1.5</Cut>
  </algorithm>
  <Mode name="fast"/>
</pandora>
"""


@pytest.fixture
def job(tmp_path: Path) -> Path:
    """A reconstruction's directory: its options file and the XML settings the job reads."""
    directory = tmp_path / "CLDConfig"
    (directory / "PandoraSettingsCLD").mkdir(parents=True)
    (directory / "CLDReconstruction.py").write_text("# the job\n")
    (directory / SETTINGS).write_text(XML)
    return directory


@pytest.fixture
def reco_file(problem_file: Path, job: Path) -> Path:
    """The problem, whose evaluator reads a reconstruction whose cut ``cut`` sets."""
    doc = yaml.safe_load(problem_file.read_text())
    doc["samples"]["gamma"]["reconstruction"] = {
        "executor": "k4run",
        "directory": str(job),
        "options": "CLDReconstruction.py",
        "geometry": "compactFile",
    }
    doc["parameters"]["cut"] = {
        "type": "continuous",
        "targets": {"reconstruction": {"file": SETTINGS, "xpath": CUT}},
    }
    doc["evaluators"] = {
        "test.reco_cells": {"stage": "reconstruction", "collections": {"hits": COLLECTION}}
    }
    problem_file.write_text(yaml.safe_dump(doc))
    return problem_file


DOMAINS = {RADIUS: Domain(range=(100.0, 600.0)), "cut": Domain(range=(0.5, 3.0))}
"""What the studies of these tests search, at whose edges a session dry-runs the job."""


def opened(problem: Path, **options: Any) -> EvaluationSession:
    """A session of ``problem`` measured by ``test.reco_cells``, for a study that searches
    :data:`DOMAINS` (and ``domains``, if given)."""
    domains = DOMAINS | options.pop("domains", {})
    options.setdefault("observe", OBSERVE)
    return EvaluationSession.open(
        problem, {"test.reco_cells": reco_cells()}, domains=domains, **options
    )


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> simulation.FakeDdsim:
    """The fake ddsim, and the fake k4run, which reads its settings where it runs, as CLD's
    Pandora does."""
    fake = simulation.install(monkeypatch, events_with([1, 1, 2], [4, 5], [6, 7, 8, 9]))
    install_k4run(monkeypatch, read=[SETTINGS])
    return fake


def stage(run: Path) -> dict[str, Any]:
    data = json.loads((run / SUMMARY_NAME).read_text())
    found: dict[str, Any] = data["samples"]["gamma"]["stages"]["reconstruction"]
    return found


def rewrite(problem: Path, change: Any) -> None:
    doc = yaml.safe_load(problem.read_text())
    change(doc)
    problem.write_text(yaml.safe_dump(doc))


@needs_tracing
def test_the_job_runs_with_the_candidate_s_values_in_its_copy_and_the_record_says_so(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    with opened(reco_file) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 2.25}, tmp_path / "run", statistics(session.spec)
        )
        assert outcome.candidate.status == "valid"
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))
        identity = session.identity()
    assert (job / SETTINGS).read_text() == XML  # the original is never written
    copy = accepted(tmp_path / "run", "samples/gamma/reconstruction") / "job" / SETTINGS
    assert "<Cut>2.25</Cut>" in copy.read_text()
    log = accepted(tmp_path / "run", "samples/gamma/reconstruction") / "k4run.stdout.log"
    assert "<Cut>2.25</Cut>" in log.read_text()  # what the job read
    record = stage(tmp_path / "run")
    assert record["definition"]["edits"] == [{"file": SETTINGS, "xpath": CUT, "text": "2.25"}]
    assert record["edits"] == [
        {
            "file": SETTINGS,
            "xpath": CUT,
            "location": "/pandora/algorithm/Cut",
            "attribute": None,
            "line": 6,
            "old_value": "1.5",
            "new_value": "2.25",
        }
    ]
    (edited,) = record["edited"].values()
    assert edited["source"] == {
        key: record["files"][f"directory/{SETTINGS}"][key] for key in ("bytes", "sha256")
    }
    assert edited["opened"] is True  # observed: the job opened its copy
    assert record["signature"]["document"]["definition"]["edits"] == record["definition"]["edits"]
    assert record["varies"] == ["cut", RADIUS]  # in problem order: the YAML's
    assert identity["edits"] == [
        {
            "parameter": "cut",
            "sample": "gamma",
            "stage": "reconstruction",
            "file": SETTINGS,
            "xpath": CUT,
            "location": "/pandora/algorithm/Cut",
            "attribute": None,
            "line": 6,
            "value": "1.5",
        }
    ]


def test_only_the_reconstruction_runs_again_for_other_values_in_its_files(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    with opened(reco_file) as session:
        for name, cut in (("a", 1.0), ("b", 2.0), ("c", 1.0)):
            outcome = session.evaluate(
                {RADIUS: 450.0, "cut": cut}, tmp_path / name, statistics(session.spec)
            )
            assert outcome.candidate.status == "valid"
            CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    assert len(fake.calls) == 1  # one simulation for all three
    a, b, c = (stage(tmp_path / name) for name in "abc")
    assert a["signature"]["sha256"] != b["signature"]["sha256"]  # other values: run again
    assert "reused" not in b and b["edits"][0]["new_value"] == "2.0"
    assert c["reused"]["task"] == "gamma/reconstruction"  # the same values: reused
    assert c["signature"] == a["signature"] and "edits" not in c and "edited" not in c
    simulations = [
        json.loads((tmp_path / name / SUMMARY_NAME).read_text())["samples"]["gamma"]["stages"][
            "simulation"
        ]
        for name in "abc"
    ]
    assert [("reused" in each) for each in simulations] == [False, True, True]


def test_where_strace_cannot_trace_values_in_files_need_a_lower_observation_asked_for(
    reco_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only observing the files a program opens shows that the job read the values set in its
    files: a session that would fall back from it is refused, one told to observe less says
    what it cannot show."""
    monkeypatch.setattr(
        _session, "unobservable", lambda level: "no ptrace here" if level == "files" else None
    )
    with pytest.raises(
        RunError, match=r"files of gamma/reconstruction.*no ptrace here.*--observe libraries"
    ):
        opened(reco_file, observe="files")
    with opened(reco_file, observe="libraries") as session:
        assert any("opened: null" in warning for warning in session.warnings)


def test_a_candidate_that_reuses_an_unverified_reconstruction_says_so_too(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    with opened(reco_file, observe="none") as session:
        for name in "ab":
            outcome = session.evaluate(
                {RADIUS: 450.0, "cut": 1.0}, tmp_path / name, statistics(session.spec)
            )
            CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    a, b = (json.loads((tmp_path / name / SUMMARY_NAME).read_text()) for name in "ab")
    assert unverified_edits(a) == [("gamma/reconstruction", SETTINGS)]
    assert stage(tmp_path / "b")["reused"]["unverified"] == [SETTINGS]
    assert unverified_edits(b) == unverified_edits(a)  # it depends on the same reconstruction


@needs_tracing
def test_a_session_that_observes_files_does_not_reuse_an_unverified_reconstruction(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    """A study resumed with a stricter observation is held to it: an output made without it
    is made again, observed."""
    with opened(reco_file, observe="none") as session:
        session.evaluate({RADIUS: 450.0, "cut": 1.0}, tmp_path / "a", statistics(session.spec))
    with opened(reco_file) as session:
        session.reuse([tmp_path / "a"], resumed=True)
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 1.0}, tmp_path / "b", statistics(session.spec)
        )
    assert outcome.candidate.status == "valid"
    b = stage(tmp_path / "b")
    assert "reused" not in b and "is not known" in b["not_reused"]
    assert [edited["opened"] for edited in b["edited"].values()] == [True]


def test_values_in_files_are_set_alike_by_parallel_workers(
    tmp_path: Path, reco_file: Path, job: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support import stack

    stack.install(monkeypatch)  # the fake ddsim and podio, for the workers too
    install_k4run(monkeypatch, read=[SETTINGS])
    with opened(reco_file, workers=2) as session:
        outcomes = [
            session.evaluate(
                {RADIUS: 450.0 + index, "cut": cut}, tmp_path / str(index), statistics(session.spec)
            )
            for index, cut in enumerate((0.5, 3.0))
        ]
    assert [o.candidate.status for o in outcomes] == ["valid", "valid"]
    for index, cut in enumerate((0.5, 3.0)):
        assert stage(tmp_path / str(index))["edits"][0]["new_value"] == repr(cut)
    assert (job / SETTINGS).read_text() == XML


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (
            {"file": "PandoraSettingsCLD/Other.xml", "xpath": CUT},
            "parameters.cut.targets.reconstruction (samples.gamma.reconstruction): "
            "PandoraSettingsCLD/Other.xml is no file of",
        ),
        ({"file": SETTINGS, "xpath": "//Nope"}, "'//Nope' selects nothing"),
        ({"file": SETTINGS, "xpath": "/pandora/algorithm"}, "holds more than text"),
        ({"file": SETTINGS, "xpath": "/pandora/Mode/@size"}, "selects nothing"),
        ({"file": "CLDReconstruction.py", "xpath": CUT}, "not well-formed XML"),
        (
            [{"file": SETTINGS, "xpath": CUT}, {"file": SETTINGS, "xpath": "//Cut"}],
            "'//Cut' selects /pandora/algorithm/Cut in PandoraSettingsCLD/Settings.xml, which "
            "parameters.cut sets already",
        ),
    ],
)
def test_a_value_that_is_not_where_its_target_says_stops_the_session_opening(
    reco_file: Path, fake: simulation.FakeDdsim, target: object, message: str
) -> None:
    def change(doc: dict[str, Any]) -> None:
        doc["parameters"]["cut"]["targets"]["reconstruction"] = target

    rewrite(reco_file, change)
    with (
        pytest.raises(
            EvaluationContractError, match=message.replace("(", r"\(").replace(")", r"\)")
        ),
        opened(reco_file),
    ):
        pass


def test_a_job_the_session_could_not_try_is_tried_for_each_candidate(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    # evaluated alone, without defaults: no candidate to dry-run the job with when the session
    # opens, so each candidate's own values are tried before anything of it runs
    install_k4run(monkeypatch, read=[SETTINGS], refuse="argument --cms: invalid choice: '91'")
    with EvaluationSession.open(
        reco_file, {"test.reco_cells": reco_cells()}, observe=OBSERVE
    ) as session:
        rejected = session.evaluate(
            {RADIUS: 450.0, "cut": 2.0}, tmp_path / "run", statistics(session.spec)
        )
    assert rejected == Rejected(
        "gamma/reconstruction",
        "the job does not take its arguments: k4run: error: argument --cms: invalid choice: '91'",
    )
    assert fake.calls == [] and not (tmp_path / "run").exists()


def test_two_parameters_that_set_one_value_are_refused(
    reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    def change(doc: dict[str, Any]) -> None:
        doc["parameters"]["other"] = {
            "type": "continuous",
            "targets": {"reconstruction": {"file": SETTINGS, "xpath": "//Cut"}},
        }

    rewrite(reco_file, change)
    with (
        pytest.raises(EvaluationContractError, match=r"which parameters\.cut sets already"),
        opened(reco_file),
    ):
        pass


def test_a_file_that_changed_while_the_session_opened_is_refused(
    reco_file: Path, fake: simulation.FakeDdsim, job: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _session

    tried = _session._try_reconstructions

    def try_then_change(*args: Any) -> Any:
        tried(*args)
        (job / SETTINGS).write_text(XML.replace("1.5", "1.6"))  # before the baseline hashes it
        return None

    monkeypatch.setattr(_session, "_try_reconstructions", try_then_change)
    with (
        pytest.raises(ProvenanceError, match="changed while the session opened"),
        opened(reco_file),
    ):
        pass


def test_a_file_that_changed_before_the_dry_run_is_refused_by_it(
    reco_file: Path, fake: simulation.FakeDdsim, job: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _binding

    found = _binding.resolve_edits

    def resolve_then_change(*args: Any) -> Any:
        resolved = found(*args)
        (job / SETTINGS).write_text(XML.replace("1.5", "1.6"))
        return resolved

    monkeypatch.setattr(_binding, "resolve_edits", resolve_then_change)
    with (
        pytest.raises(
            EvaluationContractError, match="the copy is not the file that was identified"
        ),
        opened(reco_file),
    ):
        pass


@needs_tracing
def test_a_job_that_never_opens_its_edited_file_fails_and_its_record_says_so(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_k4run(monkeypatch)  # it reads its settings from elsewhere
    with opened(reco_file) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 2.0}, tmp_path / "run", statistics(session.spec)
        )
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))  # readable
        assert outcome.candidate.status == "failed"
        again = session.evaluate(
            {RADIUS: 450.0, "cut": 2.5}, tmp_path / "again", statistics(session.spec)
        )
        assert again.candidate.status == "failed"  # the session goes on
    record = stage(tmp_path / "run")
    assert record["status"] == "failed"
    assert "the program never opened" in record["message"]
    assert "they had no effect" in record["message"]
    (edited,) = record["edited"].values()
    assert edited["opened"] is False


def test_an_edit_that_fails_in_the_copy_fails_its_stage_with_a_readable_record(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.k4run import run

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise XmlError("PandoraSettingsCLD/Settings.xml: refused for the test")

    with opened(reco_file) as session:
        monkeypatch.setattr(run, "apply_edits", refuse)  # after the dry run, which prepared one
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 2.0}, tmp_path / "run", statistics(session.spec)
        )
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    assert outcome.candidate.status == "failed"
    record = stage(tmp_path / "run")
    assert "cannot prepare the reconstruction" in record["message"]
    assert "refused for the test" in record["message"]
    assert "edits" not in record and "edited" not in record and record["argv"] == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r["edits"][0].update(new_value="9.0"), "but its candidate sets"),
        (lambda r: r.pop("edited"), "edits without edited"),
        (lambda r: (r.pop("edits"), r.pop("edited")), "says nothing of the values set"),
        (lambda r: r["edits"].append(dict(r["edits"][0])), "2 edits, but its candidate sets 1"),
        (
            lambda r: next(iter(r["edited"].values())).update(opened=False),
            "never opened it, but the stage is done",
        ),
        (
            lambda r: next(iter(r["edited"].values()))["source"].update(bytes=1),
            "its source is not the file the stage identifies",
        ),
        (
            lambda r: r["files"].pop(f"directory/{SETTINGS}"),
            f"the stage identifies no files.directory/{SETTINGS}",
        ),
        (
            lambda r: next(iter(r["edited"].values())).update(opened=0),
            "opened must be true, false or null, got 0",
        ),
        (
            lambda r: next(iter(r["edited"].values()))["prepared"].update(sha256="z" * 64),
            "prepared.sha256 must be 64 hexadecimal digits",
        ),
    ],
)
def test_a_record_whose_edits_do_not_hold_up_is_refused(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, change: Any, message: str
) -> None:
    with opened(reco_file) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 2.0}, tmp_path / "run", statistics(session.spec)
        )
        spec = session.spec
    summary = json.loads(json.dumps(outcome.summary))
    change(summary["samples"]["gamma"]["stages"]["reconstruction"])
    with pytest.raises(RecordError, match=message):
        CheckedRecord.from_summary(spec, summary)


def test_a_record_is_read_back_without_the_job_s_directory(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim, job: Path
) -> None:
    import shutil

    with opened(reco_file) as session:
        outcome = session.evaluate(
            {RADIUS: 450.0, "cut": 2.0}, tmp_path / "run", statistics(session.spec)
        )
        spec = session.spec
    shutil.rmtree(job)
    shutil.rmtree(accepted(tmp_path / "run", "samples/gamma/reconstruction") / "job")
    summary = json.loads((tmp_path / "run" / SUMMARY_NAME).read_text())
    assert CheckedRecord.from_summary(spec, summary).status == outcome.candidate.status


def test_the_dry_run_shows_each_value_from_now_to_the_candidate_s(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    import io

    from k4opt.cli import main

    out = io.StringIO()
    code = main(
        [
            "evaluate",
            str(evaluation_study(reco_file)),
            "--evaluator",
            "test.reco_cells=tests/support/reco_cells.py:RecoCells",
            "--param",
            f"{RADIUS}=450",
            "--param",
            "cut=2.5",
            "--dry-run",
        ],
        stdout=out,
        stderr=io.StringIO(),
    )
    assert code == 0, out.getvalue()
    text = out.getvalue()
    assert f"  reconstruction: {SETTINGS}: {CUT}\n    gamma: 1.5 -> 2.5\n" in text


def test_a_value_in_the_files_of_one_sample_runs_that_sample_s_reconstruction_alone_again(
    tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    def change(doc: dict[str, Any]) -> None:
        pion = json.loads(json.dumps(doc["samples"]["gamma"]))
        pion["generation"]["particle"] = "pi-"
        pion["generation"]["momentum"] = pion["generation"].pop("energy")
        doc["samples"]["pion"] = pion
        doc["evaluators"]["test.reco_cells"]["samples"] = ["gamma", "pion"]
        doc["parameters"]["cut"]["targets"]["reconstruction"]["samples"] = ["pion"]

    rewrite(reco_file, change)
    with opened(reco_file) as session:
        for name, cut in (("a", 1.0), ("b", 2.0)):
            outcome = session.evaluate(
                {RADIUS: 450.0, "cut": cut}, tmp_path / name, statistics(session.spec)
            )
            assert outcome.candidate.status == "valid"
            CheckedRecord.from_summary(session.spec, dict(outcome.summary))
    stages = json.loads((tmp_path / "b" / SUMMARY_NAME).read_text())["samples"]
    assert stages["gamma"]["stages"]["reconstruction"]["reused"]["task"] == "gamma/reconstruction"
    assert "reused" not in stages["pion"]["stages"]["reconstruction"]
    assert stages["pion"]["stages"]["reconstruction"]["edits"][0]["new_value"] == "2.0"
    assert "edits" not in stages["gamma"]["stages"]["reconstruction"]["definition"]


def test_a_dry_run_gives_every_destination_of_a_parameter_its_one_value(
    reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    """One parameter sets two values of the settings and an argument of the job: each variant the
    dry runs try is one its candidates can be, never the two values apart."""
    from k4opt.execution._conditions import StageContext
    from k4opt.execution._reconstruction import _variants
    from k4opt.problem import load_problem

    def change(doc: dict[str, Any]) -> None:
        doc["parameters"]["cut"]["targets"]["reconstruction"] = [
            {"file": SETTINGS, "xpath": CUT},
            {"file": SETTINGS, "xpath": "/pandora/Mode/@name"},
            "cms",
        ]
        doc["parameters"]["other"] = {
            "type": "categorical",
            "choices": ["fast", "slow"],
            "targets": {"reconstruction": {"file": SETTINGS, "xpath": "//algorithm/@type"}},
        }

    rewrite(reco_file, change)
    spec = load_problem(reco_file)
    domains = DOMAINS | {"other": Domain(values=("fast", "slow"))}
    variants = _variants(StageContext.of(spec, "gamma"), spec, domains, {}, {})
    seen = []
    for _, stage in variants:
        texts = {edit.xpath: edit.text for edit in stage.edits}
        assert texts[CUT] == texts["/pandora/Mode/@name"] == repr(stage.options["cms"])
        seen.append((texts[CUT], texts["//algorithm/@type"]))
    assert seen == [("0.5", "fast"), ("3.0", "fast"), ("0.5", "slow")]
    first = "parameters.cut = 0.5, parameters.other = 'fast'"
    assert variants[0][0] == first  # the base: each at the first end of its domain
    assert variants[1][0] == "parameters.cut = 3.0"
    with opened(reco_file, domains=domains) as session:
        assert session.spec == spec  # every variant taken: the session opens


def test_a_standalone_session_tries_each_candidate_s_values_in_the_job_s_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, reco_file: Path, fake: simulation.FakeDdsim
) -> None:
    # evaluated alone, a candidate may give any value: the job is tried with its own, not only
    # once with the defaults when the session opens
    doc = yaml.safe_load(reco_file.read_text())
    doc["parameters"][RADIUS]["default"] = 450.0
    doc["parameters"]["cut"]["default"] = 1.5
    reco_file.write_text(yaml.safe_dump(doc))
    install_k4run(monkeypatch)
    tried: list[list[str]] = []
    dry_run = k4run.dry_run

    def spy(**kwargs: Any) -> Any:
        tried.append([edit.text for edit in kwargs["edits"]])
        return dry_run(**kwargs)

    monkeypatch.setattr(k4run, "dry_run", spy)
    with EvaluationSession.open(
        reco_file, {"test.reco_cells": reco_cells()}, observe=OBSERVE
    ) as session:
        assert tried == []  # no candidate yet: nothing to try
        session.check({"cut": 2.5}, statistics(session.spec))
        session.check({}, statistics(session.spec))  # the default
    assert tried == [["2.5"], ["1.5"]]
