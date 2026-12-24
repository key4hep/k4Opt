"""What a rerun of a published study takes, as its software sheet says it."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from k4opt.frozen import FrozenMap
from k4opt.publication import PublishedRequirement, SoftwareSheet, rerun_missing, rerun_steps


def _requirement(**changes: object) -> PublishedRequirement:
    values: dict[str, Any] = {
        "id": "package:ddmarlinpandora",
        "kind": "package",
        "label": "ddmarlinpandora",
        "identified": "821384f + 1 uncommitted files (verified link)",
        "used_by": ("pi0/reconstruction",),
        "state": "available",
        "access": "public",
        "notes": (),
        "facts": {"base": "821384f", "link": "verified", "rebuildable": True, "changed": 1},
        "ran": FrozenMap(
            {
                "original": "fingerprint-only",
                "files": (FrozenMap({"file": "lib/libD.so", "sha256": "1f2e" * 16}),),
            }
        ),
        "unused": False,
    }
    return PublishedRequirement(**(values | changes))


def _base(checked: str = "2026-11-12T10:00:00+00:00") -> PublishedRequirement:
    return _requirement(
        id="base",
        kind="base",
        label="Key4hep LCG devkey-head, built Sat Nov 7",
        identified="x86_64-el9-gcc16-opt, 900 packages",
        used_by=("pi0/simulation", "pi0/reconstruction"),
        notes=("a nightly: a later build overwrites its slot, and this one is then gone",),
        facts={"release": "devkey-head", "heads": {"k4geo": "1a2b3c4"}},
        ran=FrozenMap({"original": "on-cvmfs"}),
    )


def _sheet(*requirements: PublishedRequirement, **changes: object) -> SoftwareSheet:
    values: dict[str, Any] = {
        "study": "s",
        "snapshot": "0" * 64,
        "status": "Not rerun · rebuild needed",
        "checked": "2026-11-12T10:00:00+00:00",
        "first_checked": "2026-11-12T10:00:00+00:00",
        "first_status": "Not rerun · rebuild needed",
        "gaps": (),
        "altered": (),
        "not_kept": 0,
        "on_request": (),
        "requirements": requirements,
        "artifacts": (),
    }
    return SoftwareSheet(**(values | changes))


def test_a_release_is_sourced_by_its_date_and_an_unknown_stack_is_only_named() -> None:
    release = replace(
        _base(), label="Key4hep release 2026-04-08", facts=FrozenMap({"release": "2026-04-08"})
    )
    assert rerun_steps(_sheet(release))[0] == (
        "Source Key4hep release 2026-04-08: "
        "source /cvmfs/sw.hsf.org/key4hep/setup.sh -r 2026-04-08."
    )
    unknown = replace(_base(), label="unrecognized stack", facts=FrozenMap({}))
    assert rerun_steps(_sheet(unknown))[0] == "Source the stack."
    # what someone else published is not put into a command unread
    odd = replace(_base(), facts=FrozenMap({"release": "2026; rm -r ~"}))
    assert rerun_steps(_sheet(odd))[0] == "Source the stack."


def test_the_steps_of_a_rerun_say_where_each_thing_is() -> None:
    private = _requirement(
        id="input:1", kind="input", label="e.json", access="on request", facts={}, ran=None
    )
    steps = rerun_steps(_sheet(_base(), _requirement(), private))
    assert steps[0] == "Source the nightly: Key4hep LCG devkey-head, built Sat Nov 7."
    assert "Clone ddmarlinpandora at 821384f, apply its changes (published here)" in steps[1]
    assert steps[2] == "Obtain e.json (ask the author)."
    assert steps[-1].startswith("Evaluate the candidate")


def test_a_rerun_says_how_to_get_the_geometry_the_evaluators_and_k4opt() -> None:
    geometry = _requirement(
        id="geometry", kind="geometry", label="C/d.xml", identified="4 files, kept", facts={}
    )
    evaluator = _requirement(
        id="evaluator:mine", kind="evaluator", label="mine v1", access="on request", facts={}
    )
    k4opt = _requirement(id="k4opt", kind="k4opt", label="k4opt 0.1", facts={"commit": "a" * 40})
    steps = "\n".join(rerun_steps(_sheet(_base(), geometry, evaluator, k4opt)))
    assert "Restore the geometry C/d.xml (published here) and set K4GEO to it" in steps
    assert "Get the evaluator mine v1 (ask the author)" in steps
    assert f"Use k4opt at commit {'a' * 12}" in steps


def test_a_rerun_says_when_what_is_published_does_not_suffice() -> None:
    private = _requirement(
        id="input:1", kind="input", label="e.json", access="on request", facts={}, ran=None
    )
    assert rerun_missing(_sheet(_base(), _requirement())) == []
    assert rerun_missing(_sheet(_base(), private)) == ["e.json"]


def test_the_options_of_a_build_are_said_to_be_had_where_they_are() -> None:
    for configuration, had in (
        ("published", "published here"),
        ("partial", "in part here; ask the author for the rest"),
        ("on request", "ask the author"),
        ("none", "not kept"),
    ):
        build = _sheet(_requirement(facts={"configuration": configuration}))
        step = next(step for step in rerun_steps(build) if step.startswith("Clone"))
        assert f"its CMake options ({had})" in step
        short = configuration in ("partial", "on request")
        assert rerun_missing(build) == (["ddmarlinpandora build options"] if short else [])


def test_a_python_environment_a_stage_used_is_said_to_be_missing_from_a_rerun() -> None:
    used = _requirement(
        id="environment:1",
        kind="environment",
        label="a Python environment",
        identified="60 distributions",
        access="none",
        facts={},
        ran=None,
    )
    assert rerun_missing(_sheet(_base(), used)) == ["a Python environment"]
    assert any("60 distributions" in step for step in rerun_steps(_sheet(_base(), used)))
    idle = replace(used, used_by=())
    assert rerun_missing(_sheet(_base(), idle)) == []


def test_k4opts_own_changes_are_a_step_of_a_rerun() -> None:
    k4opt = _requirement(
        id="k4opt",
        kind="k4opt",
        label="k4opt 0.1",
        identified="abc1234 with uncommitted changes",
        facts={"commit": "a" * 40},
        ran=None,
    )
    checkout = _requirement(
        id="code:3",
        kind="code",
        label="k4Opt",
        identified="abc1234 + 2 uncommitted files",
        notes=("k4opt's own checkout",),
        used_by=(),
        access="on request",
        facts={},
        ran=None,
    )
    steps = "\n".join(rerun_steps(_sheet(_base(), k4opt, checkout)))
    assert "Use k4opt at commit aaaaaaaaaaaa with its local changes (ask the author)" in steps
    assert "k4Opt" in rerun_missing(_sheet(_base(), k4opt, checkout))


def test_a_published_environment_is_recreated_from_its_list() -> None:
    published = _requirement(
        id="environment:site-packages",
        kind="environment",
        label="a Python environment",
        identified="60 distributions",
        access="public",
        facts={},
        ran=None,
    )
    steps = "\n".join(rerun_steps(_sheet(_base(), published)))
    assert "pip install -r its requirements.txt (published here)" in steps
    assert rerun_missing(_sheet(_base(), published)) == []
