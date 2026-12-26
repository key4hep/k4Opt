"""What a stage used, from the traces of the program it ran: what a footprint holds, what it leaves
out, and when it no longer holds."""

from __future__ import annotations

import errno
import gzip
import hashlib
import json
import os
import py_compile
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.software import Footprint, Local, SoftwareError
from k4opt.software.observe import (
    ABSENT,
    EXECUTE,
    FOOTPRINT,
    MISSING,
    NAMED,
    READ,
    READ_WRITE,
    THERE,
    WRITE,
    changed_inputs,
    changes,
    covered,
    differing,
    footprint,
    identity,
    load,
    observe,
)

LOGS = {"stdout": "out.log", "stderr": "err.log", "command": "command.json"}

strace = pytest.mark.skipif(
    program.unobservable("files") is not None, reason="strace cannot trace here"
)


STARTED = 'execve("/usr/bin/true", ["true"], 0x7ffc /* 180 vars */) = 0'


def traces(directory: Path, *lines: str, name: str = "t.1") -> Path:
    """A directory of raw traces, one file with ``lines``, as strace writes them."""
    directory.mkdir(exist_ok=True)
    (directory / name).write_text("".join(f"{line}\n" for line in lines))
    return directory


def opened(path: Path | str, flags: str = "O_RDONLY|O_CLOEXEC", cwd: str = "/work") -> str:
    return f'openat(AT_FDCWD<{cwd}>, "{path}", {flags}) = 3<{path}>'


def failed(
    path: Path | str, error: str = "ENOENT (No such file or directory)", flags: str = "O_RDONLY"
) -> str:
    return f'openat(AT_FDCWD</work>, "{path}", {flags}) = -1 {error}'


def test_what_a_run_read_found_missing_and_started_is_its_footprint(tmp_path: Path) -> None:
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("1.05\n")
    listed = tmp_path / "plugins"
    listed.mkdir()
    (listed / "one.so").touch()
    found = footprint(
        traces(
            tmp_path / "raw",
            STARTED,
            opened(calibration),
            opened(listed, "O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_DIRECTORY"),
            failed(tmp_path / "absent"),
            failed(tmp_path / "secret", "EACCES (Permission denied)"),
            failed("/etc/shadow-rw", "EROFS (Read-only file system)"),
        ),
        "files",
        [],
    )
    assert found.complete
    digest = hashlib.sha256(b"1.05\n").hexdigest()
    assert found.read[str(calibration)] == f"sha256:{digest}"
    assert str(found.read[str(listed)]).startswith("names:")
    assert found.missing == (str(tmp_path / "absent"),)
    assert found.denied == {str(tmp_path / "secret"): (READ,)}
    assert found.ran == ("/usr/bin/true",)
    assert "/usr/bin/true" in found.read  # what a program is, as any file it read


@pytest.mark.parametrize(
    ("flags", "read"),
    [
        ("O_RDWR", True),  # a database opened to be queried
        ("O_RDONLY|O_CREAT, 0666", True),  # an existing file, opened as it is
        ("O_RDWR|O_APPEND", True),
        ("O_WRONLY|O_CREAT|O_TRUNC, 0666", False),  # written, never read
        ("O_WRONLY|O_APPEND", False),
        ("O_RDWR|O_TRUNC", False),  # emptied first: what it held was never read
        ("O_RDWR|O_CREAT|O_EXCL, 0600", False),  # made anew
    ],
)
def test_a_file_opened_to_be_written_too_is_still_an_input(
    tmp_path: Path, flags: str, read: bool
) -> None:
    database = tmp_path / "calibration.db"
    database.write_text("rows")
    found = footprint(traces(tmp_path / "raw", STARTED, opened(database, flags)), "files", [])
    assert (str(database) in found.read) is read


def test_a_file_opened_read_write_and_changed_by_the_run_vouches_for_nothing(
    tmp_path: Path,
) -> None:
    database = tmp_path / "cache.db"
    database.write_text("before")
    began = time.time_ns()
    time.sleep(0.02)
    database.write_text("after the run wrote it")
    line = opened(database, "O_RDWR")
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [], began)
    assert found.read[str(database)] is None


def test_a_program_started_through_a_link_retargeted_while_it_ran_vouches_for_nothing(
    tmp_path: Path,
) -> None:
    for name in ("helper-v1", "helper-v2"):
        (tmp_path / name).write_text("#!/bin/sh\n")
    current = tmp_path / "current"
    current.symlink_to("helper-v1")
    began = time.time_ns()
    time.sleep(0.02)
    current.unlink()
    current.symlink_to("helper-v2")
    line = f'execve("{current}", ["current"], 0x7ffc /* 1 var */) = 0'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [], began)
    assert found.read[str(current)] is None
    assert (
        footprint(traces(tmp_path / "again", STARTED, line), "files", []).read[str(current)]
        is not None
    )  # unchanged since it began: identified


def test_the_lines_that_could_not_be_read_are_kept(tmp_path: Path) -> None:
    found = footprint(traces(tmp_path / "raw", STARTED, "garbage"), "files", [])
    assert found.unreadable == ("garbage",)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert footprint(empty, "files", []).unreadable == ("no program started",)


@pytest.mark.parametrize(
    "line",
    [
        "socket(AF_UNIX, SOCK_STREAM, 0)         = 3<socket:[59859]>",
        'mkdir("/tmp/x", 0777)                   = -1 EEXIST (File exists)',
        'open("/etc/hosts", O_RDONLY)           = 3</etc/hosts>',
    ],
)
def test_a_short_call_strace_pads_to_its_column_is_read(tmp_path: Path, line: str) -> None:
    # strace starts what a call returned at column 40, padding a short call with spaces
    assert footprint(traces(tmp_path / "raw", STARTED, line), "files", []).complete


@pytest.mark.parametrize(
    "line",
    [
        'openat(AT_FDCWD</work>, "/etc/hosts", O_RDONLY) = ?',
        'openat(AT_FDCWD</work>, "/etc/hosts", O_RDONLY) = ? <unavailable>',
        'openat(AT_FDCWD</work>, "/etc/hosts", O_RDONLY <detached ...>',
        'stat("/etc/hosts",  <unfinished ...>)   = ?',
        'stat("/etc/hosts", )                    = ? <unavailable>',
        'newfstatat(AT_FDCWD</work>, "/etc/hosts",  <detached ...>',
        "???()                                   = ?",
    ],
)
def test_a_call_a_thread_was_killed_in_as_the_program_ended_is_no_input(
    tmp_path: Path, line: str
) -> None:
    raw = traces(tmp_path / "raw", STARTED)
    found = footprint(traces(raw, line, name="t.2"), "files", [])
    assert found.complete and "/etc/hosts" not in {*found.read, *found.missing, *found.found}


@pytest.mark.parametrize(
    "lines",
    [
        # it went on: what strace could not read is not the end of it
        ("???()                                   = ?", 'stat("/etc/hosts", {st_mode=0}) = 0'),
        ('openat(AT_FDCWD</work>, "/x", O_RDONLY <detached ...>', failed("/y")),
        # these may have done something, answered or not
        ('openat(AT_FDCWD</work>, "/x", O_WRONLY|O_CREAT|O_TRUNC, 0666 <detached ...>',),
        ('rename("/a", "/b" <detached ...>',),
        ("connect(3<socket:[1]>, {sa_family=AF_INET, sin_port=htons(80)} <detached ...>",),
        ('execve("/usr/bin/cat", ["cat"], 0x7ffc /* 1 var */ <detached ...>',),
    ],
)
def test_a_call_that_may_have_done_something_is_still_not_read(
    tmp_path: Path, lines: tuple[str, ...]
) -> None:
    raw = traces(tmp_path / "raw", STARTED)
    assert not footprint(traces(raw, *lines, name="t.2"), "files", []).complete


def test_a_relative_lookup_is_where_its_process_was(tmp_path: Path) -> None:
    line = 'openat(AT_FDCWD</some/job>, "rootlogon.C", O_RDONLY) = -1 ENOENT (No such file)'
    assert footprint(traces(tmp_path / "raw", line), "files", []).missing == (
        "/some/job/rootlogon.C",
    )


@pytest.mark.parametrize(
    "line",
    [
        # ROOT looks for the vDSO by its name, from no directory strace says
        'access("linux-vdso.so", R_OK) = -1 ENOENT (No such file or directory)',
        'stat("linux-vdso.so", 0x7ffc) = -1 ENOENT (No such file or directory)',
        'newfstatat(AT_FDCWD, "linux-vdso.so", 0x7ffc, 0) = -1 ENOENT (No such file)',
        'openat(AT_FDCWD, "linux-vdso.so", O_RDONLY) = -1 ENOENT (No such file or directory)',
    ],
)
def test_a_relative_lookup_strace_does_not_place_is_where_the_program_started(
    tmp_path: Path, line: str
) -> None:
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [], cwd=Path("/some/job"))
    assert found.missing == ("/some/job/linux-vdso.so",) and found.complete


def test_a_program_started_by_a_relative_path_is_where_the_program_started(
    tmp_path: Path,
) -> None:
    lines = (
        'execve("./job", ["job"], 0x7ffc /* 1 var */) = 0',
        'execveat(AT_FDCWD</elsewhere>, "tool", ["tool"], 0x7ffc /* 1 var */, 0) = 0',
    )
    found = footprint(traces(tmp_path / "raw", *lines), "files", [], cwd=Path("/some/job"))
    assert found.ran == ("/elsewhere/tool", "/some/job/job") and found.complete


def test_a_relative_lookup_after_a_process_changed_directory_is_not_known(tmp_path: Path) -> None:
    lookup = 'access("linux-vdso.so", R_OK) = -1 ENOENT (No such file or directory)'
    raw = traces(tmp_path / "raw", STARTED, lookup)
    traces(raw, 'chdir("/elsewhere") = 0', name="t.2")  # before or after: no one knows
    found = footprint(raw, "files", [], cwd=Path("/some/job"))
    assert found.unread == 1 and not found.complete
    assert found.unreadable == (f"from a directory a process left: {lookup}",)
    failed_move = 'chdir("/nowhere") = -1 ENOENT (No such file or directory)'
    (raw / "t.2").write_text(f"{failed_move}\n")
    assert footprint(raw, "files", [], cwd=Path("/some/job")).complete


def test_a_lookup_from_a_descriptor_strace_does_not_place_is_not_known(tmp_path: Path) -> None:
    line = 'newfstatat(5, "linux-vdso.so", 0x7ffc, 0) = -1 ENOENT (No such file or directory)'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [], cwd=Path("/some/job"))
    assert found.unread == 1 and not found.complete


def test_a_lookup_through_a_link_and_up_is_where_the_system_looked(tmp_path: Path) -> None:
    # current -> data/release/bin: current/.. is data/release, not where current is
    (tmp_path / "data" / "release" / "bin").mkdir(parents=True)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "current").symlink_to(tmp_path / "data" / "release" / "bin")
    looked = f"{tmp_path}/work/current/../calibration.dat"
    found = footprint(traces(tmp_path / "raw", STARTED, failed(looked)), "files", [])
    assert found.missing == (looked,) and found.changes() == []
    (tmp_path / "work" / "calibration.dat").touch()  # where a lexical .. would look: no matter
    assert found.changes() == []
    (tmp_path / "data" / "release" / "calibration.dat").touch()  # where the system looks
    assert found.changes() == [f"{looked} appeared"]


def test_a_relative_lookup_up_from_a_link_is_where_the_system_looked(tmp_path: Path) -> None:
    (tmp_path / "data" / "job").mkdir(parents=True)
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "job").symlink_to(tmp_path / "data" / "job")
    line = f'openat(AT_FDCWD<{tmp_path}/work/job>, "../override.json", O_RDONLY) = -1 ENOENT (x)'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    # whichever directory strace names, the path is kept as the system walks it from there
    assert found.missing == (f"{tmp_path}/work/job/../override.json",)


def test_what_the_stage_made_was_given_or_wrote_is_no_input(tmp_path: Path) -> None:
    own, given, scratch = tmp_path / "stage", tmp_path / "events.root", tmp_path / "cling.o"
    own.mkdir()
    (own / "job.py").touch()
    given.touch()
    scratch.touch()
    found = footprint(
        traces(
            tmp_path / "raw",
            opened(own / "job.py"),
            opened(given),
            opened(scratch, "O_RDWR|O_CREAT|O_EXCL, 0600"),
            opened(scratch),
            failed(own / "rootlogon.C"),
            opened("/proc/self/maps"),
            opened("/dev/urandom"),
            opened("/var/lib/sss/mc/passwd"),
        ),
        "files",
        [own, given],
    )
    assert found.read == {} and found.missing == ()


removed = pytest.mark.parametrize(
    "gone", ["<{} (deleted)>", "<{}>(deleted)"], ids=["older strace", "strace 6"]
)
"""How strace writes the path of a descriptor whose file was removed."""


@removed
def test_a_file_removed_while_it_was_open_is_the_file_it_was(tmp_path: Path, gone: str) -> None:
    scratch = tmp_path / "scratch"
    at = gone.format(scratch)
    line = (
        f'openat(AT_FDCWD</work>, "{scratch}", O_RDWR|O_CREAT|O_EXCL, 0600) = 3{at}\n'
        f'openat(AT_FDCWD</work>, "{scratch}", O_RDONLY) = 4{at}'
    )
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.complete and str(scratch) not in found.read


@removed
def test_a_file_said_to_be_removed_that_is_there_is_an_input(tmp_path: Path, gone: str) -> None:
    data = tmp_path / "inel20_48"  # as CVMFS may say of a file it still has
    data.write_text("x")
    line = f'openat(AT_FDCWD</work>, "{data}", O_RDONLY) = 19{gone.format(data)}'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.complete and found.read[str(data)] == identity(str(data))


@removed
def test_a_path_from_a_directory_said_to_be_removed_is_found_there(
    tmp_path: Path, gone: str
) -> None:
    (tmp_path / "there").write_text("x")
    at = gone.format(tmp_path)
    found = footprint(
        traces(
            tmp_path / "raw",
            STARTED,
            f'openat(6{at}, "there", O_RDONLY) = 7<{tmp_path}/there>',
            f'openat(6{at}, "absent", O_RDONLY) = -1 ENOENT (No such file or directory)',
            f'newfstatat(AT_FDCWD{at}, "unseen", 0x7f, 0) = -1 ENOENT (No such file or directory)',
            f'mkdirat(6{at}, "made", 0777) = 0',
            f'openat(AT_FDCWD</work>, "{tmp_path}/made", O_RDONLY) = 8<{tmp_path}/made>',
        ),
        "files",
        [],
    )
    assert found.complete and str(tmp_path / "there") in found.read
    assert found.missing == (str(tmp_path / "absent"), str(tmp_path / "unseen"))
    assert str(tmp_path / "made") not in found.read  # its own


def test_paths_are_read_as_strace_escapes_them(tmp_path: Path) -> None:
    odd = tmp_path / 'with "quotes" and\ta tab'
    odd.write_text("x")
    written = str(odd).replace('"', r"\"").replace("\t", r"\t")
    line = f'openat(AT_FDCWD</work>, "{written}", O_RDONLY) = 3<{written}>'
    assert str(odd) in footprint(traces(tmp_path / "raw", line), "files", []).read


def test_a_path_that_is_no_text_is_kept_and_comes_back(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    name = os.fsencode(tmp_path) + b"/data\xe9"
    with open(name, "wb") as handle:
        handle.write(b"x")
    escaped = name.replace(b"\xe9", b"\\351")
    line = b'openat(AT_FDCWD</work>, "' + escaped + b'", O_RDONLY) = 3<' + escaped + b">\n"
    (raw / "t.1").write_bytes(STARTED.encode() + b"\n" + line)
    summary, path, _ = observe(raw, "files", directory=tmp_path, own=[])
    assert path is not None and summary["complete"] is True
    assert os.fsdecode(name) in load(path).read


def test_a_connection_to_the_network_is_kept_and_a_local_socket_is_not(tmp_path: Path) -> None:
    found = footprint(
        traces(
            tmp_path / "raw",
            'connect(3<socket:[1]>, {sa_family=AF_UNIX, sun_path="/var/run/nscd/socket"}, 110)'
            " = -1 ENOENT (No such file or directory)",
            'connect(4<socket:[2]>, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("'
            '10.0.0.1")}, 16) = -1 EINPROGRESS (Operation now in progress)',
            "connect(5<socket:[3]>, {sa_family=AF_INET6, sin6_port=htons(443), sin6_flowinfo="
            'htonl(0), inet_pton(AF_INET6, "::1", &sin6_addr), sin6_scope_id=0}, 28) = 0',
        ),
        "files",
        [],
    )
    assert found.connected == ("10.0.0.1:53", "::1:443")


def test_a_datagram_to_a_local_service_is_an_input_and_to_the_system_s_own_is_not(
    tmp_path: Path,
) -> None:
    service = tmp_path / "service.sock"
    found = footprint(
        traces(
            tmp_path / "raw",
            f'sendto(3<socket:[1]>, "request", 7, 0, {{sa_family=AF_UNIX, sun_path="{service}"}},'
            " 110) = 7",
            'sendto(4<socket:[2]>, "<13>log", 7, MSG_NOSIGNAL, {sa_family=AF_UNIX, sun_path='
            '"/dev/log"}, 110) = 7',
            "sendto(5<socket:[3]>, [{nlmsg_len=20, nlmsg_type=RTM_GETLINK}, {}], 20, 0, "
            "{sa_family=AF_NETLINK, nl_pid=0, nl_groups=00000000}, 12) = 20",
            f'sendmsg(6<socket:[4]>, {{msg_name={{sa_family=AF_UNIX, sun_path="{service}2"}}, '
            "msg_namelen=110, msg_iov=[], msg_iovlen=0, msg_controllen=0, msg_flags=0}, 0) = 0",
            'sendto(7<socket:[5]>, "data", 4, 0, NULL, 0) = 4',  # on a connected socket
        ),
        "files",
        [],
    )
    assert found.connected == (f"unix:{service}", f"unix:{service}2")


def test_a_network_socket_is_network_use_without_a_connection(tmp_path: Path) -> None:
    found = footprint(
        traces(
            tmp_path / "raw",
            "socket(AF_INET, SOCK_DGRAM|SOCK_CLOEXEC, IPPROTO_IP) = 3<socket:[1]>",
            "socket(AF_INET6, SOCK_STREAM, IPPROTO_TCP) = -1 EAFNOSUPPORT (Not supported)",
            "socket(AF_UNIX, SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK, 0) = 4<socket:[2]>",
            "socket(AF_NETLINK, SOCK_RAW|SOCK_CLOEXEC, NETLINK_ROUTE) = 5<socket:[3]>",
        ),
        "files",
        [],
    )
    assert found.connected == ("AF_INET socket",)


def test_a_local_service_may_answer_with_anything_and_the_system_s_own_does_not(
    tmp_path: Path,
) -> None:
    service, absent = tmp_path / "service.sock", tmp_path / "gone.sock"
    found = footprint(
        traces(
            tmp_path / "raw",
            f'connect(3<socket:[1]>, {{sa_family=AF_UNIX, sun_path="{service}"}}, 110) = 0',
            f'connect(4<socket:[2]>, {{sa_family=AF_UNIX, sun_path="{absent}"}}, 110)'
            " = -1 ENOENT (No such file or directory)",
            'connect(5<socket:[3]>, {sa_family=AF_UNIX, sun_path="/var/lib/sss/pipes/nss"}, 110)'
            " = 0",
            'connect(6<socket:[4]>, {sa_family=AF_UNIX, sun_path="/var/run/nscd/socket"}, 110)'
            " = -1 ENOENT (No such file or directory)",
            'connect(7<socket:[5]>, {sa_family=AF_UNIX, sun_path="/run/user/1/agent"}, 110)'
            " = -1 EINPROGRESS (Operation now in progress)",
        ),
        "files",
        [],
    )
    assert found.connected == tuple(sorted(["unix:/run/user/1/agent", f"unix:{service}"]))
    assert found.missing == (str(absent),)


@pytest.mark.parametrize(
    "line",
    [
        "something strace never writes",
        'openat(AT_FDCWD</work>, "/a"',  # cut off
        'openat(AT_FDCWD, "relative", O_RDONLY) = -1 ENOENT (No such file or directory)',
        'execve("./job", ["job"], 0x7ffc /* 1 var */) = 0',
        'openat(AT_FDCWD</work>, "/a) = b", O_RDONLY) = 3</a) = b>',
    ],
)
def test_a_line_that_cannot_be_read_leaves_the_footprint_incomplete(
    tmp_path: Path, line: str
) -> None:
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.unread == 1 and not found.complete


def test_a_footprint_holds_until_what_it_found_is_otherwise(tmp_path: Path) -> None:
    calibration, listed = tmp_path / "calibration.txt", tmp_path / "plugins"
    calibration.write_text("1.05\n")
    listed.mkdir()
    absent = tmp_path / "rootmap"
    found = footprint(
        traces(tmp_path / "raw", opened(calibration), opened(listed), failed(absent)), "files", []
    )
    assert found.changes() == []

    calibration.write_text("1.10\n")
    assert found.changes() == [f"{calibration} changed"]
    calibration.write_text("1.05\n")
    assert found.changes() == []

    (listed / "new.so").touch()  # a name a scan of it would find
    assert found.changes() == [f"{listed} changed"]
    (listed / "new.so").unlink()

    absent.touch()
    assert found.changes() == [f"{absent} appeared"]
    absent.unlink()

    calibration.unlink()
    assert found.changes() == [f"{calibration} went"]


def test_a_link_retargeted_to_another_file_no_longer_holds(tmp_path: Path) -> None:
    # the old file stays as it was: only the link says what a new run would read
    old, new, link = tmp_path / "v1", tmp_path / "v2", tmp_path / "current"
    old.write_text("one")
    new.write_text("two")
    link.symlink_to(old)
    line = f'openat(AT_FDCWD</work>, "{link}", O_RDONLY) = 3<{old}>'
    found = footprint(traces(tmp_path / "raw", line), "files", [])
    assert {str(link), str(old)} <= found.read.keys()
    assert found.changes() == []
    link.unlink()
    link.symlink_to(new)
    assert found.changes() == [f"{link} changed"]


def test_a_directory_on_the_way_retargeted_no_longer_holds(tmp_path: Path) -> None:
    for name, text in (("v1", "one"), ("v2", "two")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "file").write_text(text)
    link = tmp_path / "current"
    link.symlink_to("v1")
    line = f'openat(AT_FDCWD</work>, "{link}/file", O_RDONLY) = 3<{tmp_path}/v1/file>'
    found = footprint(traces(tmp_path / "raw", line), "files", [])
    link.unlink()
    link.symlink_to("v2")
    assert found.changes() == [f"{link}/file changed"]


@pytest.mark.parametrize(
    "line",
    [
        'readlink("{link}", "v1", 4096) = 2',
        'readlinkat(AT_FDCWD</work>, "{link}", "v1", 4096) = 2',
    ],
)
def test_a_link_a_run_resolved_itself_is_an_input(tmp_path: Path, line: str) -> None:
    # as realpath() does: it opens what the link leads to by its own name, never by the link
    for name in ("v1", "v2"):
        (tmp_path / name).write_text(name)
    link = tmp_path / "current"
    link.symlink_to("v1")
    raw = traces(tmp_path / "raw", line.format(link=link), opened(tmp_path / "v1"))
    found = Footprint.from_dict(footprint(raw, "files", []).to_dict())
    assert found.found == {str(link): ("link to v1",)}
    assert found.changes() == []
    link.unlink()
    link.symlink_to("v2")
    assert found.changes() == [f"{link} leads elsewhere"]
    looked = found.looked([])
    assert differing(looked) == [str(link)]
    assert changes(looked) == [f"{link}: was a link to v1, is not now"]
    link.unlink()
    assert found.changes() == [f"{link} went"]
    assert changes(looked) == [f"{link}: was there, is gone now"]


@pytest.mark.parametrize(
    "way",
    [
        'chdir("{link}") = 0',
        'openat(AT_FDCWD</work>, "{link}", O_RDONLY|O_DIRECTORY) = 3<{real}>',
    ],
    ids=["cd", "open"],
)
def test_a_link_to_a_directory_whose_files_a_run_named_without_it_is_an_input(
    tmp_path: Path, way: str
) -> None:
    # cd current && cat file: the file is opened from the directory the link leads to
    for name in ("v1", "v2"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "file").write_text(name)
    link, file = tmp_path / "current", tmp_path / "v1" / "file"
    link.symlink_to("v1")
    line = f'openat(AT_FDCWD<{tmp_path}/v1>, "file", O_RDONLY) = 3<{file}>'
    raw = traces(tmp_path / "raw", STARTED, way.format(link=link, real=tmp_path / "v1"), line)
    found = footprint(raw, "files", [])
    assert found.complete and found.changes() == []
    link.unlink()
    link.symlink_to("v2")
    assert f"{link} leads elsewhere" in found.changes()


@pytest.mark.parametrize(
    "way",
    [
        'chdir("{link}") = 0',
        'openat(AT_FDCWD</work>, "{link}", O_RDONLY|O_DIRECTORY) = 3<{real}>',
    ],
    ids=["cd", "open"],
)
@pytest.mark.parametrize("absolute", [False, True])
def test_every_link_of_a_chain_to_a_directory_is_an_input(
    tmp_path: Path, way: str, absolute: bool
) -> None:
    # current -> releases/stable -> ../v1, whose middle link alone is moved to v2
    releases = tmp_path / "releases"
    releases.mkdir()
    for name in ("v1", "v2"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "file").write_text(name)
    link, stable, file = tmp_path / "current", releases / "stable", tmp_path / "v1" / "file"
    link.symlink_to(stable if absolute else "releases/stable")
    stable.symlink_to(tmp_path / "v1" if absolute else "../v1")
    line = f'openat(AT_FDCWD<{tmp_path}/v1>, "file", O_RDONLY) = 3<{file}>'
    raw = traces(tmp_path / "raw", STARTED, way.format(link=link, real=tmp_path / "v1"), line)
    found = footprint(raw, "files", [])
    assert found.complete and found.changes() == []
    stable.unlink()
    stable.symlink_to("../v2")
    assert f"{stable} leads elsewhere" in found.changes()


@pytest.mark.parametrize(
    ("moves", "file"),
    [
        (['chdir("{top}/current/..") = 0'], "v1/file"),
        (['chdir("current") = 0'], "v1/sub/file"),
        (['chdir("current/..") = 0'], "v1/file"),
        (['chdir("data") = 0', 'chdir("link") = 0'], "v1/sub/file"),
        (['chdir("same") = 0', 'chdir("same") = 0'], "v1/sub/file"),
    ],
    ids=["up", "relative", "relative-up", "one-after-another", "by-the-same-name"],
)
@pytest.mark.parametrize("told", ["strace", "cwd"])
def test_a_link_is_an_input_however_a_run_changed_directory_by_it(
    tmp_path: Path, moves: list[str], file: str, told: str
) -> None:
    for name in ("v1", "v2"):
        (tmp_path / name / "sub").mkdir(parents=True)
        for each in ("file", "sub/file"):
            (tmp_path / name / each).write_text(name)
    (tmp_path / "data").mkdir()
    (tmp_path / "same").mkdir()
    links = {tmp_path / "current": "{}/sub", tmp_path / "data" / "link": "../{}/sub"}
    links[tmp_path / "same" / "same"] = "../{}/sub"
    for link, to in links.items():
        link.symlink_to(to.format("v1"))
    read = tmp_path / file
    lines = [each.format(top=tmp_path) for each in moves]
    lines.append(f'openat(AT_FDCWD<{read.parent}>, "file", O_RDONLY) = 3<{read}>')
    if told == "strace":  # what the program's loader opens says where it started
        lines.insert(0, f'openat(AT_FDCWD<{tmp_path}>, "/etc/none", O_RDONLY) = -1 ENOENT (No)')
    cwd = tmp_path if told == "cwd" else None
    found = footprint(traces(tmp_path / "raw", STARTED, *lines), "files", [], cwd=cwd)
    assert found.complete and found.changes() == []
    for link, to in links.items():
        link.unlink()
        link.symlink_to(to.format("v2"))
    nested = "same/same" if "same" in moves[0] else "data/link"
    used = tmp_path / (nested if len(moves) > 1 else "current")
    assert found.changes() == [f"{used} leads elsewhere"]


@pytest.mark.parametrize("up", ["", "/.."])
def test_a_link_out_of_the_stage_s_own_directory_leads_to_inputs(tmp_path: Path, up: str) -> None:
    # os.symlink("/data/current", "input"); os.chdir("input"): the job's own link, to another's
    own, link = tmp_path / "own", tmp_path / "current"
    own.mkdir()
    for name in ("v1", "v2"):
        (tmp_path / name / "sub").mkdir(parents=True)
        (tmp_path / name / "file").write_text(name)
    to = "{}/sub" if up else "{}"
    link.symlink_to(to.format("v1"))
    (own / "input").symlink_to(link)
    raw = traces(
        tmp_path / "raw",
        STARTED,
        f'symlink("{link}", "{own}/input") = 0',
        f'chdir("{own}/input{up}") = 0',
        f'openat(AT_FDCWD<{tmp_path}/v1>, "file", O_RDONLY) = 3<{tmp_path}/v1/file>',
        f'chdir("{own}") = 0',
    )
    found = footprint(raw, "files", [own])
    assert found.complete and found.changes() == []
    assert set(found.found) == {str(link)}
    link.unlink()
    link.symlink_to(to.format("v2"))
    assert found.changes() == [f"{link} leads elsewhere"]


def test_a_link_that_leads_elsewhere_differs_whoever_made_it(tmp_path: Path) -> None:
    link = tmp_path / "current"
    link.symlink_to("v2")
    assert differing([(str(link), "link to v1")], {str(link)}) == [str(link)]
    link.unlink()
    assert differing([(str(link), "link to v1")], {str(link)}) == [str(link)]


def test_the_directory_of_a_process_is_known_by_any_name(tmp_path: Path) -> None:
    odd = tmp_path / "a>, b"
    (tmp_path / "v1").mkdir()
    odd.mkdir()
    (odd / "link").symlink_to("../v1")
    named = str(odd).replace(">", "\\76")  # as strace writes it
    raw = traces(
        tmp_path / "raw",
        STARTED,
        f'openat(AT_FDCWD<{named}>, "/etc/none", O_RDONLY) = -1 ENOENT (No such file)',
        'chdir("link") = 0',
        f'openat(AT_FDCWD<{tmp_path}/gone>(deleted), "/etc/no", O_RDONLY) = -1 ENOENT (No such)',
    )
    assert footprint(raw, "files", []).found == {str(odd / "link"): ("link to ../v1",)}


def test_a_loop_of_links_a_run_came_by_ends(tmp_path: Path) -> None:
    link = tmp_path / "loop"  # made one since the run
    link.symlink_to("loop")
    raw = traces(tmp_path / "raw", STARTED, f'chdir("{link}") = 0')
    assert footprint(raw, "files", []).found == {str(link): ("link to loop",)}


def test_a_link_the_run_made_is_no_input_however_it_is_named(tmp_path: Path) -> None:
    # made below home, which is a link, and resolved: the kernel says home by where it leads
    real, home = tmp_path / "real", tmp_path / "home"
    (real / "kept").mkdir(parents=True)
    home.symlink_to("real")
    for link in (real / "latest", real / "kept" / "link"):
        link.symlink_to("data")
    raw = traces(
        tmp_path / "raw",
        STARTED,
        f'symlink("data", "{home}/latest") = 0',
        f'readlink("{real}/latest", "data", 4096) = 4',
        f'rename("{home}/unfinished", "{home}/kept") = 0',  # a directory, with a link in it
        f'readlink("{real}/kept/link", "data", 4096) = 4',
    )
    found = footprint(raw, "files", [], since=0)
    assert set(found.read) == {"/usr/bin/true"} and not found.found


def test_a_link_retargeted_while_the_run_read_it_vouches_for_nothing(tmp_path: Path) -> None:
    link = tmp_path / "current"
    link.symlink_to("v1")
    since = os.lstat(link).st_ctime_ns
    raw = traces(tmp_path / "raw", f'readlink("{link}", "v1", 4096) = 2')
    assert footprint(raw, "files", [], since).changes() == [f"{link} could not be identified"]


def test_a_path_asked_where_it_leads_that_is_no_link_is_there(tmp_path: Path) -> None:
    raw = traces(tmp_path / "raw", f'readlink("{tmp_path}", 0x7f, 4095) = -1 EINVAL (Invalid)')
    assert footprint(raw, "files", []).found == {str(tmp_path): (NAMED,)}


def test_a_path_through_a_link_and_up_is_kept_as_the_system_walks_it(tmp_path: Path) -> None:
    (tmp_path / "real" / "bin").mkdir(parents=True)
    (tmp_path / "real" / "lib").mkdir()
    target = tmp_path / "real" / "lib" / "file"
    target.write_text("x")
    (tmp_path / "bin").symlink_to("real/bin")
    named = f"{tmp_path}/bin/../lib/file"  # no such file, were the .. taken before the link
    line = f'openat(AT_FDCWD</work>, "{named}", O_RDONLY) = 3<{target}>'
    found = footprint(traces(tmp_path / "raw", line), "files", [])
    assert found.read[named] == found.read[str(target)] is not None


def test_a_link_into_the_kernel_s_files_is_no_input(tmp_path: Path) -> None:
    line = 'openat(AT_FDCWD</work>, "/etc/mtab", O_RDONLY) = 3</proc/1/mounts>'
    assert footprint(traces(tmp_path / "raw", line), "files", []).read == {}


def test_a_file_written_through_a_link_is_no_input_by_either_name(tmp_path: Path) -> None:
    made, link = tmp_path / "made", tmp_path / "link"
    made.touch()
    link.symlink_to(made)
    lines = (
        f'openat(AT_FDCWD</work>, "{link}", O_WRONLY|O_CREAT|O_TRUNC, 0600) = 3<{made}>',
        f'openat(AT_FDCWD</work>, "{link}", O_RDONLY) = 4<{made}>',
    )
    assert footprint(traces(tmp_path / "raw", *lines), "files", []).read == {}


def test_a_file_that_changed_while_the_run_ran_never_holds(tmp_path: Path) -> None:
    file = tmp_path / "input"
    file.write_text("read")
    began = time.time_ns()
    time.sleep(0.02)  # past a tick of the clock files are stamped with
    file.write_text("changed after it was read")
    found = footprint(traces(tmp_path / "raw", opened(file)), "files", [], began)
    assert found.read == {str(file): None}
    assert found.changes() == [f"{file} could not be identified"]


@pytest.mark.parametrize(
    "making",
    [
        'rename("{tmp}/x.tmp", "{path}") = 0',
        'renameat2(AT_FDCWD<{tmp}>, "x.tmp", AT_FDCWD<{tmp}>, "made", RENAME_NOREPLACE) = 0',
        'linkat(AT_FDCWD<{tmp}>, "x.tmp", AT_FDCWD<{tmp}>, "made", 0) = 0',
        'symlink("elsewhere", "{path}") = 0',
        'symlinkat("elsewhere", AT_FDCWD<{tmp}>, "made") = 0',
        'mkdir("{path}", 0755) = 0',
        'mkdirat(AT_FDCWD<{tmp}>, "made", 0777) = 0',
    ],
)
def test_a_path_looked_for_and_then_made_by_the_run_is_its_own(tmp_path: Path, making: str) -> None:
    made = tmp_path / "made"
    made.touch()
    line = making.format(tmp=tmp_path, path=made)
    found = footprint(traces(tmp_path / "raw", STARTED, failed(made), line), "files", [])
    assert found.missing == () and found.complete


def test_a_path_another_process_made_while_the_run_ran_stays_missing(tmp_path: Path) -> None:
    # looked for, not found, defaults taken; then made by someone else before the run ended
    override = tmp_path / "override.json"
    override.touch()
    found = footprint(traces(tmp_path / "raw", STARTED, failed(override)), "files", [])
    assert found.missing == (str(override),)
    assert found.changes() == [f"{override} appeared"]


def test_a_path_found_there_by_an_exclusive_create_is_an_input(tmp_path: Path) -> None:
    # a marker probed with O_CREAT|O_EXCL: it exists, so the cached path is taken
    marker = tmp_path / "initialized"
    marker.touch()
    line = (
        f'openat(AT_FDCWD<{tmp_path}>, "initialized", O_WRONLY|O_CREAT|O_EXCL, 0600)'
        " = -1 EEXIST (File exists)"
    )
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.read[str(marker)] is not None and found.changes() == []
    marker.unlink()
    assert found.changes() == [f"{marker} went"]


def test_a_path_a_failed_call_would_have_made_stays_missing(tmp_path: Path) -> None:
    made = tmp_path / "made"
    line = f'mkdir("{made}", 0755) = -1 EROFS (Read-only file system)'
    found = footprint(traces(tmp_path / "raw", STARTED, failed(made), line), "files", [])
    assert found.missing == (str(made),)


def test_a_link_retargeted_while_the_run_ran_vouches_for_nothing(tmp_path: Path) -> None:
    # read through current -> v1; while it ran, current -> v2; both files older than the run
    old, new, link = tmp_path / "v1", tmp_path / "v2", tmp_path / "current"
    old.write_text("one")
    new.write_text("two")
    link.symlink_to(old)
    began = time.time_ns()
    time.sleep(0.02)
    link.unlink()
    link.symlink_to(new)
    line = f'openat(AT_FDCWD</work>, "{link}", O_RDONLY) = 3<{old}>'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [], began)
    assert found.read[str(link)] is None and found.read[str(old)] is not None
    assert f"{link} could not be identified" in found.changes()


def test_a_link_retargeted_and_back_while_the_run_ran_vouches_for_nothing(tmp_path: Path) -> None:
    old, link = tmp_path / "v1", tmp_path / "current"
    old.write_text("one")
    link.symlink_to(old)
    began = time.time_ns()
    time.sleep(0.02)
    link.unlink()
    link.symlink_to(old)  # where it was, made anew
    line = f'openat(AT_FDCWD</work>, "{link}", O_RDONLY) = 3<{old}>'
    assert (
        footprint(traces(tmp_path / "raw", STARTED, line), "files", [], began).read[str(link)]
        is None
    )


def test_a_relative_open_of_what_the_stage_made_says_nothing_it_needs(tmp_path: Path) -> None:
    own = tmp_path / "stage"
    line = f'open("made.root", O_RDONLY) = 3<{own}/made.root>'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [own])
    assert found.unread == 0 and found.complete


def test_a_relative_open_from_a_directory_the_trace_does_not_say_is_unread(tmp_path: Path) -> None:
    line = f'open("current.root", O_RDONLY) = 3<{tmp_path}/v1.root>'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.unread == 1 and not found.complete
    assert found.unreadable == (
        f"opened by a path relative to an unknown directory: {tmp_path}/v1.root",
    )


def test_python_s_own_cache_is_no_name_of_a_directory(tmp_path: Path) -> None:
    package = tmp_path / "helpers"
    package.mkdir()
    (package / "scale.py").touch()
    before = identity(str(package))
    (package / "__pycache__").mkdir()  # another stage imported it
    assert identity(str(package)) == before


def test_a_compiled_module_is_never_missing_whoever_makes_it(tmp_path: Path) -> None:
    cached = tmp_path / "__pycache__" / "helper.cpython-314.pyc"
    assert footprint(traces(tmp_path / "raw", failed(cached)), "files", []).missing == ()


@pytest.mark.parametrize("compiled", ["helper", "helper.v2"])
@pytest.mark.parametrize("optimized", ["", ".opt-1"])
def test_a_compiled_module_that_was_read_is_compared_by_its_source(
    tmp_path: Path, compiled: str, optimized: str
) -> None:
    """Also under the name it was opened by, through a link."""
    real, link = tmp_path / "real", tmp_path / "link"
    (real / "__pycache__").mkdir(parents=True)
    link.symlink_to(real)
    name = f"{compiled}.py"
    (real / name).write_text("LOW = 1\n")
    cached = Path("__pycache__") / f"{compiled}.cpython-314{optimized}.pyc"
    (real / cached).write_bytes(b"compiled")
    by_link = f'openat(AT_FDCWD</work>, "{link / cached}", O_RDONLY) = 3<{real / cached}>'
    run = traces(tmp_path / "raw", by_link)
    found = footprint(run, "files", [])
    assert set(found.read) == {str(real / name), str(link / name)} and not found.changes()
    (real / name).write_text("LOW = 2\n")  # Python compiles it at the next import, not now
    assert sorted(found.changes()) == [f"{link / name} changed", f"{real / name} changed"]
    (real / name).unlink()  # a module that is there only compiled
    assert set(footprint(run, "files", []).read) == {str(real / cached), str(link / cached)}


def test_a_module_compiled_in_a_directory_of_one_s_own_is_compared_by_its_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = tmp_path / "pyc"
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))  # PYTHONPYCACHEPREFIX
    source = tmp_path / "helper.v2.py"
    source.write_text("LOW = 1\n")
    cached = Path(f"{prefix}{tmp_path}", "helper.v2.cpython-314.pyc")
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"compiled")
    other = cached.with_name("other.cpython-314.pyc")
    found = footprint(traces(tmp_path / "raw", opened(cached), failed(other)), "files", [])
    assert set(found.read) == {str(source)} and found.missing == ()
    source.write_text("LOW = 2\n")
    assert found.changes() == [f"{source} changed"]


@pytest.mark.parametrize("mode", list(py_compile.PycInvalidationMode))
def test_a_module_that_ran_as_compiled_from_an_earlier_source_is_known_by_that_too(
    tmp_path: Path, mode: py_compile.PycInvalidationMode
) -> None:
    source = tmp_path / "helper.py"
    source.write_text("LOW = 1\n")
    os.utime(source, (10**9, 10**9))
    cached = Path(str(py_compile.compile(str(source), invalidation_mode=mode)))
    raw = traces(tmp_path / "raw", STARTED, opened(cached))
    before = footprint(raw, "files", [])
    time.sleep(0.05)  # past a tick of the kernel's clock
    source.write_text("LOW = 2\n")  # of the same size and time
    os.utime(source, (10**9, 10**9))
    run = [sys.executable, "-c", "import helper; print(helper.LOW)"]
    ran = subprocess.run(run, cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    unnoticed = mode is not py_compile.PycInvalidationMode.CHECKED_HASH
    assert ran == ("1\n" if unnoticed else "2\n")  # what Python itself does
    found = footprint(raw, "files", [])
    assert before.changes() == [f"{source} changed"]
    assert (str(cached) in found.read) is unnoticed and str(source) in found.read
    if unnoticed:  # compiled again, it is another module
        assert found.changes() == []
        cached.unlink()
        assert found.changes() == [f"{cached} went"]


def test_a_module_compiled_unchecked_is_known_by_that_however_late_it_was_made(
    tmp_path: Path,
) -> None:
    source = tmp_path / "helper.py"
    source.write_text("LOW = 1\n")
    never = py_compile.PycInvalidationMode.UNCHECKED_HASH
    cached = Path(str(py_compile.compile(str(source), invalidation_mode=never)))
    source.write_text("LOW = 2\n")
    os.utime(cached, (2**32, 2**32))  # copied since, say
    found = footprint(traces(tmp_path / "raw", STARTED, opened(cached)), "files", [])
    assert {str(source), str(cached)} <= set(found.read)


def test_a_module_the_run_changed_stays_unknown_where_its_compiled_file_is_elsewhere(
    tmp_path: Path,
) -> None:
    package, cache = tmp_path / "package", tmp_path / "cache"
    package.mkdir()
    cache.mkdir()
    (package / "__pycache__").symlink_to(cache)
    source, name = package / "helper.py", "helper.cpython-314.pyc"
    source.write_text("LOW = 2\n")
    (cache / name).write_bytes(b"compiled")
    raw = traces(
        tmp_path / "raw",
        STARTED,
        opened(source),
        f'openat(AT_FDCWD</work>, "{source}", O_WRONLY|O_TRUNC) = 3<{source}>',
        f'openat(AT_FDCWD</work>, "{package}/__pycache__/{name}", O_RDONLY) = 3<{cache / name}>',
    )
    assert f"{source} could not be identified" in footprint(raw, "files", []).changes()


def test_any_other_file_where_modules_are_compiled_is_an_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix, modules = tmp_path / "pyc", tmp_path / "modules"
    monkeypatch.setattr(sys, "pycache_prefix", str(prefix))
    for directory in (prefix, modules):
        directory.mkdir()
    data, compiled = prefix / "calib.txt", Path(f"{prefix}{modules}")  # that directory's modules
    unfinished = compiled / "helper.cpython-314.pyc.140234"
    raw = traces(tmp_path / "raw", STARTED, *map(failed, (data, compiled, unfinished)))
    found = footprint(raw, "files", [])
    assert found.missing == (str(data),)
    data.touch()
    assert found.changes() == [f"{data} appeared"]


def test_what_could_not_be_identified_never_holds(tmp_path: Path) -> None:
    gone = tmp_path / "gone"
    found = footprint(traces(tmp_path / "raw", opened(gone)), "files", [])
    assert found.read == {str(gone): None}
    assert found.changes() == [f"{gone} could not be identified"]


def test_a_refused_file_that_can_be_read_now_no_longer_holds(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.touch()
    assert Footprint("files", denied={str(file): (READ,)}).changes() == [f"{file} can be read now"]


def test_a_file_of_a_local_build_that_nothing_else_identifies_is_watched_as_any(
    tmp_path: Path,
) -> None:
    # the software identifies what can be loaded from a library directory: not a data file in it
    data = tmp_path / "install" / "lib" / "calibration.dat"
    data.parent.mkdir(parents=True)
    data.write_text("1\n")
    found = footprint(traces(tmp_path / "raw", opened(data)), "files", [])
    data.write_text("2\n")
    assert found.changes() == [f"{data} changed"]


def test_the_summary_says_what_was_used_and_what_nothing_else_identifies(tmp_path: Path) -> None:
    release = "/cvmfs/sft.cern.ch/lcg/releases"
    nightly = "/cvmfs/sft-nightlies.cern.ch/lcg/nightlies/devkey-head/Sat"
    latest = "/cvmfs/sft-nightlies.cern.ch/lcg/latest"  # where a nightly's packages link to
    platform = "x86_64-el9-gcc16-opt"
    local = Local("LD_LIBRARY_PATH", str(tmp_path / "install/lib"), "0" * 64, 1, 1)
    unread = Local("PYTHONPATH", str(tmp_path / "helpers"), "0" * 64, 1, 1)
    found = Footprint(
        "files",
        {
            f"{release}/Geant4/11.4.3-abcde/{platform}/lib/libG4run.so": "cvmfs:a",
            f"{nightly}/MCGenerators/sherpa/3.0.5/{platform}/lib/libSherpa.so": "cvmfs:b",
            f"{latest}/ROOT/6.40.04-edf55/{platform}/lib/libCore.so": "cvmfs:l",
            f"{nightly}/k4fwcore/HEAD/{platform}/lib/libk4FWCore.rootmap": "cvmfs:c",
            f"{nightly}/marlin/HEAD/{platform}/lib/libMarlin.components": "cvmfs:d",
            "/cvmfs/geant4.cern.ch/share/data/G4EMLOW/file": "cvmfs:e",
            "/usr/lib64/libc.so.6": "sha256:f",
            "/usr/local/lib/libbyhand.so": "sha256:g",
            "/home/someone/.rootrc": "sha256:h",
            "/cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh": "cvmfs:j",
            "/cvmfs/experiment.cern.ch/data/calibration.root": "cvmfs:k",  # data like any other
            str(tmp_path / "install/lib/libDDMarlinPandora.so"): "sha256:i",
        },
        connected=("10.0.0.1:53",),
    )
    assert found.summary([local, unread]) == {
        "level": "files",
        "complete": True,
        "packages": {  # no package by a registry
            "Geant4": "11.4.3-abcde",
            "ROOT": "6.40.04-edf55",
            "sherpa": "3.0.5",
        },
        "local": [local.path],
        "undeclared": {
            "/cvmfs/experiment.cern.ch/data/calibration.root": "cvmfs:k",
            "/home/someone/.rootrc": "sha256:h",
            "/usr/local/lib/libbyhand.so": "sha256:g",
        },
        "network": ["10.0.0.1:53"],
    }


def test_what_the_software_does_not_identify_is_undeclared_wherever_it_is(tmp_path: Path) -> None:
    library = tmp_path / "install" / "lib"
    library.mkdir(parents=True)
    for name in ("libX.so", "calibration.dat"):
        (library / name).touch()
    helpers = tmp_path / "helpers"
    (helpers / "package").mkdir(parents=True)
    for name in ("scale.py", "package/table.json"):
        (helpers / name).touch()
    local = [
        Local("LD_LIBRARY_PATH", str(library), "0" * 64, 2, 0),
        Local("PYTHONPATH", str(helpers), "0" * 64, 2, 0),
    ]
    paths = [
        str(library / "libX.so"),  # loaded through the entry: the software holds it
        str(library / "calibration.dat"),  # beside it: nothing does
        str(helpers / "scale.py"),
        str(helpers / "package" / "table.json"),
        "/opt/fcc/calibration.dat",  # no package manager's
        "/var/data/table.root",
        "/usr/share/zoneinfo/UTC",  # the system's
    ]
    found = Footprint("files", dict.fromkeys(paths, "sha256:a"))
    assert sorted(found.summary(local)["undeclared"]) == sorted(
        [paths[1], paths[3], paths[4], paths[5]]
    )
    assert covered(paths[0], local) and covered(paths[2], local)


def test_a_filesystem_that_fails_says_nothing_of_a_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt._imports import imports_of
    from k4opt.hashing import stat_of
    from k4opt.software.overlays import identified

    _, local = identified("PYTHONPATH", str(tmp_path))
    module = tmp_path / "late" / "mod.py"
    assert covered(str(module), local)  # not there yet
    module.parent.mkdir()
    module.write_text("import json\n")
    real = os.stat

    def failing(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path) == str(module.parent):
            raise OSError(errno.EIO, "Input/output error", str(path))
        return real(path, *args, **kwargs)

    def unreadable(path: Path) -> bytes:
        raise OSError(errno.ESTALE, "Stale file handle", str(path))

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        with pytest.raises(OSError, match="Input/output"):
            covered(str(module), local)
    with monkeypatch.context() as patched:
        patched.setattr(Path, "read_bytes", unreadable)
        with pytest.raises(OSError, match="Stale"):
            imports_of(str(module), None, stat_of(module))
    assert imports_of(str(module), None, stat_of(module)) == ("json",)


def test_a_module_is_identified_where_python_finds_it_from_an_entry(tmp_path: Path) -> None:
    """As the software lists them: what no import from the entry reaches is another's."""
    from k4opt.software.overlays import identified

    files = ("top.py", "space/mod.py", "pkg/__init__.py", "pkg/no-name/mod.py", "my-study/mod.py")
    for name in files:
        (tmp_path / name).parent.mkdir(exist_ok=True, parents=True)
        (tmp_path / name).write_text("")
    _, local = identified("PYTHONPATH", str(tmp_path))
    assert [name for name in files if covered(str(tmp_path / name), local)] == [*files[:4]]
    before = identified("PYTHONPATH", str(tmp_path))
    (tmp_path / files[4]).write_text("X = 1\n")
    assert identified("PYTHONPATH", str(tmp_path)) == before
    (tmp_path / files[3]).write_text("X = 1\n")
    assert identified("PYTHONPATH", str(tmp_path)) != before


def test_a_local_entry_reached_through_a_link_is_named_as_the_variable_names_it(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    entry = Local("PYTHONPATH", str(link), "0" * 64, 1, 1)
    found = Footprint("files", {str(real / "helper.py"): "sha256:a"})
    summary = found.summary([entry])
    assert summary["local"] == [str(link)] and summary["undeclared"] == {}


def test_a_local_entry_only_listed_was_not_used(tmp_path: Path) -> None:
    # Python lists every directory of its path, whatever it imports
    entry = Local("PYTHONPATH", str(tmp_path / "helpers"), "0" * 64, 1, 1)
    found = Footprint("files", {entry.path: "names:a"})
    assert found.summary([entry])["local"] == []


def test_the_libraries_level_says_what_was_loaded_and_no_more(tmp_path: Path) -> None:
    library = tmp_path / "libphysics.so"
    library.write_bytes(b"ELF")
    raw = traces(
        tmp_path / "raw",
        "   123:\tfile=libphysics.so [0];  generating link map",
        f"   123:\tcalling init: {library}",
        name="ld.123",
    )
    found = footprint(raw, "libraries", [])
    assert list(found.read) == [str(library)]
    assert not found.complete  # what else it read is not known
    assert found.summary([])["undeclared"] == {}


def test_observe_keeps_the_footprint_and_removes_the_traces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "input"
    file.write_text("x")
    raw = traces(tmp_path / "raw", opened(file))
    # synced before it has its name: read from another machine as soon as the stage's outcome
    # names it, bytes that were only written read as an empty file on EOS (another footprint)
    synced, sync = [], os.fsync

    def syncing(descriptor: int) -> None:
        synced.append((tmp_path / FOOTPRINT).exists())
        sync(descriptor)

    monkeypatch.setattr(os, "fsync", syncing)
    summary, path, _ = observe(raw, "files", directory=tmp_path, own=[])
    assert synced and not synced[0]
    assert path == tmp_path / FOOTPRINT and not raw.exists()
    assert sorted(each.name for each in tmp_path.iterdir()) == [FOOTPRINT, "input"]
    data = path.read_bytes()
    assert summary["footprint"] == {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    assert load(path).read == {str(file): identity(str(file))}


def test_the_same_run_makes_the_same_footprint_file(tmp_path: Path) -> None:
    file = tmp_path / "input"
    file.touch()
    made = []
    for name in ("one", "two"):
        directory = tmp_path / name
        directory.mkdir()
        summary, _, _ = observe(
            traces(directory / "raw", opened(file)), "files", directory=directory, own=[]
        )
        made.append(summary["footprint"])
    assert made[0] == made[1]


def test_an_input_the_filesystem_cannot_identify_when_the_run_ended_is_no_input_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the stage ran, and read a calibration file that k4opt cannot identify now (an I/O error):
    # not "could not be identified", which a stage's record takes for an input that changed
    # while it ran, a failed stage. The filesystem's error is raised, which the task's boundary
    # takes for the machine's failure
    file = tmp_path / "calibration.root"
    file.write_text("x")
    stat = os.stat

    def failing(path: object, *args: object, **more: object) -> os.stat_result:
        if os.fspath(path) == str(file):  # type: ignore[call-overload]
            raise OSError(errno.EIO, "Input/output error", str(file))
        return stat(path, *args, **more)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        raw = traces(tmp_path / "raw", opened(file))
        with pytest.raises(OSError, match="Input/output error"):
            observe(raw, "files", directory=tmp_path, own=[])
    file.unlink()  # went: the stage's own doing, recorded as not identified
    summary, _, _ = observe(
        traces(tmp_path / "raw", opened(file)), "files", directory=tmp_path, own=[]
    )
    assert summary["undeclared"] == {str(file): None}


def test_a_footprint_the_filesystem_cannot_write_is_the_machine_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = traces(tmp_path / "raw", opened("/usr/bin/true"))

    from k4opt.software import observe as observing

    def full(path: Path, data: bytes) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(observing, "replace", full)
    with pytest.raises(OSError, match="No space left on device"):
        observe(raw, "files", directory=tmp_path, own=[])


def test_a_file_on_cvmfs_is_its_content_key_and_one_cvmfs_cannot_give_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # an unchanged file on CVMFS took another identity (its bytes) where CVMFS failed to give
    # its key, which read as an input that changed. Only a file without the key falls back
    from k4opt.software import observe as observing

    monkeypatch.setattr(observing, "_CVMFS", f"{tmp_path}/")
    file = tmp_path / "libDD4hep.so"
    file.write_bytes(b"ELF")
    keys: dict[str, Exception | bytes] = {"user.hash": b"a1b2"}

    def getxattr(path: object, key: str) -> bytes:
        value = keys.get(key, OSError(errno.ENODATA, "No data available"))
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(observing.os, "getxattr", getxattr)
    then = identity(str(file))
    assert then is not None and then.startswith("cvmfs:")
    keys["user.hash"] = OSError(errno.EIO, "Input/output error")
    with pytest.raises(OSError, match="Input/output error"):
        identity(str(file))
    with pytest.raises(OSError, match="Input/output error"):
        changed_inputs({str(file): then})
    keys.clear()  # a mount that keeps no keys: the file is read
    assert str(identity(str(file))).startswith("sha256:")


def test_a_run_not_observed_says_so_and_keeps_nothing(tmp_path: Path) -> None:
    assert observe(None, "none", directory=tmp_path, own=[]) == (
        {"level": "none", "complete": False},
        None,
        None,
    )


def test_a_footprint_that_cannot_be_kept_says_why_and_the_stage_goes_on(tmp_path: Path) -> None:
    raw = traces(tmp_path / "raw", opened("/usr/bin/true"))
    summary, path, _ = observe(raw, "files", directory=tmp_path / "absent", own=[])
    assert path is None and summary["complete"] is False
    assert "footprint not kept" in str(summary["problem"])


@pytest.mark.parametrize(
    "data",
    [
        b"not gzip",
        gzip.compress(b"not json"),
        gzip.compress(b"[]"),
        gzip.compress(json.dumps({"schema": "other"}).encode()),
    ],
    ids=["not gzip", "not json", "a list", "another schema"],  # gzip writes the time into the data
)
def test_what_is_no_footprint_is_refused(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / FOOTPRINT
    path.write_bytes(data)
    with pytest.raises(SoftwareError):
        load(path)


def test_a_missing_footprint_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SoftwareError, match="no footprint"):
        load(tmp_path / FOOTPRINT)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("level", "none"),
        ("read", []),
        ("read", {"/a": 1}),
        ("missing", "/a"),
        ("ran", [1]),
        ("denied", ["/a"]),
        ("denied", {"/a": []}),
        ("denied", {"/a": ["sideways"]}),
        ("unread", -1),
        ("unread", True),
    ],
)
def test_a_footprint_that_is_not_what_one_holds_is_refused(key: str, value: object) -> None:
    data = Footprint("files").to_dict() | {key: value}
    with pytest.raises(SoftwareError):
        Footprint.from_dict(data)


def test_a_footprint_comes_back_as_it_was_written() -> None:
    found = Footprint(
        "files",
        {"/a": "sha256:a", "/b": None},
        ("/c",),
        {"/d": (READ, EXECUTE)},
        ("/e",),
        ("f:1",),
        2,
    )
    assert Footprint.from_dict(found.to_dict()) == found


def test_a_pipe_never_vouches_for_what_was_read_from_it(tmp_path: Path) -> None:
    pipe = tmp_path / "calibration"
    os.mkfifo(pipe)
    assert identity(str(pipe)) == "special"
    found = footprint(traces(tmp_path / "raw", STARTED, opened(pipe)), "files", [])
    assert found.changes() == [f"{pipe} could not be identified"]


def test_a_local_socket_no_one_was_at_is_missing_wherever_it_is(tmp_path: Path) -> None:
    line = (
        'connect(3<socket:[1]>, {sa_family=AF_UNIX, sun_path="/run/my-calibration.sock"}, 110)'
        " = -1 ENOENT (No such file or directory)"
    )
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.missing == ("/run/my-calibration.sock",)


def test_a_relative_or_abstract_local_socket_is_never_taken_for_a_file(tmp_path: Path) -> None:
    relative = (
        'connect(3<socket:[1]>, {sa_family=AF_UNIX, sun_path="calibration.sock"}, 110)'
        " = -1 ENOENT (No such file or directory)"
    )
    found = footprint(traces(tmp_path / "raw", STARTED, relative), "files", [])
    assert found.missing == () and not found.complete  # where it looked is not known
    abstract = (
        'connect(4<socket:[2]>, {sa_family=AF_UNIX, sun_path=@"/tmp/.X11-unix/X0"}, 20)'
        " = -1 ECONNREFUSED (Connection refused)"
    )
    found = footprint(traces(tmp_path / "again", STARTED, abstract), "files", [])
    assert found.connected == ("unix:@/tmp/.X11-unix/X0",) and found.missing == ()


def test_what_a_run_made_outside_its_own_directory_is_kept(tmp_path: Path) -> None:
    own, cache = tmp_path / "stage", tmp_path / "cache" / "fonts"
    lines = (
        STARTED,
        opened(cache, "O_WRONLY|O_CREAT|O_TRUNC, 0666"),
        opened(own / "events.root", "O_WRONLY|O_CREAT|O_TRUNC, 0666"),
        f'mkdir("{tmp_path}/cache", 0755) = 0',
    )
    found = footprint(traces(tmp_path / "raw", *lines), "files", [own])
    assert found.made == (str(tmp_path / "cache"), str(cache))


def test_what_appeared_of_what_a_run_looked_for_is_what_a_resume_refuses(tmp_path: Path) -> None:
    override, cache = tmp_path / "override.json", tmp_path / "cache"
    found = Footprint(
        "files",
        missing=(str(override), str(cache), "/usr/share/absent", "/cvmfs/sft.cern.ch/absent"),
    )
    assert found.appeared([]) == []
    override.touch()
    cache.touch()
    assert found.appeared([], made={str(cache)}) == [str(override)]  # the study made the cache


def test_what_a_run_looked_for_in_vain_is_found_as_it_failed(tmp_path: Path) -> None:
    absent, refused = tmp_path / "absent", tmp_path / "refused"
    refused.touch()
    found = Footprint(
        "files", missing=(str(absent), "/usr/share/absent"), denied={str(refused): (READ,)}
    )
    looked = found.looked([])
    assert looked == {(str(absent), MISSING), (str(refused), READ)}
    refused.chmod(0)
    absent.symlink_to(tmp_path / "nowhere")  # a link that leads nowhere: an open still fails
    assert differing(looked) == ([str(refused)] if os.geteuid() == 0 else [])
    (tmp_path / "nowhere").touch()  # it leads somewhere now
    refused.chmod(0o644)
    assert differing(looked) == [str(absent), str(refused)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root is refused nothing")
def test_a_refused_call_holds_while_what_it_asked_is_still_refused(tmp_path: Path) -> None:
    # a cache it may not write, a database it may not update, a program it may not run: each can
    # be read, which none of the calls asked for alone
    cache, database, program = tmp_path / "cache", tmp_path / "db.sqlite", tmp_path / "tool"
    for path in (cache, database, program):
        path.write_text("x")
        path.chmod(0o444)
    denied = "EACCES (Permission denied)"
    found = footprint(
        traces(
            tmp_path / "raw",
            STARTED,
            failed(cache, denied, "O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC"),
            failed(database, denied, "O_RDWR|O_CLOEXEC"),
            f'execve("{program}", ["tool"], 0x7ffc /* 1 vars */) = -1 {denied}',
        ),
        "files",
        [],
    )
    assert found.denied == {
        str(cache): (WRITE,),
        str(database): (READ_WRITE,),
        str(program): (EXECUTE,),
    }
    assert found.changes() == [] and differing(found.looked([])) == []
    cache.chmod(0o644)
    database.chmod(0o644)
    program.chmod(0o555)
    assert differing(found.looked([])) == sorted(map(str, (cache, database, program)))
    assert found.changes() == [
        f"{cache} can be written now",
        f"{database} can be read and written now",
        f"{program} can be run now",
    ]


def test_every_way_a_path_was_looked_for_in_vain_is_kept(tmp_path: Path) -> None:
    # one stage did not find an override; it appeared, unreadable, before another was refused it
    override = tmp_path / "override.json"
    first = Footprint("files", missing=(str(override),))
    second = Footprint("files", denied={str(override): (READ,)})
    looked = first.looked([]) | second.looked([])
    assert looked == {(str(override), MISSING), (str(override), READ)}
    override.touch(mode=0)
    assert differing(looked) == [str(override)]  # it exists, though it cannot be read


def test_inputs_that_changed_are_named(tmp_path: Path) -> None:
    same, other = tmp_path / "same", tmp_path / "other"
    same.write_text("a")
    other.write_text("a")
    held = {str(same): identity(str(same)), str(other): identity(str(other))}
    other.write_text("b")
    assert changed_inputs(held) == [str(other)]


@strace
def test_a_real_run_is_observed_with_its_children(tmp_path: Path) -> None:
    file = tmp_path / "input"
    file.write_text("x")
    work = tmp_path / "work"
    work.mkdir()
    script = f"cat {file} > made; cat made; cat absent 2>/dev/null; exit 0"
    run = program.run("sh", ["-c", script], workdir=work, logs=LOGS, observe="files")
    assert run.error is None and run.observed == "files" and run.trace == work / program.TRACE
    found = footprint(run.trace, "files", [work])
    assert found.complete, found.unreadable  # the lines it could not read, if any
    assert identity(str(file)) == found.read[str(file)]
    assert str(work / "made") not in found.read  # its own
    assert any(path.endswith("/cat") for path in found.ran)  # a child's program
    assert run.stdout.read_text() == "x"  # the program's own output, as ever


@strace
def test_a_real_run_that_uses_what_it_removed_is_observed_completely(tmp_path: Path) -> None:
    code = (
        "import os\n"
        "file = os.open('scratch', os.O_RDWR | os.O_CREAT)\n"
        "os.mkdir('directory')\n"
        "directory = os.open('directory', os.O_RDONLY)\n"
        "os.unlink('scratch')\n"
        "os.rmdir('directory')\n"
        "os.open(f'/proc/self/fd/{file}', os.O_RDONLY)\n"
        "try:\n"
        "    os.open('absent', os.O_RDONLY, dir_fd=directory)\n"
        "except FileNotFoundError:\n"
        "    pass\n"
    )
    work = tmp_path / "work"
    work.mkdir()
    run = program.run(sys.executable, ["-c", code], workdir=work, logs=LOGS, observe="files")
    assert run.error is None and run.trace is not None
    assert any(b"(deleted)" in each.read_bytes() for each in run.trace.glob("t.*"))
    found = footprint(run.trace, "files", [work], cwd=work)
    assert found.complete, found.unreadable


@strace
def test_a_run_that_ends_while_its_threads_look_at_files_is_observed_completely(
    tmp_path: Path,
) -> None:
    code = (
        "import os, threading, time\n"
        "def look():\n"
        "    while True:\n"
        "        os.stat('/etc/passwd')\n"
        "for _ in range(4):\n"
        "    threading.Thread(target=look, daemon=True).start()\n"
        "time.sleep(0.05)\n"
        "os._exit(0)\n"
    )
    for number in range(10):  # where the end finds each thread is chance
        work = tmp_path / str(number)
        work.mkdir()
        run = program.run(sys.executable, ["-c", code], workdir=work, logs=LOGS, observe="files")
        assert run.error is None and run.trace is not None
        found = footprint(run.trace, "files", [work], cwd=work)
        assert found.complete, found.unreadable


@strace
def test_a_datagram_sent_without_a_connection_is_seen(tmp_path: Path) -> None:
    code = (
        "import socket\n"
        "socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'', ('127.0.0.1', 9))\n"
    )
    run = program.run("python3", ["-c", code], workdir=tmp_path, logs=LOGS, observe="files")
    assert run.trace is not None
    assert "AF_INET socket" in footprint(run.trace, "files", [tmp_path]).connected


@strace
def test_a_datagram_sent_to_a_local_socket_without_a_connection_is_seen(tmp_path: Path) -> None:
    import socket

    address = tmp_path / "s"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as service:
        service.bind(str(address))
        code = (
            "import socket\n"
            f"socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM).sendto(b'?', {str(address)!r})\n"
        )
        run = program.run("python3", ["-c", code], workdir=tmp_path, logs=LOGS, observe="files")
    assert run.error is None and run.trace is not None
    assert f"unix:{address}" in footprint(run.trace, "files", [tmp_path]).connected


@strace
def test_a_retargeted_link_is_seen_in_a_real_run(tmp_path: Path) -> None:
    (tmp_path / "v1").write_text("one")
    (tmp_path / "v2").write_text("two")
    link = tmp_path / "current"
    link.symlink_to("v1")
    work = tmp_path / "work"
    work.mkdir()
    run = program.run("cat", [str(link)], workdir=work, logs=LOGS, observe="files")
    assert run.trace is not None
    found = footprint(run.trace, "files", [work])
    link.unlink()
    link.symlink_to("v2")
    assert found.changes() == [f"{link} changed"]


@strace
def test_a_relative_file_a_process_failed_to_open_is_found_where_it_ran(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "job").mkdir(parents=True)
    run = program.run(
        "sh",
        ["-c", "cat absent; exit 0"],
        workdir=work,
        cwd=work / "job",
        logs=LOGS,
        observe="files",
    )
    assert run.trace is not None
    assert str(work / "job" / "absent") in footprint(run.trace, "files", []).missing


def test_traces_in_which_no_program_started_are_no_complete_footprint(tmp_path: Path) -> None:
    # what a tracer that died at once, or a full disk, leaves: nothing that says nothing was read
    raw = tmp_path / "raw"
    raw.mkdir()
    summary, _, _ = observe(raw, "files", directory=tmp_path, own=[])
    assert summary["complete"] is False


# --- a file read and then written; what a run looked at without opening it -------------------


def test_a_file_read_before_the_run_wrote_it_vouches_for_nothing(tmp_path: Path) -> None:
    # a calibration updated in place: what it held when the run read it is gone
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("after")
    read, written = opened(calibration), opened(calibration, "O_WRONLY|O_CREAT|O_TRUNC")
    found = footprint(traces(tmp_path / "raw", STARTED, read, written), "files", [])
    assert found.read[str(calibration)] is None
    assert f"{calibration} could not be identified" in found.changes()


def test_a_file_the_run_wrote_and_then_read_is_its_own(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch.txt"
    scratch.write_text("made by the run")
    written, read = opened(scratch, "O_WRONLY|O_CREAT|O_TRUNC"), opened(scratch)
    found = footprint(traces(tmp_path / "raw", STARTED, written, read), "files", [])
    assert str(scratch) not in found.read and found.changes() == []


def test_a_file_one_process_read_before_another_wrote_it_vouches_for_nothing(
    tmp_path: Path,
) -> None:
    # two processes' calls are in no known order: the read may have come first
    shared = tmp_path / "shared.txt"
    shared.write_text("now")
    raw = traces(tmp_path / "raw", STARTED, opened(shared, "O_WRONLY|O_CREAT|O_TRUNC"))
    traces(raw, opened(shared), name="t.2")
    assert footprint(raw, "files", []).read[str(shared)] is None


def looked(path: Path | str, result: str = "0", call: str = "newfstatat") -> str:
    struct = "{st_mode=S_IFREG|0644, st_size=1, ...}" if result == "0" else "0x7ffc"
    if call == "access":
        return f'access("{path}", R_OK) = {result}'
    return f'{call}(AT_FDCWD</work>, "{path}", {struct}, 0) = {result}'


def test_a_path_looked_for_in_vain_without_opening_it_no_longer_holds_once_there(
    tmp_path: Path,
) -> None:
    # if Path("/calibration/use_new_algorithm").exists(): ...
    marker = tmp_path / "use_new_algorithm"
    missing = looked(marker, "-1 ENOENT (No such file or directory)")
    found = footprint(traces(tmp_path / "raw", STARTED, missing), "files", [])
    assert found.missing == (str(marker),) and found.complete
    assert found.changes() == []
    marker.touch()
    assert found.changes() == [f"{marker} appeared"]


@pytest.mark.parametrize("call", ["newfstatat", "access"])
def test_a_path_found_without_opening_it_no_longer_holds_once_gone(
    tmp_path: Path, call: str
) -> None:
    marker = tmp_path / "use_new_algorithm"
    marker.touch()
    found = footprint(traces(tmp_path / "raw", STARTED, looked(marker, call=call)), "files", [])
    assert found.found == {str(marker): (READ if call == "access" else THERE,)}
    assert str(marker) not in found.read and load_back(found) == found
    assert found.changes() == []
    marker.unlink()
    assert found.changes() == [f"{marker} went"]


def test_a_look_at_an_open_descriptor_is_its_open(tmp_path: Path) -> None:
    line = 'newfstatat(3</etc/hostname>, "", {st_mode=S_IFREG|0644, ...}, AT_EMPTY_PATH) = 0'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.found == {} and found.complete


def test_a_path_found_that_the_run_also_read_is_identified_by_what_it_read(
    tmp_path: Path,
) -> None:
    file = tmp_path / "steering.xml"
    file.write_text("<steer/>")
    found = footprint(traces(tmp_path / "raw", STARTED, looked(file), opened(file)), "files", [])
    assert found.found == {} and str(file) in found.read


def load_back(found: Footprint) -> Footprint:
    """``found`` as a stage's directory keeps it."""
    return Footprint.from_dict(json.loads(json.dumps(found.to_dict())))


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_file_an_access_call_found_readable_no_longer_holds_once_it_cannot_be_read(
    tmp_path: Path,
) -> None:
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("rows")
    line = f'access("{calibration}", R_OK) = 0'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.looked([]) >= {(str(calibration), "granted read")}
    assert found.changes() == [] and differing(found.looked([])) == []
    calibration.chmod(0)
    assert found.changes() == [f"{calibration} can no longer be read"]
    assert differing(found.looked([])) == [str(calibration)]


def test_a_file_found_by_looking_that_went_differs(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    marker.touch()
    found = footprint(traces(tmp_path / "raw", STARTED, looked(marker)), "files", [])
    assert (str(marker), THERE) in found.looked([]) and differing(found.looked([])) == []
    marker.unlink()
    assert differing(found.looked([])) == [str(marker)]


def test_a_file_appended_to_and_then_read_still_holds_what_it_held_before(
    tmp_path: Path,
) -> None:
    # appending leaves what it held before the run, which the read then read
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("before, and appended")
    appended = opened(calibration, "O_WRONLY|O_CREAT|O_APPEND")
    found = footprint(traces(tmp_path / "raw", STARTED, appended, opened(calibration)), "files", [])
    assert found.read[str(calibration)] is None


def test_a_file_made_anew_exclusively_and_then_read_is_its_own(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch.txt"
    scratch.write_text("made by the run")
    made = opened(scratch, "O_WRONLY|O_CREAT|O_EXCL")
    found = footprint(traces(tmp_path / "raw", STARTED, made, opened(scratch)), "files", [])
    assert str(scratch) not in found.read


def test_a_path_the_study_made_may_appear_but_never_go_unnoticed(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    looked = {(str(cache), MISSING)}
    cache.touch()  # made by a stage of the study: as it would find it, not as it differs
    assert differing(looked, made=[str(cache)]) == [] and differing(looked) == [str(cache)]
    found = {(str(cache), THERE), (str(cache), "granted read")}
    assert differing(found, made=[str(cache)]) == []
    cache.unlink()  # found by a later stage, then gone: the study having made it changes nothing
    assert differing(found, made=[str(cache)]) == [str(cache)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_access_call_keeps_every_mode_it_asked_together(tmp_path: Path) -> None:
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    granted = f'access("{tool}", R_OK|X_OK) = 0'
    found = footprint(traces(tmp_path / "raw", STARTED, granted), "files", [])
    assert found.found == {str(tool): ("read-execute",)}
    tool.chmod(0o644)  # still readable, no longer runnable
    assert found.changes() == [f"{tool} can no longer be read and run"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_combined_access_refused_holds_until_all_of_it_is_granted(tmp_path: Path) -> None:
    tool = tmp_path / "tool"
    tool.write_text("data")
    tool.chmod(0o644)  # readable, not runnable: R_OK|X_OK is refused
    refused = f'access("{tool}", R_OK|X_OK) = -1 EACCES (Permission denied)'
    found = footprint(traces(tmp_path / "raw", STARTED, refused), "files", [])
    assert found.denied == {str(tool): ("read-execute",)} and found.changes() == []
    tool.chmod(0o755)
    assert found.changes() == [f"{tool} can be read and run now"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_what_an_access_call_was_granted_holds_apart_from_reading_the_file(tmp_path: Path) -> None:
    # reading a file says it is there and what it holds, not that it may be written
    settings = tmp_path / "settings.xml"
    settings.write_text("<settings/>")
    granted = f'access("{settings}", W_OK) = 0'
    lines = (STARTED, granted, opened(settings))
    found = footprint(traces(tmp_path / "raw", *lines), "files", [])
    assert str(settings) in found.read and found.found == {str(settings): (WRITE,)}
    settings.chmod(0o444)
    assert found.changes() == [f"{settings} can no longer be written"]


def test_a_link_that_leads_nowhere_holds_as_each_call_looked_at_it(tmp_path: Path) -> None:
    # lstat finds the link; stat, and an open, find nothing: nothing changed, so it holds
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "nowhere")
    lines = (
        STARTED,
        looked(link, call="lstat").replace("AT_FDCWD</work>, ", ""),
        looked(link, "-1 ENOENT (No such file or directory)"),
        failed(link),
    )
    found = footprint(traces(tmp_path / "raw", *lines), "files", [])
    assert found.found == {str(link): (NAMED,)} and found.missing == (str(link),)
    assert found.changes() == [] and differing(found.looked([])) == []
    (tmp_path / "nowhere").touch()  # it leads somewhere now: stat and the open would find it
    assert found.changes() == [f"{link} appeared"]
    link.unlink()
    (tmp_path / "nowhere").unlink()
    assert found.changes() == [f"{link} went"]


def test_a_name_looked_at_without_following_links_differs_once_a_link_is_there(
    tmp_path: Path,
) -> None:
    link = tmp_path / "link"
    flags = "0x7ffc, AT_SYMLINK_NOFOLLOW"
    line = f'newfstatat(AT_FDCWD</work>, "{link}", {flags}) = -1 ENOENT (No such file or directory)'
    found = footprint(traces(tmp_path / "raw", STARTED, line), "files", [])
    assert found.found == {str(link): (ABSENT,)} and found.changes() == []
    link.symlink_to(tmp_path / "nowhere")  # nothing to follow, but lstat would find it
    assert found.changes() == [f"{link} appeared"]
    assert differing(found.looked([])) == [str(link)]
