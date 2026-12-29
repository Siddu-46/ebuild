# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Disk image creation: success is only reported for an image that was made."""

import subprocess
import tarfile

import pytest
from click.testing import CliRunner

from ebuild.cli.commands import cli
from ebuild.system import image
from ebuild.system.image import ImageBuilder, ImageError


class RecordingLog:
    def __init__(self):
        self.warnings = []

    def step(self, _msg):
        pass

    def warning(self, msg):
        self.warnings.append(msg)


@pytest.fixture
def rootfs(tmp_path):
    d = tmp_path / "rootfs"
    (d / "etc").mkdir(parents=True)
    (d / "etc" / "hostname").write_text("eos\n")
    return d


@pytest.fixture
def posix_host(monkeypatch):
    """Run the ext4/squashfs branches on every OS; the tools are faked."""
    monkeypatch.setattr(image, "IS_WINDOWS", False)
    monkeypatch.setattr(image, "_has_command", lambda name: True)


def fake_run(monkeypatch, failing=None):
    """Replace subprocess.run; the tool named *failing* exits 1."""
    calls = []

    def run(cmd, **_kwargs):
        calls.append(cmd)
        if cmd[0] == "dd":
            raise FileNotFoundError("dd")
        rc = 1 if cmd[0] == failing else 0
        return subprocess.CompletedProcess(cmd, rc, b"", b"no space left")

    monkeypatch.setattr(image.subprocess, "run", run)
    return calls


def test_unknown_format_is_rejected_before_anything_is_written(tmp_path, rootfs):
    with pytest.raises(ImageError, match="Unsupported format 'iso'"):
        ImageBuilder(tmp_path / "b").create(rootfs, image_format="iso")
    assert not (tmp_path / "b").exists()


def test_tar_image_contains_the_rootfs(tmp_path, rootfs):
    out = ImageBuilder(tmp_path).create(rootfs, image_format="tar", label="x")
    assert out == tmp_path / "images" / "x.tar.gz"
    with tarfile.open(out) as tar:
        assert tar.extractfile("./etc/hostname").read() == b"eos\n"


def test_raw_image_has_the_requested_size(tmp_path, rootfs):
    out = ImageBuilder(tmp_path).create(rootfs, image_format="raw", image_size_mb=2)
    assert out.stat().st_size == 2 * 1024 * 1024


@pytest.mark.parametrize("fmt", ["raw", "qcow2"])
def test_blank_image_formats_say_the_rootfs_is_not_in_them(
        tmp_path, rootfs, posix_host, monkeypatch, fmt):
    fake_run(monkeypatch)
    log = RecordingLog()
    ImageBuilder(tmp_path, log=log).create(rootfs, image_format=fmt, image_size_mb=1)
    assert any("blank" in w for w in log.warnings)


@pytest.mark.parametrize("size", [0, -5])
@pytest.mark.parametrize("fmt", ["raw", "qcow2", "ext4"])
def test_non_positive_size_is_rejected(tmp_path, rootfs, posix_host, fmt, size):
    with pytest.raises(ImageError, match="size"):
        ImageBuilder(tmp_path).create(rootfs, image_format=fmt, image_size_mb=size)


def test_ext4_passes_rootfs_and_label_to_mkfs(tmp_path, rootfs, posix_host, monkeypatch):
    calls = fake_run(monkeypatch)
    out = ImageBuilder(tmp_path).create(
        rootfs, image_format="ext4", image_size_mb=1, label="lbl")
    assert calls[-1] == ["mkfs.ext4", "-L", "lbl", "-d", str(rootfs), str(out)]


@pytest.mark.parametrize("fmt,tool", [
    ("ext4", "mkfs.ext4"), ("squashfs", "mksquashfs"), ("qcow2", "qemu-img"),
])
def test_failing_tool_is_an_error(tmp_path, rootfs, posix_host, monkeypatch, fmt, tool):
    fake_run(monkeypatch, failing=tool)
    with pytest.raises(ImageError, match="no space left"):
        ImageBuilder(tmp_path).create(rootfs, image_format=fmt, image_size_mb=1)
    # A half-made image must not be left looking like a finished one.
    assert list((tmp_path / "images").iterdir()) == []


@pytest.mark.parametrize("fmt", ["ext4", "squashfs", "qcow2"])
def test_missing_tool_is_an_error_and_leaves_no_file(tmp_path, rootfs, monkeypatch, fmt):
    monkeypatch.setattr(image, "IS_WINDOWS", False)
    monkeypatch.setattr(image, "_has_command", lambda name: False)
    with pytest.raises(ImageError, match="not found"):
        ImageBuilder(tmp_path).create(rootfs, image_format=fmt, image_size_mb=1)
    assert list((tmp_path / "images").iterdir()) == []


@pytest.mark.parametrize("fmt", ["ext4", "squashfs"])
def test_linux_only_formats_are_refused_on_windows(tmp_path, rootfs, monkeypatch, fmt):
    monkeypatch.setattr(image, "IS_WINDOWS", True)
    with pytest.raises(ImageError, match="not supported on Windows"):
        ImageBuilder(tmp_path).create(rootfs, image_format=fmt)


def test_system_command_builds_a_tar_image(tmp_path):
    result = CliRunner().invoke(cli, ["system", "--build-dir", str(tmp_path / "b")])
    assert result.exit_code == 0, result.output
    with tarfile.open(tmp_path / "b" / "images" / "eos-rootfs.tar.gz") as tar:
        assert "./etc/init.d/rcS" in tar.getnames()


def test_system_command_exits_nonzero_when_the_image_fails(tmp_path):
    result = CliRunner().invoke(cli, [
        "system", "--build-dir", str(tmp_path / "b"), "--format", "raw", "--size", "0"])
    assert result.exit_code == 1
