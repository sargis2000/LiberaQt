"""A test as somebody with a type checker writes it. Nothing runs it: mypy reads it, in CI as well.

The package says that it is typed (``py.typed``), so editors and type checkers believe what it
declares. ``expect()`` was declared to give one of three classes, so ``expect(win).to_have_title()``
was marked as a mistake: not all three have that. No test that runs can notice such a thing, because
the code works.
"""

from __future__ import annotations

from typing import assert_type

from liberaqt import Application, LiberaQt, Locator, Window, expect
from liberaqt.expect import LocatorAssertions, MenuAssertions, WindowAssertions


def a_test_with_types(liberaqt: LiberaQt, app: Application, win: Window) -> None:
    """What a name gives is what its type says, as far as the next name after a dot needs it."""
    field = win.locator("QLineEdit#name")
    table = win.locator("QTableView")
    paste = win.menu("Edit > Paste")
    assert_type(field, Locator)
    assert_type(table.row(has_text="INV-1042").cell("Total"), Locator)
    assert_type(app.wait_for_window(title="Settings"), Window)
    assert_type(liberaqt.launch("myapp", ["--lang", "en"]), Application)

    assert_type(expect(field), LocatorAssertions)
    assert_type(expect(win), WindowAssertions)
    assert_type(expect(win).not_, WindowAssertions)
    assert_type(expect(paste), MenuAssertions)

    field.fill("bob")
    field.click(button="left", modifiers=["Ctrl"], position=(3, 4), timeout=2)
    expect(field, timeout=5).to_have_text("bob")
    expect(field).not_.to_be_enabled()
    expect(win).to_have_title("Settings", timeout=10)
    expect(win).not_.to_be_active()
    expect(paste).to_be_enabled()
    with app.expect_opened() as opened:
        win.menu("Help > Manual").trigger()
    if opened.value.url is not None:
        assert opened.value.url.fetch().ok
