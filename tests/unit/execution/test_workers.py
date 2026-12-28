"""``--workers auto``: the processors this process may use, from its affinity and its cgroup v2
quota, and how a session takes it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.execution import EvaluationSession, RunError, _cpus, _where
from k4opt.execution._cpus import cgroup_quota, usable_cpus, usable_memory
from tests.support.evaluators import by_name, cell_count
from tests.support.geometry import MINI_GEO
from tests.unit.execution.test_parallel import write_problem


@pytest.fixture(autouse=True)
def mini_k4geo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("K4GEO", str(MINI_GEO))


@pytest.fixture
def problem_file(tmp_path: Path, doc: dict[str, Any]) -> Path:
    return write_problem(tmp_path / "problem.yaml", doc)


def cgroups(tmp_path: Path, own: str, limits: dict[str, str], root: str = "/") -> tuple[Path, Path]:
    """``/proc/self/cgroup`` naming ``own`` and ``/proc/self/mountinfo`` with the cgroup2
    hierarchy mounted from ``root`` at ``tmp_path/sys/fs/cgroup``, whose ``cpu.max`` ``limits``
    are by directory relative to that mount point (``""`` for the mount point itself)."""
    point = tmp_path / "sys" / "fs" / "cgroup"
    below = own[len(root) :] if own.startswith(root) else ""
    (point / below.lstrip("/")).mkdir(parents=True, exist_ok=True)
    for directory, limit in limits.items():
        (point / directory / "cpu.max").write_text(limit + "\n")
    proc = tmp_path / "cgroup"
    proc.write_text(f"0::{own}\n")
    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(
        "24 1 253:0 / / rw,relatime shared:1 - xfs /dev/vda1 rw\n"
        f"30 24 0:27 {root} {point} rw,nosuid,nodev shared:4 - cgroup2 cgroup2 rw,nsdelegate\n"
    )
    return proc, mountinfo


@pytest.mark.parametrize(
    ("limits", "quota"),
    [
        ({}, None),
        ({"user.slice": "max 100000"}, None),
        ({"user.slice/job": "200000 100000"}, 2),
        ({"user.slice/job": "150000 100000"}, 2),  # 1.5 processors: rounded up
        ({"user.slice/job": "50000 100000"}, 1),
        ({"user.slice/job": "400000 100000", "user.slice": "300000 100000"}, 3),  # the parent's
        ({"user.slice/job": "garbled"}, None),
    ],
)
def test_the_quota_is_the_smallest_cpu_max_of_the_cgroup_and_those_above_it(
    tmp_path: Path, limits: dict[str, str], quota: int | None
) -> None:
    proc, mountinfo = cgroups(tmp_path, "/user.slice/job", limits)
    assert cgroup_quota(proc, mountinfo) == quota


def test_a_container_that_mounts_its_own_cgroup_alone_finds_its_quota(tmp_path: Path) -> None:
    # the hierarchy's /kubepods/pod7/ctr is what /sys/fs/cgroup shows: its cpu.max is there
    proc, mountinfo = cgroups(
        tmp_path, "/kubepods/pod7/ctr", {"": "200000 100000"}, root="/kubepods/pod7/ctr"
    )
    assert cgroup_quota(proc, mountinfo) == 2
    # a cgroup below it, and the mounted one above it
    proc, mountinfo = cgroups(
        tmp_path / "deeper",
        "/kubepods/pod7/ctr/init",
        {"": "400000 100000", "init": "max 100000"},
        root="/kubepods/pod7/ctr",
    )
    assert cgroup_quota(proc, mountinfo) == 4


def test_a_cgroup_outside_what_is_mounted_sees_only_the_mount_points_limit(tmp_path: Path) -> None:
    proc, mountinfo = cgroups(tmp_path, "/elsewhere/job", {"": "300000 100000"}, root="/kubepods")
    assert cgroup_quota(proc, mountinfo) == 3


def test_without_cgroups_v2_there_is_no_quota(tmp_path: Path) -> None:
    proc, mountinfo = cgroups(tmp_path, "/job", {"job": "200000 100000"})
    proc.write_text("12:cpu,cpuacct:/user.slice\n")  # cgroups v1 only
    assert cgroup_quota(proc, mountinfo) is None
    proc.write_text("0::/job\n")
    mountinfo.write_text("24 1 253:0 / / rw - xfs /dev/vda1 rw\n")  # no cgroup2 mounted
    assert cgroup_quota(proc, mountinfo) is None
    assert cgroup_quota(tmp_path / "missing", mountinfo) is None
    assert cgroup_quota(proc, tmp_path / "missing") is None


def test_usable_memory_is_the_machines_at_most_the_smallest_memory_max(tmp_path: Path) -> None:
    proc, mountinfo = cgroups(tmp_path, "/user.slice/job", {})
    point = tmp_path / "sys" / "fs" / "cgroup"
    machine = usable_memory(tmp_path / "missing", mountinfo)
    assert machine is not None and machine > 0
    assert usable_memory(proc, mountinfo) == machine  # no memory.max
    (point / "user.slice" / "memory.max").write_text("max\n")
    (point / "user.slice" / "job" / "memory.max").write_text(f"{4 * 1024**3}\n")
    assert usable_memory(proc, mountinfo) == min(machine, 4 * 1024**3)


def test_workers_that_may_not_fit_in_memory_are_warned_about(
    problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_where, "usable_memory", lambda: 3 * 1024**3)
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers=2
    ) as session:
        assert [w for w in session.warnings if "memory" in w] == [
            "2 workers may run 2 programs of the stack (ddsim, k4run) at once, about 4 GiB at "
            "2 GiB each, more than the 3.0 GiB this process may use: a program the kernel kills "
            "for memory runs again, and stops its candidate if it keeps being killed; fewer "
            "--workers?"
        ]
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers=1
    ) as session:
        assert not [w for w in session.warnings if "memory" in w]
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}
    ) as session:  # inline: one at once
        assert not [w for w in session.warnings if "memory" in w]


def test_usable_processors_are_the_affinity_at_most_the_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_cpus.os, "sched_getaffinity", lambda pid: set(range(8)))
    proc, mountinfo = cgroups(tmp_path, "/job", {"job": "300000 100000"})
    assert usable_cpus(proc, mountinfo) == 3
    proc, mountinfo = cgroups(tmp_path / "wide", "/job", {"job": "3200000 100000"})
    assert usable_cpus(proc, mountinfo) == 8
    assert usable_cpus(tmp_path / "missing", mountinfo) == 8


def test_this_machine_resolves_to_a_positive_number_of_processors() -> None:
    assert usable_cpus() >= 1


def test_auto_takes_as_many_workers_as_usable_processors(
    problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_where, "usable_cpus", lambda: 3)
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers="auto"
    ) as session:
        assert session._execution == {"backend": "process", "workers": 3}
        assert not [warning for warning in session.warnings if "processors" in warning]


def test_more_workers_than_processors_are_warned_about(
    problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_where, "usable_cpus", lambda: 1)
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers=2
    ) as session:
        assert [w for w in session.warnings if "processors" in w] == [
            "2 workers, more than the 1 processors this process may use: tasks will share "
            "processors"
        ]


ALONE = "gamma/simulation simulates with 4 threads, more than the {} worker(s) of the session: it "
ALONE += "runs alone, on 4 processors"
BEYOND = "more than the 2 processors this process may use"


@pytest.mark.parametrize(
    ("workers", "usable", "warned"),
    [
        ("auto", 2, [f"{ALONE.format(2)}, {BEYOND}"]),
        (1, 2, [f"{ALONE.format(1)}, {BEYOND}"]),
        (1, 8, [ALONE.format(1)]),
        # inline, every task runs alone anyway: only processors it does not have are told
        ("inline", 2, [f"gamma/simulation simulates with 4 threads, {BEYOND}"]),
        ("inline", 8, []),
        # within the workers, which are too many themselves: it shares processors even alone
        (
            8,
            2,
            [
                f"gamma/simulation simulates with 4 threads, {BEYOND}",
                f"8 workers, {BEYOND}: tasks will share processors",
            ],
        ),
    ],
)
def test_a_simulation_on_more_threads_than_workers_or_processors_is_warned_about(
    problem_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    workers: int | str,
    usable: int,
    warned: list[str],
) -> None:
    document = yaml.safe_load(problem_file.read_text())
    document["samples"]["gamma"]["simulation"]["numberOfThreads"] = 4
    problem_file.write_text(yaml.safe_dump(document))
    monkeypatch.setattr(_where, "usable_cpus", lambda: usable)
    with EvaluationSession.open(
        problem_file, {"test.cell_count": cell_count()}, workers=workers
    ) as session:  # type: ignore[arg-type]
        assert [w for w in session.warnings if "processors" in w] == warned


@pytest.mark.parametrize("workers", [0, -2, True, 1.5, "2", "all", None])
def test_workers_must_be_a_positive_integer_auto_or_inline(
    problem_file: Path, workers: object
) -> None:
    with pytest.raises(RunError, match="workers must be a positive integer, 'auto' or 'inline'"):
        EvaluationSession.open(problem_file, by_name(cell_count()), workers=workers)  # type: ignore[arg-type]


@pytest.mark.parametrize("command", ["evaluate", "optimize"])
def test_the_command_lines_take_a_number_auto_or_inline(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as info:
        main([command, "problem.yaml", "--workers", "many"])
    assert info.value.code == 2  # a usage error, before anything is read
    assert "expected a number of workers, auto or inline, got 'many'" in capsys.readouterr().err
