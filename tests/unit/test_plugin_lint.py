"""The static checker the Claude plugin ships to users, ``review-tests/scripts/lint_liberaqt.py``.

Every rule is pinned both ways: the mistake it exists for is found, and the correct form next to
it is left alone. A checker that cries wolf is switched off, and one that misses is worse than
none, because a clean run reads as a reviewed suite.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "liberaqt"
SCRIPT = PLUGIN / "skills" / "review-tests" / "scripts" / "lint_liberaqt.py"

_spec = importlib.util.spec_from_file_location("lint_liberaqt", SCRIPT)
lint = importlib.util.module_from_spec(_spec)
sys.modules["lint_liberaqt"] = lint  # a dataclass looks its module up while it is defined
_spec.loader.exec_module(lint)


def codes(source: str, name: str = "test_example.py") -> list[str]:
    source = textwrap.dedent(source)
    return [f.code for f in lint.check_python(Path(name), source)]


HEADER = "from liberaqt import expect\n"


# ------------------------------------------------------------------ errors


def test_the_plugin_registered_twice_is_an_error():
    assert codes('pytest_plugins = ["liberaqt.pytest_plugin"]\n', "conftest.py") == ["LQ001"]
    assert codes('pytest_plugins = ["other.plugin"]  # liberaqt\n', "conftest.py") == []


@pytest.mark.parametrize("line", [
    "expect(win.locator('QLabel')).to_be_visible",
    "expect(win.locator('QLabel'))",
    "expect(win.locator('QLabel')).not_",
])
def test_an_assertion_that_never_runs_is_an_error(line):
    assert codes(HEADER + f"def test_x(win):\n    {line}\n") == ["LQ002"]


def test_a_called_assertion_is_fine():
    assert codes(HEADER + "def test_x(win):\n"
                 "    expect(win.locator('QLabel#a')).to_be_visible()\n"
                 "    expect(win.locator('QLabel#a')).not_.to_be_hidden()\n") == []


def test_a_menu_that_is_never_triggered_is_an_error():
    assert codes(HEADER + "def test_x(win):\n    win.menu('File > Quit')\n") == ["LQ003"]
    assert codes(HEADER + "def test_x(win):\n    win.menu('File > Quit').trigger()\n") == []


@pytest.mark.parametrize("line", [
    "win.locator('QPushButton#ok')",
    "win.obj('dialog.ok')",
    "win.locator('QPushButton#ok').first  # ordered",
    "win.locator('QPushButton').nth(1)  # second",
])
def test_a_locator_left_unused_is_an_error(line):
    assert "LQ004" in codes(HEADER + f"def test_x(win):\n    {line}\n")


@pytest.mark.parametrize("line", [
    "win.locator('QPushButton#ok').click()",
    "win.locator('QPushButton#ok').highlight()",
    "button = win.locator('QPushButton#ok')",
])
def test_a_locator_that_is_used_is_fine(line):
    assert "LQ004" not in codes(HEADER + f"def test_x(win):\n    {line}\n")


def test_calling_the_windows_property_is_an_error():
    assert codes(HEADER + "def test_x(app):\n    assert app.windows()\n") == ["LQ005"]
    assert codes(HEADER + "def test_x(app):\n    assert app.windows\n") == []


@pytest.mark.parametrize("line", [
    "assert win.locator('QLabel#error')",
    "assert not win.locator('QLabel#error')",
    "assert win.obj('error').first and app.pid",
    "if win.locator('QTreeView').item('Milk'): pass",
    "label = win.locator('QLabel#error')\n    while label: pass",
    "for dlg in app.windows:\n        if dlg: pass",
])
def test_a_locator_asked_for_yes_or_no_is_an_error(line):
    assert "LQ014" in codes(HEADER + f"def test_x(app, win):\n    {line}\n")


@pytest.mark.parametrize("line", [
    "if win.locator('QLabel#error').exists: pass",
    "if win.locator('QLabel').count > 1: pass",
    "if dlg is not None: dlg.close()",
    "row = table_data.row(0)\n    if row: pass",
    "names = [b.text for b in win.locator('QPushButton').all()]\n    if names: pass",
    "buttons = win.locator('QPushButton').all()\n    assert buttons",
    "for dlg in app.windows:\n        title = dlg.title\n        if title: pass",
    "found = win.locator('QLabel#error')\n    found = found.exists\n    if found: pass",
])
def test_a_question_about_the_object_is_fine(line):
    assert "LQ014" not in codes(HEADER + f"def test_x(app, win, dlg=None):\n    {line}\n")


@pytest.mark.parametrize("source", [
    'pytest_args = ["--liberaqt-exe", "C:/app.exe"]\n',
    'cmd = "pytest --liberaqt-exe C:/app.exe"\n',
    'cmd = f"pytest --liberaqt-exe {exe}"\n',
])
def test_a_separate_exe_value_in_python_is_an_error(source):
    assert codes("import liberaqt\n" + source, "run_ui.py") == ["LQ013"]


def test_a_joined_exe_value_is_fine():
    assert codes('import liberaqt\ncmd = f"pytest --liberaqt-exe={exe}"\n', "run_ui.py") == []


@pytest.mark.parametrize("text, expected", [
    ("addopts = --liberaqt-exe C:/app.exe\n", ["LQ013"]),
    ("addopts = --liberaqt-exe=C:/app.exe\n", []),
    ("  run: pytest -rs --liberaqt-exe \"$APP\"\n", ["LQ013"]),
    ("  run: pytest -rs --liberaqt-exe --liberaqt-headless\n", []),
    ("ok: \"QPushButton[role='button']\"\n", ["LQ012"]),
    ("ok: \"QPushButton[text='OK']\"\n", []),
])
def test_configuration_and_maps_are_checked_line_by_line(text, expected):
    assert [f.code for f in lint.check_text(Path("pytest.ini"), text)] == expected


# ------------------------------------------------------------------ warnings


def test_sleep_is_a_warning_however_it_is_imported():
    assert codes(HEADER + "import time\ndef test_x(win):\n    time.sleep(1)\n") == ["LQ006"]
    assert codes(HEADER + "from time import sleep\ndef test_x(win):\n    sleep(1)\n") == ["LQ006"]
    assert codes(HEADER + "import time as t\ndef test_x(win):\n    t.sleep(1)\n") == ["LQ006"]


def test_an_unrelated_sleep_method_is_not_flagged():
    assert codes(HEADER + "def test_x(win, worker):\n    worker.sleep(1)\n") == []


@pytest.mark.parametrize("line", [
    "assert win.locator('QLabel#status').text == 'Ready'",
    "assert win.locator('QPushButton#ok').is_enabled",
    "assert win.title == 'Main'",
    "assert win.locator('QListView').row(index=0).text == 'a'",
    "assert dlg not in app.windows",
])
def test_an_assert_on_one_read_is_a_warning(line):
    assert codes(HEADER + f"def test_x(win):\n    {line}\n") == ["LQ007"]


def test_a_read_through_a_name_bound_to_a_locator_is_a_warning():
    assert codes(HEADER + "def test_x(app):\n"
                 "    dlg = app.wait_for_window(title='Prefs')\n"
                 "    field = dlg.locator('QLineEdit#name')\n"
                 "    assert field.text == 'x'\n") == ["LQ007"]


def test_names_do_not_leak_between_functions():
    assert codes(HEADER + "def helper(win):\n    field = win.locator('QLineEdit')\n"
                 "    return field\n"
                 "def test_x(page):\n    field = page.fetch()\n    assert field.text\n") == []


def test_asserting_on_other_objects_is_fine():
    assert codes(HEADER + "def test_x(app):\n    page = app.logs\n    assert page.title\n"
                 "    assert len(app.windows) == 1\n") == []


@pytest.mark.parametrize("lines", [
    "win.locator('#go').click()\n    win.locator('#go').wait_for_signal('finished')",
    "go.click()\n    worker.wait_for_signal('clicked', timeout=5)",
    "with lq.timeout(3):\n        go.press('Return')\n        go.wait_for_signal('pressed')",
])
def test_a_wait_for_what_the_action_did_at_once_is_a_warning(lines):
    assert codes(HEADER + f"def test_x(win, go, worker, lq):\n    {lines}\n") == ["LQ015"]


def test_a_wait_for_a_job_that_the_action_began_is_fine():
    assert codes(HEADER + "def test_x(go, worker):\n"
                 "    go.click()\n"
                 "    worker.wait_for_signal('finished', timeout=60)\n") == []


def test_an_expected_failure_without_timeout_zero_is_a_warning():
    src = HEADER + ("import pytest\nfrom liberaqt import LiberaQtTimeoutError\n"
                    "def test_x(win):\n"
                    "    with pytest.raises(LiberaQtTimeoutError):\n"
                    "        win.locator('QPushButton#nope').click()\n")
    assert codes(src) == ["LQ011"]
    assert codes(src.replace("click()", "click(timeout=0)")) == []


def test_an_error_that_is_never_retried_needs_no_timeout():
    assert codes(HEADER + "import pytest\nfrom liberaqt import UnsupportedOperationError\n"
                 "def test_x(win):\n"
                 "    with pytest.raises(UnsupportedOperationError):\n"
                 "        win.locator('QQuickItem').click()\n") == []


def test_a_driver_built_in_a_test_module_is_a_warning():
    src = ("from liberaqt import LiberaQt\n"
           "def test_x():\n    with LiberaQt() as lq:\n        lq.launch('app')\n")
    assert codes(src) == ["LQ008"]
    assert codes("import liberaqt\ndef test_x():\n    liberaqt.liberaqt()\n") == ["LQ008"]
    # A script outside the suite may build its own.
    assert codes(src, "explore.py") == []


def test_a_selector_key_that_is_not_a_property_is_a_warning():
    assert codes(HEADER + "def test_x(win):\n"
                 "    win.locator(\"Button[qmlId='start']\").click()\n") == ["LQ012"]


# ------------------------------------------------------------------ notes


def test_synthetic_input_needs_a_comment():
    bare = HEADER + ("def test_x(win):\n"
                     "    win.locator('QTabBar').select_tab(index=3, mode='synthetic')\n")
    assert codes(bare) == ["LQ009"]
    commented = bare.replace("mode='synthetic')", "mode='synthetic')  # scrolled off the bar")
    assert codes(commented) == []
    assert codes(HEADER + "def test_x(app):\n    app.set_input_mode('synthetic')\n") == ["LQ009"]


@pytest.mark.parametrize("line", [
    "win.locator('QPushButton').nth(2).click()",
    "win.locator('QPushButton').first.click()",
    "win.locator('QPushButton:nth(2)').click()",
])
def test_a_positional_choice_needs_a_comment(line):
    assert codes(HEADER + f"def test_x(win):\n    {line}\n") == ["LQ010"]
    assert codes(HEADER + f"def test_x(win):\n    # the third button is Apply\n    {line}\n") == []


# ------------------------------------------------------------------ scope and the command line


def test_a_module_with_nothing_to_do_with_liberaqt_is_skipped():
    assert codes("import time\ndef test_x(tmp_path):\n    time.sleep(1)\n") == []


def test_a_file_that_does_not_parse_is_skipped():
    assert codes("import liberaqt\ndef broken(:\n") == []


def test_environments_are_not_walked(tmp_path):
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "test_inside.py").write_text(
        "from liberaqt import expect\nexpect(x)\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ui.py").write_text(
        "from liberaqt import expect\ndef test_x(win):\n    expect(win)\n", encoding="utf-8")
    found = lint.lint([tmp_path])
    assert [(f.path.name, f.code) for f in found] == [("test_ui.py", "LQ002")]


def test_the_exit_status_follows_the_worst_finding(tmp_path, capsys):
    target = tmp_path / "test_ui.py"
    target.write_text(HEADER + "import time\ndef test_x(win):\n    time.sleep(1)\n",
                      encoding="utf-8")
    assert lint.main([str(tmp_path)]) == 0
    assert lint.main([str(tmp_path), "--strict"]) == 1
    target.write_text(HEADER + "def test_x(win):\n    expect(win)\n", encoding="utf-8")
    assert lint.main([str(tmp_path), "--github"]) == 1
    assert "::error file=" in capsys.readouterr().out


# ------------------------------------------------------------------ the plugin's own advice


def _python_blocks(page: Path) -> list[str]:
    return re.findall(r"```python\n(.*?)```", page.read_text("utf-8"), flags=re.S)


ADVICE = [p for p in sorted(PLUGIN.rglob("*.md"))
          if "review-tests" not in p.parts and "migrate-tests" not in p.parts
          and "evals" not in p.parts]


@pytest.mark.parametrize("page", ADVICE, ids=lambda p: str(p.relative_to(PLUGIN)))
def test_the_plugin_follows_its_own_rules(page):
    """Code the plugin recommends must pass the checker it ships, or the two teach opposites."""
    for block in _python_blocks(page):
        # Test code only where the block is test code: a standalone script may build a driver.
        name = "test_example.py" if ("def test_" in block or "@pytest.fixture" in block) \
            else "example.py"
        found = [f for f in lint.check_python(Path(name), HEADER + block)
                 if f.severity != "note"]
        assert not found, f"{page.relative_to(PLUGIN)}: {[f.render() for f in found]}"


# ------------------------------------------------------------------ measured false positives
# Each of these was flagged on this repository's own live suites, and each is correct code.


def test_a_bare_locator_that_provokes_a_parse_error_is_fine():
    assert codes(HEADER + "import pytest\nfrom liberaqt.errors import InvalidSelectorError\n"
                 "def test_x(win):\n"
                 "    with pytest.raises(InvalidSelectorError):\n"
                 "        win.locator('QLineEdit[text=')\n") == []


@pytest.mark.parametrize("source", [
    "    with lq.timeout(0.5), pytest.raises(LiberaQtTimeoutError):\n"
    "        win.locator('QPushButton#nope').click()\n",
    "    with lq.timeout(0.5):\n"
    "        with pytest.raises(LiberaQtTimeoutError):\n"
    "            win.locator('QPushButton#nope').click()\n",
    "    lq.set_default_timeout(1.0)\n"
    "    with pytest.raises(LiberaQtTimeoutError):\n"
    "        win.locator('QPushButton#nope').resolve()\n",
])
def test_an_expected_failure_bounded_another_way_is_fine(source):
    assert codes(HEADER + "import pytest\nfrom liberaqt import LiberaQtTimeoutError\n"
                 "def test_x(win, lq):\n" + source) == []


def test_raw_keyboard_input_is_not_retried_so_needs_no_timeout():
    assert codes(HEADER + "import pytest\nfrom liberaqt import LiberaQtError\n"
                 "def test_x(win):\n"
                 "    with pytest.raises(LiberaQtError):\n"
                 "        win.keyboard.press('NoSuchKey')\n") == []
