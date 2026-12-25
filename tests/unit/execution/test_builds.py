"""Local builds as ``k4_local_repo`` puts them in front of the stack, copied: what runs from the
copies loads nothing of the originals, or the build stays where it is (gcc, no Key4hep)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from k4opt import revision
from k4opt.execution import _builds, _snapshot
from k4opt.software.source import origins
from tests.support.checkouts import git
from tests.support.shell import Shell, write

pytestmark = pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is required")


def compiled(checkout: Path, says: str, tag: str = "disable", extra: str = "") -> Path:
    """The package in ``checkout`` built and installed: a program that loads a library, which loads
    another, that ``says`` something; with the run path the linker writes with new tags ``enable``
    or ``disable``."""
    prefix = checkout / "install"
    shutil.rmtree(prefix, ignore_errors=True)
    sources = {
        "low.c": f'const char *low(void) {{ return "{says}"; }}\n{extra}',
        "high.c": "const char *low(void); const char *high(void) { return low(); }\n",
        "tool.c": "#include <stdio.h>\nconst char *high(void);\n"
        "int main(void) { puts(high()); return 0; }\n",
    }
    for name, text in sources.items():
        write(checkout / "src" / name, text)
    (prefix / "lib").mkdir(parents=True)
    (prefix / "bin").mkdir()
    run_path = f"-Wl,--{tag}-new-dtags,-rpath,{prefix}/lib"

    def gcc(*args: str) -> None:
        subprocess.run(["gcc", *args, run_path], cwd=checkout / "src", check=True)

    into = f"-L{prefix}/lib"
    soname = "-Wl,-soname,liblow.so.1"
    gcc("-shared", "-fPIC", soname, "low.c", "-o", f"{prefix}/lib/liblow.so.1.0")
    (prefix / "lib" / "liblow.so.1").symlink_to("liblow.so.1.0")
    (prefix / "lib" / "liblow.so").symlink_to("liblow.so.1")
    gcc("-shared", "-fPIC", "high.c", "-o", f"{prefix}/lib/libhigh.so", into, "-llow")
    gcc("tool.c", "-o", f"{prefix}/bin/tool", into, "-lhigh", "-llow")
    write(prefix / "python" / "steering.py", f"WHERE = {says!r}\n")
    write(prefix / "share" / "table", says)
    write(prefix / "lib" / "cmake" / "pkgConfig.cmake", f"set(prefix {prefix})\n")
    return prefix


def set_up(shell: Shell, prefix: Path) -> None:
    """What ``k4_local_repo`` does for the build in ``prefix``."""
    given = shell.environment()
    shell.variables |= {
        "PATH": f"{prefix}/bin:{given['PATH']}",
        "LD_LIBRARY_PATH": f"{prefix}/lib:{prefix}/lib64:{given.get('LD_LIBRARY_PATH', '')}",
        "CMAKE_PREFIX_PATH": f"{prefix}:",
        "PKG_DIR": str(prefix),
    }
    shell.path.insert(0, str(prefix / "python"))


STEERING = ("python", "-P", "-c", "import steering; print(steering.WHERE)")


@pytest.mark.parametrize("tag", ["disable", "enable"])
def test_a_study_goes_on_with_the_build_it_was_started_with(tmp_path: Path, tag: str) -> None:
    shell, checkout = Shell(tmp_path), tmp_path / "pkg"
    prefix = compiled(checkout, "before", tag)
    set_up(shell, prefix)
    assert shell.run("tool") == "before\n"
    shell.freeze()
    assert shell.kept == [] and list(shell.originals.values()) == [str(prefix)]
    assert str(checkout) not in "\n".join(shell.lines)
    compiled(checkout, "after")
    assert shell.run("tool") == "after\n"
    for again in (False, True):
        if again:
            shutil.rmtree(checkout)
        assert shell.frozen("tool") == "before\n"
        assert shell.frozen(*STEERING) == "before\n"
        assert shell.frozen("sh", "-c", 'cat "$PKG_DIR/share/table"') == "before"


def test_two_builds_of_which_one_loads_the_other_are_copied_together(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    first, second = compiled(tmp_path / "one", "one"), tmp_path / "two" / "install"
    write(tmp_path / "two" / "user.c", "const char *low(void);\nint main(void) { return !low(); }")
    (second / "bin").mkdir(parents=True)
    run_path = f"-Wl,--disable-new-dtags,-rpath,{first}/lib"  # leads into the other build
    command = ["gcc", "user.c", "-o", f"{second}/bin/user", f"-L{first}/lib", "-llow", run_path]
    subprocess.run(command, cwd=tmp_path / "two", check=True)
    set_up(shell, first)
    shell.variables["PATH"] = f"{second}/bin:{shell.variables['PATH']}"
    shell.variables["CMAKE_PREFIX_PATH"] = f"{second}:{first}"
    shell.freeze()
    assert shell.kept == [] and sorted(shell.originals.values()) == [str(first), str(second)]
    shutil.rmtree(tmp_path / "one")
    shutil.rmtree(tmp_path / "two")
    shell.frozen("user")


@pytest.mark.parametrize("names", ["library", "script", "outside"])
def test_a_build_whose_copy_would_read_the_original_stays_and_is_checked(
    tmp_path: Path, names: str
) -> None:
    shell, checkout = Shell(tmp_path), tmp_path / "pkg"
    table = f'const char *table = "{checkout}/install/share/table";\n'
    prefix = compiled(checkout, "before", extra=table if names == "library" else "")
    if names == "script":
        write(prefix / "bin" / "run", f"#!/bin/sh\nexec {prefix}/bin/tool\n").chmod(0o755)
    if names == "outside":  # into the build tree, as an installation of links is
        write(checkout / "build" / "table", "x")
        (prefix / "share" / "linked").symlink_to(checkout / "build" / "table")
    set_up(shell, prefix)
    shell.freeze()
    assert shell.kept[0] == str(prefix) and shell.originals == {}
    assert shell.frozen("tool") == "before\n"
    software = "from k4opt.software import Software; print(Software.now().id)"
    then = shell.frozen("python", "-P", "-c", software)
    assert "is not copied and which the batch machines do not see" in shell.refused(checkout)
    compiled(checkout, "after")
    assert shell.frozen("python", "-P", "-c", software) != then  # which stops the study


def test_a_plain_copy_of_a_build_is_noticed_to_load_the_original(tmp_path: Path) -> None:
    prefix = compiled(tmp_path / "pkg", "one")
    fixed, plain = tmp_path / "fixed", tmp_path / "plain"
    files = _builds.installation(str(prefix), tmp_path)
    assert files is not None
    part = _snapshot.make("build", files, fixed)
    shutil.copytree(prefix, plain, symlinks=True)

    def same(copy: Path) -> bool:
        return _builds.load_the_same({str(prefix): str(copy)}, f"{prefix}/lib", f"{copy}/lib")

    assert same(fixed / part.name) and not same(plain)


def test_only_an_installation_a_variable_leads_into_is_a_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("used", "unused", "venv"):
        (tmp_path / name / "lib").mkdir(parents=True)
    write(tmp_path / "venv" / "pyvenv.cfg", "")
    given = [f"{tmp_path}/{name}" for name in ("used", "unused", "venv", "gone")]
    monkeypatch.setenv("CMAKE_PREFIX_PATH", ":".join(["", *given, "/usr", given[0]]))
    libraries = f"{tmp_path}/used/lib:{tmp_path}/venv/lib:{tmp_path}/gone/lib:/usr/lib"
    variables = {"LD_LIBRARY_PATH": libraries, "MY_NOTE": f"{tmp_path}/unused/lib"}
    assert _builds.prefixes(variables) == [given[0]]


def test_a_variable_leads_into_the_copies_wherever_it_led_into_an_original(tmp_path: Path) -> None:
    original, copy = tmp_path / "k4geo", tmp_path / "copy"
    write(original / "both", "")
    write(original / "only", "")
    write(copy / "both", "")
    places = {str(original): str(copy), str(original / "install"): "/copies/build-1"}
    for value, there in {
        f"{original}": f"{copy}",
        f"{original}/both:/usr/lib:": f"{copy}/both:/usr/lib:",
        f"{original}/only": f"{original}/only",
        f"{original}/install/lib64:{original}/install": "/copies/build-1/lib64:/copies/build-1",
        f"--path={original}/both": f"--path={copy}/both",
        f"{original}-2/both /a{original}": f"{original}-2/both /a{original}",
    }.items():
        assert _builds.moved(value, places) == there


# --- a K4GEO of one's own


def k4geo(root: Path) -> Path:
    write(root / ".gitignore", "*.log\n")
    write(root / "FCCee" / "CLD_v07" / "CLD.xml", "<lccdd/>")
    (root / "FCCee" / "CLD_v06").symlink_to("CLD_v07")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-qm", "all")
    return root


def test_a_geometry_of_ones_own_is_copied_without_what_was_built_in_it(tmp_path: Path) -> None:
    shell, root = Shell(tmp_path), k4geo(tmp_path / "k4geo")
    compact = root / "FCCee" / "CLD_v07" / "CLD.xml"
    write(root / "FCCee" / "new.xml", "<new/>")  # not committed yet
    write(root / "a.log", "")
    write(root / "build" / "CMakeCache.txt", "")
    write(root / "build" / "a.xml", "")
    prefix = compiled(root, "before")
    set_up(shell, prefix)
    shell.variables |= {"K4GEO": str(root), "LCGEO": str(root)}
    shell.freeze()
    assert shell.kept == [] and sorted(shell.originals.values()) == [str(root), str(prefix)]
    copy = next(name for name, path in shell.originals.items() if path == str(root))
    held = set(_snapshot.recorded(shell.into / copy))
    assert {"FCCee/CLD_v07/CLD.xml", "FCCee/CLD_v06", "FCCee/new.xml"} <= held
    assert not [name for name in held if name.startswith(("build", "install", "a.log"))]
    compact.write_text("<edited/>")
    shutil.rmtree(prefix)
    show = 'cat "$K4GEO/FCCee/CLD_v06/CLD.xml"; test "$K4GEO" = "$LCGEO" && tool'
    assert shell.frozen("sh", "-c", show) == "<lccdd/>before\n"


def test_a_geometry_that_leads_elsewhere_or_holds_nothing_stays(tmp_path: Path) -> None:
    root = k4geo(tmp_path / "k4geo")
    assert _builds.checkout(str(root), []) is not None
    write(tmp_path / "mine.xml", "")
    (root / "mine.xml").symlink_to(tmp_path / "mine.xml")
    assert _builds.checkout(str(root), []) is None
    (tmp_path / "empty").mkdir()
    assert _builds.checkout(str(tmp_path / "empty"), []) is None


def test_a_cldconfig_of_ones_own_is_copied_also_where_it_is_installed(tmp_path: Path) -> None:
    shell, root = Shell(tmp_path), tmp_path / "CLDConfig"
    steering = write(root / "share" / "CLDConfig" / "Pandora.py", "before\n")
    write(root / ".gitignore", "install/\n")
    git(root, "init", "-q")
    installed = write(root / "install" / "share" / "CLDConfig" / "Pandora.py", "before\n")
    for at in (root, root / "install"):
        shell.variables = {"CLDCONFIG": str(at)}
        shell.freeze()
        assert shell.kept == [] and list(shell.originals.values()) == [str(at)]
        steering.write_text("after\n")
        installed.write_text("after\n")
        show = 'cat "$CLDCONFIG/share/CLDConfig/Pandora.py"'
        assert shell.frozen("sh", "-c", show) == "before\n"
        installed.write_text("before\n")


# --- what is recorded


def test_a_copied_build_is_recorded_as_of_its_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.software import Software

    root = k4geo(tmp_path / "pkg")
    prefix = compiled(root, "one")
    write(root / "src" / "of_mine.c", "int mine;\n")
    cache = f"CMAKE_INSTALL_PREFIX:PATH={prefix}\nCMAKE_HOME_DIRECTORY:INTERNAL={root}\n"
    write(root / "build" / "CMakeCache.txt", cache)
    git(root, "add", "src")
    git(root, "commit", "-qm", "source")
    os.utime(prefix / "lib" / "liblow.so.1.0")
    files = _builds.installation(str(prefix), tmp_path)
    assert files is not None
    copy = tmp_path / "copies" / _snapshot.make("build", files, tmp_path / "copies").name
    write(root / "src" / "of_mine.c", "int edited;\n")  # after the build, before its copy
    os.utime(root / "src" / "of_mine.c", (4e9, 4e9))
    os.utime(copy / "lib" / "liblow.so.1.0", (5e9, 5e9))
    local = Software.now({"LD_LIBRARY_PATH": f"{copy}/lib"}, site=[]).local
    monkeypatch.setattr(revision, "_ORIGINALS", {})
    monkeypatch.setattr(revision, "_COPIES", {})
    assert revision.original(f"{copy}/lib") == f"{copy}/lib"
    revision.copied({}, {str(copy): str(prefix)})
    assert revision.original(f"{copy}/lib") == f"{prefix}/lib"
    (found,) = origins(local, None)
    assert (found.kind, found.prefix, found.build) == ("build", str(copy), f"{root}/build")
    assert found.git is not None and found.git.checkout == str(root) and found.stale


def test_a_copied_geometry_keeps_its_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = k4geo(tmp_path / "k4geo")
    write(root / "FCCee" / "CLD_v07" / "CLD.xml", "<edited/>")
    files = _builds.checkout(str(root), [])
    assert files is not None
    said = revision.checkout_of(root, files)
    assert said is not None
    copy = tmp_path / "copies" / _snapshot.make("build", files, tmp_path / "copies").name
    monkeypatch.setattr(revision, "_ORIGINALS", {})
    monkeypatch.setattr(revision, "_COPIES", {})
    revision.copied({copy: said}, {str(copy): str(root)})
    shutil.rmtree(root)
    recorded = revision.detect_git(copy)
    assert recorded is not None and recorded.dirty
    assert json.loads(json.dumps(recorded.to_dict()))["commit"] == said.git.commit
