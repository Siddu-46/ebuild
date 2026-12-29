# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""``ebuild package-deliverable``: contents of the released ZIP."""

import json
import zipfile

from click.testing import CliRunner

from ebuild.cli.commands import cli


def put(path, data="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)


def test_deliverable_zip_contents(tmp_path):
    ws, build, dist = tmp_path / "ws", tmp_path / "build", tmp_path / "dist"
    put(ws / "eos" / "core" / "main.c")
    put(ws / "eos" / "core" / "main.o")          # build product: excluded
    put(ws / "eos" / "LICENSE")
    put(ws / "eos" / "secret.txt")               # not on the list: excluded
    put(build / "eos-sdk-raspi4" / "toolchain.cmake")
    put(build / "eos" / "build" / "sub" / "libeos.a")
    put(build / "eipc" / "sdk" / "c" / "build" / "libeipc.a")
    put(build / "eosuite" / "ebot")
    put(build / "eosuite" / "api.h")
    put(build / "eos-image-raspi4.cpio.gz")
    put(build / "_generated" / "board.h")

    result = CliRunner().invoke(cli, [
        "package-deliverable", "--target", "raspi4", "--version", "9.9",
        "--build-dir", str(build), "--output", str(dist), "--workspace", str(ws)])
    assert result.exit_code == 0, result.output

    root = "eos-raspi4-v9.9/"
    with zipfile.ZipFile(dist / "eos-raspi4-v9.9-deliverable.zip") as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read(root + "manifest.json"))
        config = zf.read(root + "source/eos_product_config.h").decode()
    for name in ("source/eos/core/main.c", "source/eos/LICENSE", "source/board.h",
                 "sdk/toolchain.cmake", "libs/eos/libeos.a", "libs/eipc/libeipc.a",
                 "eosuite/bin/ebot", "eosuite/include/api.h",
                 "image/eos-image-raspi4.cpio.gz", "docs/README.md"):
        assert root + name in names, name
    assert root + "source/eos/core/main.o" not in names
    assert root + "source/eos/secret.txt" not in names
    assert manifest["version"] == "9.9"
    assert manifest["target"]["name"] == "raspi4"
    assert manifest["image"] == "image/eos-image-raspi4.cpio.gz"
    assert '#define EOS_TARGET_NAME     "raspi4"' in config
