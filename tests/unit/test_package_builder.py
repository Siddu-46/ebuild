# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""PackageBuilder: strategy commands, dependency environment and caching."""

import os
import shutil
import subprocess

import pytest

from ebuild.packages import builder as builder_mod
from ebuild.packages.builder import BuildError, PackageBuilder
from ebuild.packages.cache import PackageCache
from ebuild.packages.recipe import PackageRecipe


def recipe(build_system="make", **kw):
    return PackageRecipe(name="demo", version="1.0", url="https://example.com/d.tar.gz",
                         build_system=build_system, **kw)


@pytest.fixture
def cache(tmp_path):
    return PackageCache(tmp_path / "cache")


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def run(cmd, **kwargs):
        seen.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(builder_mod.subprocess, "run", run)
    return seen


@pytest.mark.parametrize("system,expected", [
    ("cmake", [["cmake", "-S"], ["cmake", "--build"], ["cmake", "--install"]]),
    ("meson", [["meson", "setup"], ["meson", "compile"], ["meson", "install"]]),
    ("make", [["make", "-j2"], ["make", "install"]]),
])
def test_strategy_runs_every_step_then_marks_built(cache, calls, system, expected):
    r = recipe(system)
    install = PackageBuilder(cache, jobs=2).build(r)
    assert [c[0][:2] for c in calls] == expected
    assert any(str(install) in arg for arg in calls[0][0])
    assert cache.is_built(r)


def test_autoconf_runs_autogen_when_configure_is_missing(cache, calls):
    r = recipe("autoconf", configure_args=["--static"])
    top = cache.src_dir(r) / "demo-1.0"
    top.mkdir(parents=True)
    (top / "autogen.sh").write_text("")
    PackageBuilder(cache, jobs=2).build(r)
    cmds = [c[0] for c in calls]
    assert cmds[0] == ["sh", "autogen.sh"]
    assert cmds[1][0] == str(top / "configure") and cmds[1][-1] == "--static"
    assert cmds[2:] == [["make", "-j2"], ["make", "install"]]


def test_cached_package_is_not_rebuilt(cache, calls):
    b = PackageBuilder(cache)
    b.build(recipe())
    count = len(calls)
    b.build(recipe())
    assert len(calls) == count


def test_dependency_prefixes_reach_the_environment(cache, calls, tmp_path, monkeypatch):
    monkeypatch.setenv("CFLAGS", "-O1")
    monkeypatch.delenv("CMAKE_PREFIX_PATH", raising=False)
    dep = tmp_path / "dep"
    PackageBuilder(cache, toolchain_env={"CC": "arm-gcc"}).build(recipe(), [dep])
    env = calls[0][1]["env"]
    assert env["CC"] == "arm-gcc"
    assert env["CMAKE_PREFIX_PATH"] == str(dep)
    assert env["CFLAGS"] == f"-O1 -I{dep / 'include'}"
    assert env["LDFLAGS"].endswith(f"-L{dep / 'lib'}")


@pytest.mark.skipif(os.name == "nt" or not shutil.which("make"), reason="needs POSIX make")
def test_real_make_build_and_failure(cache):
    ok = recipe()
    src = cache.src_dir(ok)
    src.mkdir(parents=True)
    makefile = src / "Makefile"
    makefile.write_text("all:\n\t@echo nope; exit 3\ninstall:\n"
                        "\tmkdir -p $(PREFIX)/lib && echo x > $(PREFIX)/lib/libdemo.a\n")
    with pytest.raises(BuildError, match="step 'make'"):
        PackageBuilder(cache).build(ok)
    assert not cache.is_built(ok)
    assert "nope" in cache.log_file(ok).read_text()

    makefile.write_text(makefile.read_text().replace("exit 3", "true"))
    install = PackageBuilder(cache).build(ok)
    assert (install / "lib" / "libdemo.a").exists()
