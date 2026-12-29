# SPDX-License-Identifier: MIT
# Copyright (c) 2026 EoS Project

"""Build profiles: loading, lookup and inheritance."""

import pytest

from ebuild.packages.profiles import (
    BUILTIN_PROFILES, BuildProfile, ProfileError, get_profile, load_profile,
    resolve_profile,
)


@pytest.fixture
def write(tmp_path):
    def _write(name, text, ext=".yaml"):
        path = tmp_path / (name + ext)
        path.write_text(text, encoding="utf-8")
        return path
    return _write


def test_builtin_profiles_are_valid():
    for profile in BUILTIN_PROFILES.values():
        profile.validate()


def test_child_extends_builtin_parent(tmp_path, write):
    write("mine", "name: mine\nextends: safety\npackages: [ai]\nexclude: [ota]\n"
                  "variables: {EOS_STACK_CANARY: 'OFF'}\n", ext=".yml")
    resolved = resolve_profile("mine", [tmp_path])
    assert "ai" in resolved.packages and "watchdog" in resolved.packages
    assert "ota" not in resolved.packages
    assert resolved.variables["EOS_STACK_CANARY"] == "OFF"
    assert resolved.variables["EOS_MPU_ENABLED"] == "ON"


def test_inheritance_is_transitive(tmp_path, write):
    write("a", "name: a\nextends: b\npackages: [pa]\n")
    write("b", "name: b\nextends: c\npackages: [pb]\n")
    write("c", "name: c\npackages: [pc]\n")
    assert resolve_profile("a", [tmp_path]).packages == ["pa", "pb", "pc"]


@pytest.mark.parametrize("parent_of_b", ["a", "b"])
def test_circular_extends_is_a_profile_error(tmp_path, write, parent_of_b):
    write("a", "name: a\nextends: b\n")
    write("b", f"name: b\nextends: {parent_of_b}\n")
    with pytest.raises(ProfileError, match="[Cc]ircular"):
        resolve_profile("a", [tmp_path])


def test_keys_left_empty_mean_empty(write):
    profile = load_profile(write("n", "name: n\npackages:\nexclude:\nvariables:\nextends:\n"))
    assert profile.effective_packages() == set()
    assert profile.variables == {} and profile.extends == ""


@pytest.mark.parametrize("body", [
    "name: s\npackages: core\n",          # would become {'c','o','r','e'}
    "name: s\nexclude: core\n",
    "name: s\nvariables: [a]\n",
    "- just\n- a list\n",
    "description: no name\n",
    "name: s\npackages: [x]\nexclude: [x]\n",
])
def test_malformed_profile_is_a_profile_error(write, body):
    with pytest.raises(ProfileError):
        load_profile(write("s", body))


def test_missing_profiles(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_profile(tmp_path / "none.yaml")
    with pytest.raises(ProfileError, match="not found"):
        get_profile("none", [tmp_path])


def test_exclude_wins_over_parent():
    parent = BuildProfile(name="p", packages=["x", "y"])
    child = BuildProfile(name="c", exclude=["x"])
    assert child.effective_packages(parent) == {"y"}
