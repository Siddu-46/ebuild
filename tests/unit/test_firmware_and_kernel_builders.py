# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Commands handed to west, cmake and make by the firmware/kernel builders.

``make -C <source>`` changes directory before it reads ``O=``, so a relative
output path names a directory inside the source tree while the builder goes on
to report one under the cwd. Both builders must hand make an absolute path.
"""

import subprocess
from pathlib import Path

import pytest

from ebuild.firmware import firmware
from ebuild.firmware.firmware import FirmwareBuilder, FirmwareError
from ebuild.system import kernel
from ebuild.system.kernel import KernelBuilder, KernelError


@pytest.fixture
def run(monkeypatch):
    class Recorder:
        def __init__(self):
            self.calls = []
            self.fail_on = None  # index of the call that exits 1

        def __call__(self, cmd, **kwargs):
            rc = 1 if self.fail_on == len(self.calls) else 0
            self.calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, rc, b"", b"boom")

    recorder = Recorder()
    monkeypatch.setattr(firmware.subprocess, "run", recorder)
    monkeypatch.setattr(kernel.subprocess, "run", recorder)
    return recorder


def make_var(cmd, name):
    return next(a.split("=", 1)[1] for a in cmd if a.startswith(name + "="))


def test_unsupported_rtos_is_rejected(tmp_path, run):
    with pytest.raises(FirmwareError, match="Unsupported RTOS 'vxworks'"):
        FirmwareBuilder(tmp_path).build(tmp_path, rtos="vxworks")
    assert run.calls == []


def test_zephyr_forwards_board_and_extra_args(tmp_path, run):
    out = FirmwareBuilder(tmp_path).build(
        tmp_path / "src", rtos="zephyr", board="nrf52", extra_args={"CONF": "a"})
    cmd = run.calls[0][0]
    assert cmd[:4] == ["west", "build", "-b", "nrf52"]
    assert "-DCONF=a" in cmd
    assert out.parts[-3:] == ("zephyr", "zephyr", "zephyr.bin")


@pytest.mark.parametrize("rtos", ["freertos", "generic"])
def test_cmake_rtos_configures_then_builds(tmp_path, run, rtos):
    out = FirmwareBuilder(tmp_path).build(
        tmp_path / "src", rtos=rtos, toolchain="riscv-")
    configure, build = (c[0] for c in run.calls)
    assert "-DCMAKE_C_COMPILER=riscv-gcc" in configure
    assert build == ["cmake", "--build", str(out)]


@pytest.mark.parametrize("rtos,step", [
    ("zephyr", 0), ("freertos", 0), ("freertos", 1),
    ("nuttx", 0), ("generic", 0), ("generic", 1),
])
def test_failed_firmware_step_raises_with_stderr(tmp_path, run, rtos, step):
    run.fail_on = step
    with pytest.raises(FirmwareError, match="boom"):
        FirmwareBuilder(tmp_path).build(tmp_path, rtos=rtos)


def test_nuttx_relative_build_dir_reaches_make_absolute(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    out = FirmwareBuilder(Path("_build")).build(Path("proj"), rtos="nuttx")
    output_dir = Path(make_var(run.calls[0][0], "O"))
    assert output_dir.is_absolute()
    assert out == output_dir / "nuttx.bin"


def test_kernel_relative_paths_reach_make_absolute(tmp_path, monkeypatch, run):
    monkeypatch.chdir(tmp_path)
    kb = KernelBuilder(Path("_build"))
    kb.configure(Path("linux"))
    kb.build(Path("linux"))
    kb.build_modules(Path("linux"), Path("rootfs"))
    for cmd, _ in run.calls:
        assert Path(make_var(cmd, "O")) == (tmp_path / "_build" / "kernel").resolve()
    modules_install = run.calls[-1][0]
    assert Path(make_var(modules_install, "INSTALL_MOD_PATH")) == (
        tmp_path / "rootfs").resolve()


def test_kernel_environment_and_arguments(tmp_path, run):
    kb = KernelBuilder(tmp_path)
    kb.build(tmp_path, arch="riscv", cross_compile="rv-", jobs=3, targets=["dtbs"])
    cmd, kwargs = run.calls[0]
    assert cmd[-2:] == ["-j3", "dtbs"]
    assert kwargs["env"]["ARCH"] == "riscv"
    assert kwargs["env"]["CROSS_COMPILE"] == "rv-"


@pytest.mark.parametrize("step,call", [
    (0, lambda kb, p: kb.configure(p)),
    (0, lambda kb, p: kb.build(p)),
    (0, lambda kb, p: kb.build_modules(p, p)),
    (1, lambda kb, p: kb.build_modules(p, p)),
])
def test_failed_kernel_step_raises_with_stderr(tmp_path, run, step, call):
    run.fail_on = step
    with pytest.raises(KernelError, match="boom"):
        call(KernelBuilder(tmp_path), tmp_path)


@pytest.mark.parametrize("arch,tail", [
    ("arm64", "arch/arm64/boot/Image"), ("arm", "arch/arm/boot/zImage"),
    ("x86_64", "arch/x86/boot/bzImage"), ("mips", "vmlinux"),
])
def test_kernel_image_path(tmp_path, arch, tail):
    assert KernelBuilder(tmp_path).get_image_path(arch).as_posix().endswith(tail)
