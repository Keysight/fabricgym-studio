"""Core accepts what this plugin registers: nothing it declares is refused or dropped."""

from __future__ import annotations

from fabricgym import testing


def test_core_accepts_the_plugin() -> None:
    assert testing.plugin_problems("fabricgym-studio") == []
