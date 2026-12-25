"""The live suites' warning about agents built from other ``agent/`` sources than the checkout.

``tests/e2e/conftest.py`` compares each installed agent's ``source_hash`` with the checkout's
before a live run, because a revision such as ``v0.1.0-dev.4-dirty`` cannot say what code a
build holds: this machine's agents said exactly that while carrying dev.5 code.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from liberaqt import agent_build, agent_registry

CONFTEST = Path(__file__).resolve().parents[1] / "e2e" / "conftest.py"


@pytest.fixture(scope="module")
def e2e():
    spec = importlib.util.spec_from_file_location("e2e_conftest_under_test", CONFTEST)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class FakeBuild:
    tag: str
    manifest: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return self.tag

    @property
    def revision(self) -> str:
        return self.manifest.get("revision", "unknown")


def test_only_builds_stamped_with_other_sources_are_named(e2e, monkeypatch):
    here = agent_build.source_hash(e2e.AGENT_SOURCES)
    monkeypatch.setattr(agent_registry, "effective", lambda: [
        FakeBuild("qt6.7-windows-x86_64-mingw", {"source_hash": here, "revision": "a"}),
        FakeBuild("qt5.15-windows-x86-msvc2019", {"source_hash": "0" * 16, "revision": "b"}),
        FakeBuild("qt6.5-windows-x86_64-mingw", {"revision": "old"}),        # predates the stamp
        FakeBuild("qt5.15-linux-x86_64-gcc", {"source_hash": ""}),
    ])
    assert e2e.stale_agents() == ["qt5.15-windows-x86-msvc2019 (b)"]


def test_a_checkout_without_agent_sources_names_nothing(e2e, monkeypatch, tmp_path):
    monkeypatch.setattr(agent_registry, "effective",
                        lambda: [FakeBuild("x", {"source_hash": "0" * 16})])
    assert e2e.stale_agents(tmp_path / "missing") == []
