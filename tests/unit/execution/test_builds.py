"""Local builds as ``k4_local_repo`` puts them in front of the stack, copied: what runs from the
copies loads nothing of the originals, or the build stays where it is (gcc, no Key4hep)."""

from __future__ import annotations

import os
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from k4opt import revision, workspace
from k4opt.execution import _builds, _snapshot
from k4opt.geometry import GeometrySource
from k4opt.software.source import origins
from tests.support.checkouts import git
from tests.support.shell import Shell, write

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("gcc") is None, reason="gcc on Linux is required"
)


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
        "PKG_CONFIG_PATH": f"{prefix}/lib/pkgconfig:{prefix}/lib64/pkgconfig:",  # there or not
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
    (copy,) = [shell.into / name for name in shell.originals]
    for name in ("lib/libhigh.so", "bin/tool"):  # nor where a plugin they load is looked for
        assert os.fsencode(checkout) not in (copy / name).read_bytes()
        bare = {"LD_LIBRARY_PATH": ""}
        found = subprocess.run(["ldd", copy / name], env=bare, capture_output=True, text=True)
        assert f"liblow.so.1 => {copy}/" in found.stdout.replace("lib//", "lib/"), found.stdout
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


@pytest.mark.parametrize(
    "names", ["library", "plugin", "script", "wrapper.sh", "outside", "damaged"]
)
def test_a_build_whose_copy_would_read_the_original_stays_and_is_checked(
    tmp_path: Path, names: str
) -> None:
    shell, checkout = Shell(tmp_path), tmp_path / "pkg"
    # a table it reads, or a plugin it loads by itself
    named = {"library": "share/table", "plugin": "lib/libhigh.so"}.get(names)
    table = f'const char *table = "{checkout}/install/{named}";\n' if named else ""
    prefix = compiled(checkout, "before", extra=table)
    if names == "script":
        write(prefix / "bin" / "run", f"#!/bin/sh\nexec {prefix}/bin/tool\n").chmod(0o755)
    if names == "wrapper.sh":
        write(prefix / "bin" / names, f"#!/bin/sh\nexec {prefix}/bin/tool\n").chmod(0o755)
    if names == "outside":  # into the build tree, as an installation of links is
        write(checkout / "build" / "table", "x")
        (prefix / "share" / "linked").symlink_to(checkout / "build" / "table")
    if names == "damaged":
        write(prefix / "lib" / "cut.so", "\x7fELF\x02\x01")
    set_up(shell, prefix)
    shell.freeze()
    assert shell.kept[0] == str(prefix) and shell.originals == {}
    assert shell.why[str(prefix)].startswith(
        {
            "script": "bin/run contains the path",
            "wrapper.sh": "bin/wrapper.sh contains the path",
            "outside": "share/linked links to",
            "damaged": "lib/cut.so is not a library",
        }.get(names, "lib/liblow.so.1.0 contains the path")
    )
    assert shell.frozen("tool") == "before\n"
    software = "from k4opt.software import Software; print(Software.now().id)"
    then = shell.frozen("python", "-P", "-c", software)
    assert "is not copied and which the batch machines do not see" in shell.refused(checkout)
    compiled(checkout, "after")
    assert shell.frozen("python", "-P", "-c", software) != then  # which stops the study


def test_a_run_path_leads_into_the_copy_or_the_build_stays(tmp_path: Path) -> None:
    prefix = str(tmp_path / "pkg" / "install")
    given = os.fsencode(f"{prefix}/lib:/cvmfs/stack/lib")
    found = _builds._run_path(given, prefix, "lib/a.so")
    own, stack = os.fsdecode(found).split(":")
    assert len(found) == len(given) and stack == "/cvmfs/stack/lib"
    assert os.path.normpath(own.replace("$ORIGIN", "/copy/lib")) == "/copy/lib"
    with pytest.raises(_builds.StaysError, match="too short"):
        _builds._run_path(b"/opt/k4/lib", "/opt/k4", "lib/a.so")
    (tmp_path / "pkg" / ".git").mkdir(parents=True)
    (tmp_path / "pkg" / "build" / "lib").mkdir(parents=True)
    with pytest.raises(_builds.StaysError, match=r"build/lib, which is not copied"):
        _builds._run_path(os.fsencode(f"{tmp_path}/pkg/build/lib:{prefix}/lib"), prefix, "lib/a.so")


def test_a_build_that_stays_stays_with_its_python_modules(tmp_path: Path) -> None:
    shell, prefix = Shell(tmp_path), tmp_path / "pkg" / "install"
    write(prefix / "python" / "steering.py", f"WHERE = {str(prefix)!r}\n")
    shell.path.insert(0, str(prefix / "python"))
    shell.variables["CMAKE_PREFIX_PATH"] = str(prefix)  # and no library on LD_LIBRARY_PATH
    shell.freeze()
    assert set(shell.kept) == {str(prefix), f"{prefix}/python"}
    assert shell.frozen(*STEERING) == f"{prefix}\n"


def test_a_build_named_through_a_link_is_copied_once_for_every_name(tmp_path: Path) -> None:
    shell, prefix = Shell(tmp_path), compiled(tmp_path / "pkg", "before")
    (tmp_path / "work").symlink_to(tmp_path / "pkg")
    set_up(shell, tmp_path / "work" / "install")
    shell.variables["CMAKE_PREFIX_PATH"] += str(prefix)
    shell.path[0] = str(prefix / "python")
    shell.freeze()
    assert shell.kept == [] and len(shell.originals) == 1
    shutil.rmtree(tmp_path / "pkg")
    assert shell.frozen("tool") == "before\n" == shell.frozen(*STEERING)


def test_a_build_that_stays_and_loads_another_keeps_that_one_too(tmp_path: Path) -> None:
    """Else the one that stays would load the other's original, which nothing would check."""
    shell, first = Shell(tmp_path), compiled(tmp_path / "one", "one")
    second = tmp_path / "two" / "install"
    write(second / "bin" / "run", f"#!/bin/sh\nexec {second}/bin/user\n").chmod(0o755)
    write(tmp_path / "two" / "user.c", "const char *low(void);\nint main(void) { return !low(); }")
    run_path = f"-Wl,--disable-new-dtags,-rpath,{first}/lib"
    command = ["gcc", "user.c", "-o", f"{second}/bin/user", f"-L{first}/lib", "-llow", run_path]
    subprocess.run(command, cwd=tmp_path / "two", check=True)
    set_up(shell, first)
    shell.variables["PATH"] = f"{second}/bin:{shell.variables['PATH']}"
    third = tmp_path / "three" / "install"  # which has to do with neither
    write(third / "bin" / "other", "#!/bin/sh\necho 3\n").chmod(0o755)
    shell.variables["PATH"] = f"{third}/bin:{shell.variables['PATH']}"
    shell.variables["CMAKE_PREFIX_PATH"] = f"{second}:{first}:{third}"
    parts, _, _ = shell.freeze()
    assert list(shell.originals.values()) == [str(third)]
    assert {str(first), str(second)} <= set(shell.kept) and str(third) not in shell.kept
    assert len([part for part in parts if part.startswith("build-")]) == 1
    assert shell.why[str(first)].endswith(
        "two/install, which is not copied either, loads a library of it"
    )


def test_a_build_of_which_a_library_is_preloaded_is_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = compiled(tmp_path / "pkg", "one")
    part = _snapshot.make("build", _builds.installation(str(prefix), tmp_path), tmp_path / "at")
    copy = tmp_path / "at" / part.name
    monkeypatch.setenv("LD_PRELOAD", f"{prefix}/lib/libhigh.so")
    places = {str(prefix): str(copy)}
    assert _builds.loading_otherwise(places, f"{prefix}/lib", f"{copy}/lib") == {}


def test_a_build_with_links_to_its_directories_is_copied_with_them(tmp_path: Path) -> None:
    shell, checkout = Shell(tmp_path), tmp_path / "pkg"
    prefix = compiled(checkout, "before")
    (prefix / "lib64").symlink_to("lib")  # of rewritten libraries
    (prefix / "tables").symlink_to(prefix / "share")  # of files as they are
    (prefix / "share" / "top").symlink_to("..")
    (prefix / "lib" / "a-first").symlink_to("/usr/bin/env")  # the system's: a link in the copy
    set_up(shell, prefix)
    libraries = shell.variables["LD_LIBRARY_PATH"]
    shell.variables["LD_LIBRARY_PATH"] = libraries.replace(f"{prefix}/lib:", "")
    parts, _, _ = shell.freeze()
    assert shell.kept == []
    (copy,) = [shell.into / part for part in parts if part.startswith("build-")]
    assert (copy / "lib64").resolve() == copy / "lib" and (copy / "share/top").resolve() == copy
    shutil.rmtree(checkout)
    assert shell.frozen("tool") == "before\n"
    assert shell.frozen("sh", "-c", 'cat "$PKG_DIR/tables/table"') == "before"


def test_a_plain_copy_of_a_build_is_noticed_to_load_the_original(tmp_path: Path) -> None:
    prefix = compiled(tmp_path / "pkg", "one")
    fixed, plain = tmp_path / "fixed", tmp_path / "plain"
    files = _builds.installation(str(prefix), tmp_path)
    part = _snapshot.make("build", files, fixed)
    shutil.copytree(prefix, plain, symlinks=True)

    def differ(copy: Path) -> dict[str, set[str]]:
        places = {str(prefix): str(copy)}
        return _builds.loading_otherwise(places, f"{prefix}/lib", f"{copy}/lib")

    assert differ(fixed / part.name) == {} and differ(plain) == {str(prefix): {str(prefix)}}


def test_only_an_installation_a_variable_leads_into_is_a_build(tmp_path: Path) -> None:
    for name in ("used", "unused", "venv"):
        (tmp_path / name / "lib").mkdir(parents=True)
    write(tmp_path / "venv" / "pyvenv.cfg", "")
    given = [f"{tmp_path}/{name}" for name in ("used", "unused", "venv", "gone")]
    libraries = f"{tmp_path}/used/lib:{tmp_path}/venv/lib:{tmp_path}/gone/lib:/usr/lib"
    variables = {"LD_LIBRARY_PATH": libraries, "MY_NOTE": f"{tmp_path}/unused/lib"}
    variables["CMAKE_PREFIX_PATH"] = ":".join(["", *given, "/usr", given[0]])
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
    # one that is not there yet: a later build may make it, or the study itself
    plots = f"{original}/plots"
    assert _builds.moved(plots, places) == f"{copy}/plots"
    assert _builds.moved(plots, places, made_later=False) == plots
    assert _builds.searched("LD_LIBRARY_PATH") and not _builds.searched("MY_PLOTS")
    below = {str(original / "install"): f"{original}/runs/build-1", str(original): str(copy)}
    assert _builds.moved(f"{original}/install/lib64", below) == f"{original}/runs/build-1/lib64"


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


def test_a_geometry_is_copied_with_its_submodules_but_no_output_in_it(tmp_path: Path) -> None:
    root = k4geo(tmp_path / "k4geo")
    inside = write(root / "shared" / "fields" / "map.xml", "")
    subprocess.run(["git", "init", "-q", str(inside.parent)], check=True)
    write(root / "runs" / "scan" / "study.json", '{\n  "schema": "k4opt.study/1"\n}\n')
    write(root / "runs" / ".k4opt" / "snapshots" / "workspace-0" / "a.xml", "")
    held = _builds.checkout(str(root), [])
    assert "shared/fields/map.xml" in held
    assert not [name for name in held if name.startswith("runs/")]


def test_a_geometry_that_leads_elsewhere_or_holds_nothing_stays(tmp_path: Path) -> None:
    root = k4geo(tmp_path / "k4geo")
    assert _builds.checkout(str(root), [])
    write(tmp_path / "mine.xml", "")
    (root / "mine.xml").symlink_to(tmp_path / "mine.xml")
    with pytest.raises(_builds.StaysError, match=r"mine\.xml links to"):
        _builds.checkout(str(root), [])
    (tmp_path / "empty").mkdir()
    with pytest.raises(_builds.StaysError, match="no file"):
        _builds.checkout(str(tmp_path / "empty"), [])


def test_an_installation_in_a_geometry_is_left_out_however_it_is_written(tmp_path: Path) -> None:
    root = k4geo(tmp_path / "k4geo")
    write(root / "install" / "a.xml", "")
    (tmp_path / "link").symlink_to(root)
    for given, without in ((tmp_path / "link", root), (root, tmp_path / "link")):
        held = _builds.checkout(str(given), [str(without / "install")])
        assert "FCCee/CLD_v07/CLD.xml" in held and "install/a.xml" not in held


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


def test_a_cldconfig_that_stays_has_to_be_seen_by_the_batch_machines(tmp_path: Path) -> None:
    shell, root = Shell(tmp_path), tmp_path / "CLDConfig"
    write(root / "share" / "Pandora.py", "")
    shell.variables = {"CLDCONFIG": "./CLDConfig"}  # relative to where k4opt is started
    shell.freeze(root)
    assert list(shell.originals.values()) == [str(root)]
    write(tmp_path / "mine.py", "")
    (root / "share" / "mine.py").symlink_to(tmp_path / "mine.py")
    assert f"CLDCONFIG needs {root}, which is not copied" in shell.refused(root)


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
    said = revision.checkout_of(root, files)
    assert said is not None
    copy = tmp_path / "copies" / _snapshot.make("build", files, tmp_path / "copies").name
    monkeypatch.setattr(revision, "_ORIGINALS", {})
    monkeypatch.setattr(revision, "_COPIES", {})
    revision.copied({copy: said}, {str(copy): str(root)})
    shutil.rmtree(root)
    source = GeometrySource("FCCee/CLD_v07/CLD.xml", copy)
    sent = pickle.dumps(source)  # to a worker or a job, which knows nothing of the copies
    revision.copied({})
    recorded = pickle.loads(sent).git_info()
    assert recorded is not None and recorded.dirty and recorded.commit == said.git.commit


def test_a_geometry_named_by_its_place_in_ones_own_k4geo_is_read_from_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "k4geo"  # no checkout: only $K4GEO says what its root is
    named = write(root / "FCCee" / "CLD.xml", "<lccdd/>")
    write(root / "FCCee" / "new.xml", "<lccdd/>")
    copy = tmp_path / "copies" / "build-0"
    write(copy / "FCCee" / "CLD.xml", "<lccdd/>")
    monkeypatch.setattr(revision, "_ORIGINALS", {})
    monkeypatch.setattr(revision, "_COPIES", {})
    monkeypatch.setenv("K4GEO", str(root))
    assert GeometrySource(named).root == root
    monkeypatch.setenv("K4GEO", str(copy))
    revision.copied({}, {str(copy): str(root)})
    source = GeometrySource(named)
    assert (source.root, source.compact) == (copy, "FCCee/CLD.xml")
    # what the copy lacks is read where it is
    assert GeometrySource(root / "FCCee" / "new.xml").root == root / "FCCee"


def test_a_build_of_which_a_file_cannot_be_read_stays(tmp_path: Path) -> None:
    prefix = compiled(tmp_path / "pkg", "one")
    shell = Shell(tmp_path / "shell")
    set_up(shell, prefix)
    (prefix / "share" / "table").chmod(0)
    if os.access(prefix / "share" / "table", os.R_OK):
        pytest.skip("root reads everything")
    with pytest.raises(_builds.StaysError, match="share/table cannot be read"):
        _builds.installation(str(prefix), tmp_path)
    shell.freeze()
    assert str(prefix) in shell.kept


def test_a_geometry_of_a_workspace_without_git_has_no_commit_of_where_its_copy_lies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = k4geo(tmp_path / "analysis") / "FCCee"  # the output of the study: in a checkout
    monkeypatch.setattr(workspace, "_COPIES", {})
    assert GeometrySource("CLD_v07/CLD.xml", copy).git_info() is not None
    workspace.copied(copy, tmp_path / "mine")
    sent = pickle.dumps(GeometrySource("CLD_v07/CLD.xml", copy))
    monkeypatch.setattr(workspace, "_COPIES", {})
    assert pickle.loads(sent).git_info() is None
