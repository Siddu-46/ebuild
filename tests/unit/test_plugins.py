# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Plugin discovery and hook dispatch: one bad plugin must not stop the rest."""

import pytest

from ebuild import plugins
from ebuild.plugins.base import BuildContext, BuildResult, PluginBase


class Good(PluginBase):
    name = "good"

    def __init__(self):
        self.seen = []

    def on_pre_build(self, context):
        self.seen.append(("pre", context.target))

    def on_post_build(self, context, result):
        self.seen.append(("post", result.success))

    def on_package_resolve(self, package_name, version):
        self.seen.append(("resolve", package_name, version))

    def on_hardware_analyze(self, profile):
        self.seen.append(("hw", profile))

    def register_commands(self, cli):
        self.seen.append(("cli", cli))


class Bad(PluginBase):
    name = "bad"

    def _boom(self, *_args):
        raise RuntimeError("boom")

    on_pre_build = on_post_build = on_package_resolve = _boom
    on_hardware_analyze = register_commands = _boom


class EntryPoint:
    def __init__(self, name, target):
        self.name, self._target = name, target

    def load(self):
        if isinstance(self._target, Exception):
            raise self._target
        return self._target


@pytest.fixture
def discover(monkeypatch):
    monkeypatch.setattr(plugins, "_loaded_plugins", [])

    def _discover(*targets):
        eps = [EntryPoint(f"ep{i}", t) for i, t in enumerate(targets)]
        monkeypatch.setattr(plugins.importlib.metadata, "entry_points",
                            lambda: {"ebuild.plugins": eps})
        return plugins.discover_plugins()
    return _discover


def test_unusable_entry_points_are_skipped(discover):
    found = discover(ImportError("gone"), dict, "not a class", Good)
    assert [p.name for p in found] == ["good"]
    assert plugins.get_plugins() == found


def test_discovery_result_is_cached(discover):
    first = discover(Good)
    assert discover(Good, Bad) is first


def test_hooks_reach_later_plugins_after_one_fails(discover):
    good = discover(Bad, Good)[1]
    ctx = BuildContext(target="t")
    plugins.notify_pre_build(ctx)
    plugins.notify_post_build(ctx, BuildResult(success=True))
    plugins.notify_package_resolve("zlib", "1")
    plugins.notify_hardware_analyze("hw")
    plugins.register_plugin_commands("cli")
    assert good.seen == [("pre", "t"), ("post", True), ("resolve", "zlib", "1"),
                         ("hw", "hw"), ("cli", "cli")]
