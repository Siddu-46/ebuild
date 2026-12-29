# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Root filesystem assembly: what lands on disk is what a target would boot."""

import os
import stat
from pathlib import Path

import pytest

from ebuild.cli import integration
from ebuild.cli.logger import Logger
from ebuild.system.rootfs import FHS_DIRS, RootfsBuilder, RootfsError


@pytest.fixture
def builder(tmp_path):
    b = RootfsBuilder(tmp_path)
    b.create_skeleton()
    return b


def test_assemble_creates_skeleton_and_configuration(tmp_path):
    rootfs = RootfsBuilder(tmp_path).assemble(hostname="board-1")
    for d in FHS_DIRS:
        assert (rootfs / d).is_dir(), d
    etc = rootfs / "etc"
    assert (etc / "hostname").read_text() == "board-1\n"
    assert "127.0.1.1\tboard-1\n" in (etc / "hosts").read_text()
    assert "::sysinit:/etc/init.d/rcS" in (etc / "inittab").read_text()
    assert (etc / "init.d" / "rcS").read_text().startswith("#!/bin/sh\n")


def test_assemble_twice_is_idempotent(tmp_path):
    b = RootfsBuilder(tmp_path)
    b.assemble(hostname="one")
    rootfs = b.assemble(hostname="two")
    assert (rootfs / "etc" / "hostname").read_text() == "two\n"
    assert (rootfs / "etc" / "passwd").read_text().splitlines() == [
        "root:x:0:0:root:/root:/bin/sh"]


def test_systemd_does_not_write_a_busybox_inittab(builder):
    builder.install_init("systemd")
    assert (builder.rootfs_dir / "etc" / "systemd").is_dir()
    assert not (builder.rootfs_dir / "etc" / "inittab").exists()


def test_users_get_sequential_ids_and_home_directories(builder):
    builder.configure_users([{"name": "a"}, {"name": "b", "home": "/srv/b"}])
    etc = builder.rootfs_dir / "etc"
    assert (etc / "passwd").read_text().splitlines()[1:] == [
        "a:x:1000:1000:a:/home/a:/bin/sh",
        "b:x:1001:1001:b:/srv/b:/bin/sh",
    ]
    assert len((etc / "shadow").read_text().splitlines()) == 3
    assert (builder.rootfs_dir / "srv" / "b").is_dir()


def test_home_outside_the_rootfs_is_rejected(builder, tmp_path):
    with pytest.raises(RootfsError, match="Invalid home path"):
        builder.configure_users([{"name": "x", "home": "/../../escaped"}])
    assert not (tmp_path.parent / "escaped").exists()


@pytest.mark.parametrize("user", [
    {"name": "a\nevil:x:0:0::/:/bin/sh"},
    {"name": "a:b"},
    {"name": ""},
    {"name": "a", "shell": "/bin/sh\nevil:x:0:0::/:/bin/sh"},
    {"name": "a", "home": "/home/a:/bin/evil"},
])
def test_field_that_would_corrupt_passwd_is_rejected(builder, user):
    """ ':' separates fields and a newline starts a record, so either one in
    a value adds or rewrites accounts -- including a uid 0 one."""
    with pytest.raises(RootfsError):
        builder.configure_users([user])
    assert not (builder.rootfs_dir / "etc" / "passwd").exists()


def test_install_packages_copies_contents_and_skips_missing(builder, tmp_path):
    pkg = tmp_path / "pkg"
    (pkg / "usr" / "share" / "x").mkdir(parents=True)
    (pkg / "usr" / "share" / "x" / "data").write_bytes(b"\x00\xff")
    builder.install_packages([tmp_path / "missing", pkg])
    copied = builder.rootfs_dir / "usr" / "share" / "x" / "data"
    assert copied.read_bytes() == b"\x00\xff"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX exec bit")
def test_install_packages_keeps_programs_executable(builder, tmp_path):
    prog = tmp_path / "pkg" / "bin" / "busybox"
    prog.parent.mkdir(parents=True)
    prog.write_text("#!/bin/sh\n")
    prog.chmod(0o755)
    builder.install_packages([tmp_path / "pkg"])
    mode = (builder.rootfs_dir / "bin" / "busybox").stat().st_mode
    assert stat.S_IMODE(mode) == 0o755


def test_target_files_do_not_depend_on_the_host_text_mode(tmp_path, monkeypatch):
    """Path.write_text on a Windows host writes CRLF in the ANSI code page:
    '#!/bin/sh\\r' does not run on the target, and the box-drawing characters
    in the QEMU script cannot be encoded at all."""
    def windows_write_text(self, data, *_args, **_kwargs):
        return self.write_bytes(data.replace("\n", "\r\n").encode("cp1252"))

    monkeypatch.setattr(Path, "write_text", windows_write_text)
    rootfs = integration._build_rootfs(tmp_path, [], "t", Logger())
    files = [p for p in rootfs.rglob("*") if p.is_file()]
    assert rootfs / "etc" / "init.d" / "S99_qemu_test" in files
    assert [p.name for p in files if b"\r" in p.read_bytes()] == []
