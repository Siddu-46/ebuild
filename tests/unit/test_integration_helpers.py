# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Helpers behind ``ebuild integration``, ``ebuild qemu`` and ``ebuild models``."""

import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from ebuild.cli import integration
from ebuild.cli.commands import cli
from ebuild.cli.logger import Logger


@pytest.fixture
def cmake_ok(monkeypatch):
    """cmake that 'builds' one archive named after its build directory."""
    def run(cmd, **_kwargs):
        if cmd[1] == "--build":
            out = Path(cmd[2])
            out.mkdir(parents=True, exist_ok=True)
            (out / "libx.a").write_bytes(b"!<arch>\n")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(integration.subprocess, "run", run)


@pytest.mark.parametrize("name,dirname,subdir", [
    ("eboot", "eboot", None),
    ("eboot", "eBoot", None),       # the casing _find_repos accepts
    ("eos", "my-eos-fork", None),   # `ebuild repos link eos ...`
    ("eipc", "eIPC", "sdk/c"),
])
def test_libraries_are_collected_from_where_they_were_built(
        tmp_path, cmake_ok, name, dirname, subdir):
    repo = tmp_path / dirname
    src = repo / subdir if subdir else repo
    src.mkdir(parents=True)
    (src / "CMakeLists.txt").write_text("")
    build = tmp_path / "out"
    assert integration._cmake_build(repo, build, "", Logger(), subdir=subdir)
    libs = integration._collect_libraries(build, {name: repo})
    assert [lib.name for lib in libs] == ["libx.a"]


def test_cmake_build_reports_failures(tmp_path, monkeypatch):
    assert not integration._cmake_build(tmp_path, tmp_path, "", Logger())
    (tmp_path / "CMakeLists.txt").write_text("")
    monkeypatch.setattr(
        integration.subprocess, "run",
        lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, b"", b"\xff bad"))
    assert not integration._cmake_build(tmp_path, tmp_path, "-DA=1", Logger())


def test_qemu_timeout_keeps_the_boot_log(monkeypatch):
    """A guest that boots and never powers off is the usual timeout, and the
    log is the only evidence of how far it got. Uses a real child process:
    TimeoutExpired carries bytes on POSIX even when text=True."""
    script = "import time; print('EoS booted successfully', flush=True); time.sleep(60)"
    monkeypatch.setitem(integration.QEMU_ARCHS, "fake", {
        "bin": sys.executable, "args": ["-c", script], "console": "ttyS0"})
    lines = integration._boot_qemu("fake", Path("k"), Path("i"), 5, Logger())
    assert "EoS booted successfully" in lines


def test_qemu_missing_binary_and_unknown_arch(monkeypatch):
    monkeypatch.setitem(integration.QEMU_ARCHS, "fake", {
        "bin": "no-such-qemu-binary", "args": [], "console": "ttyS0"})
    for arch in ("fake", "unknown"):
        assert integration._boot_qemu(arch, Path("k"), Path("i"), 1, Logger()) == []


@pytest.mark.parametrize("output,code", [
    (["EoS booted successfully", "TEST_PASSED=true"], 0),
    (["EoS booted successfully"], 1),
    (["EoS booted successfully", "TEST_PASSED=true", "Kernel panic - x"], 1),
    ([], 1),
])
def test_qemu_verdict(tmp_path, monkeypatch, output, code):
    (tmp_path / "initramfs.cpio.gz").write_bytes(b"")
    kernel = tmp_path / "vmlinuz"
    kernel.write_bytes(b"")
    monkeypatch.setattr(integration, "_boot_qemu", lambda *a: output)
    result = CliRunner().invoke(cli, [
        "qemu", "--skip-build", "--build-dir", str(tmp_path), "--kernel", str(kernel)])
    assert result.exit_code == code, result.output


def test_models_best_fit_respects_the_tier_filter():
    result = CliRunner().invoke(cli, ["models", "--tier", "micro", "--ram", "8000"])
    assert result.exit_code == 0
    assert "tinyllama-1.1b-q2k (" in result.output
    assert "llama-3.2-8b-q4" not in result.output


def test_models_best_fit_without_a_tier():
    result = CliRunner().invoke(cli, ["models", "--ram", "8000"])
    assert "Best fit for 8000MB RAM: llama-3.2-8b-q4" in result.output
