"""The shape of the public API: what may be given by position, and what has to be named.

A release is a promise about each signature. ``button.click("left", ["Ctrl"], None, 2)`` tells a
reader nothing, and it would keep every later version from adding an option anywhere but at the end.
So an option is given by its name, and only what the call is about may stand without one.
"""

import inspect
import re
from pathlib import Path

import pytest

import liberaqt
from liberaqt import desktop, expect
from liberaqt.keyboard import Keyboard
from liberaqt.locator import Locator
from liberaqt.mouse import Mouse
from liberaqt.nlview import NlviewCanvas
from liberaqt.window import MenuAction, Window

CLASSES = [liberaqt.LiberaQt, liberaqt.Application, Window, Locator, MenuAction, Mouse, Keyboard,
           desktop.UrlCapture, desktop.OpenedUrl, desktop.Page, desktop.ExpectOpened, NlviewCanvas,
           liberaqt.expect.__globals__["LocatorAssertions"],
           liberaqt.expect.__globals__["WindowAssertions"],
           liberaqt.expect.__globals__["MenuAssertions"]]

#: What a call is about. It may be left out in some calls, and still needs no name.
ABOUT = {
    "args", "button", "checked", "column", "endpoint", "has_text", "kind", "path", "pattern", "row",
    "selector", "text", "title",
}


def _calls():
    """Every public callable: its name, and its parameters without ``self``."""
    for cls in CLASSES:
        for name, member in vars(cls).items():
            function = getattr(member, "__func__", member)
            if not name.startswith("_") and inspect.isfunction(function):
                yield f"{cls.__name__}.{name}", function
    yield "LiberaQt", liberaqt.LiberaQt.__init__
    for function in (liberaqt.liberaqt, expect, liberaqt.fetch):
        yield function.__name__, function


@pytest.mark.parametrize("function", [pytest.param(function, id=name)
                                      for name, function in _calls()])
def test_an_option_is_given_by_its_name(function):
    by_position = [name for name, parameter in inspect.signature(function).parameters.items()
                   if parameter.default is not parameter.empty
                   and parameter.kind is parameter.POSITIONAL_OR_KEYWORD]
    assert [name for name in by_position if name not in ABOUT] == []
    assert len(by_position) <= 2, f"{by_position} by position: which is which?"


@pytest.mark.parametrize("function", [
    pytest.param(function, id=name) for name, function in _calls()
    if name != "LiberaQt.set_default_timeout"
    and "timeout" in inspect.signature(function).parameters])
def test_a_timeout_is_always_an_option_and_in_seconds(function):
    parameter = inspect.signature(function).parameters["timeout"]
    assert parameter.kind is parameter.KEYWORD_ONLY
    assert parameter.default is None or isinstance(parameter.default, float), (
        "seconds, or None for the session's")


def test_a_docstring_names_things_in_plain_code():
    """The API page and ``help()`` both show a role of Sphinx's as it stands, colons and all."""
    sources = sorted(Path(liberaqt.__file__).parent.glob("*.py"))
    assert sources
    found = [f"{path.name}: {role}" for path in sources
             for role in re.findall(r":[a-z]+:`[^`]*`", path.read_text("utf-8"))]
    assert found == []
