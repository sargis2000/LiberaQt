"""`liberaqt inspect` on an application that is busy when it starts.

Libero stays busy for longer than the 5 s idle default after it starts, and inspect waited with
that default and gave up: "UI did not become idle within 5000 ms", nothing inspected. These run
the real command against a scripted driver.
"""

import time

import pytest

from liberaqt import IdleTimeoutError, InvalidSelectorError, cli


class LiveWindow:
    def resolve(self):
        return "o7"

    def tree(self, depth=-1):
        return {"class": "QMainWindow", "children": []}

    def __repr__(self):
        return "<Window 'Libero'>"


class BusyApp:
    def __init__(self, busy: bool):
        self.busy = busy
        self.idle_timeouts = []
        self.windows = [LiveWindow()]
        self._session = object()

    def wait_for_idle(self, timeout=None):
        self.idle_timeouts.append(timeout)
        if self.busy:
            raise IdleTimeoutError("[timeout] UI did not become idle within 5000 ms")


@pytest.fixture
def driver(monkeypatch):
    launched = {}

    class FakeLiberaQt:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def launch(self, exe, **kwargs):
            launched.update(kwargs)
            return launched["app"]

    monkeypatch.setattr(cli, "LiberaQt", FakeLiberaQt)
    monkeypatch.setattr(cli, "WINDOWS_QUIET", 0.0, raising=False)
    import liberaqt.suggest as suggest
    monkeypatch.setattr(suggest, "suggest_all", lambda *a, **k: [])
    monkeypatch.setattr(suggest, "format_table", lambda s: "")
    monkeypatch.setattr(suggest, "summarize", lambda s: "")
    monkeypatch.setattr(suggest, "resolver_for", lambda session, root: lambda selector: [])
    return launched


def test_a_busy_application_is_inspected_anyway(driver, capsys):
    driver["app"] = BusyApp(busy=True)
    assert cli.main(["inspect", "libero.exe"]) == 0
    assert "still busy" in capsys.readouterr().err


def test_the_start_and_the_first_settle_get_the_inspect_timeout(driver):
    driver["app"] = BusyApp(busy=False)
    cli.main(["inspect", "libero.exe", "--timeout", "90"])
    assert driver["timeout"] == 90.0
    assert driver["app"].idle_timeouts == [90.0]


def test_the_default_is_long_enough_for_a_large_application(driver):
    driver["app"] = BusyApp(busy=False)
    cli.main(["inspect", "libero.exe"])
    assert driver["app"].idle_timeouts == [60.0]


class GoneWindow:
    """A window that closed after the list was read: Libero's splash and startup prompt."""

    def resolve(self):
        return "o1"

    def tree(self, depth=-1):
        from liberaqt import StaleObjectError
        raise StaleObjectError("handle 'o1' no longer refers to a live object")


def test_a_window_that_closes_meanwhile_is_skipped_when_validating(driver, monkeypatch, tmp_path,
                                                                    capsys):
    from liberaqt import StaleObjectError

    class Session:
        pass

    def resolver_for(session, root):
        def resolve(selector):
            if root == "o1":
                raise StaleObjectError("handle 'o1' no longer refers to a live object")
            return ["o9"]
        return resolve

    import liberaqt.suggest as suggest
    monkeypatch.setattr(suggest, "resolver_for", resolver_for)
    app = BusyApp(busy=False)
    app._session = Session()
    live = type("W", (), {"resolve": lambda self: "o7"})()
    app.windows = [GoneWindow(), live]
    driver["app"] = app
    objects = tmp_path / "objects.yaml"
    objects.write_text("main:\n  ok: \"QPushButton#ok\"\n", encoding="utf-8")
    assert cli.main(["inspect", "libero.exe", "--validate", str(objects)]) == 0
    assert "1/1 entries resolve uniquely" in capsys.readouterr().out


def test_a_window_that_closes_meanwhile_is_skipped_when_listing(driver, monkeypatch, capsys):
    """Libero's splash was all there was to list, and closed: inspect printed nothing, exit 0."""
    app = BusyApp(busy=False)
    app.windows = [GoneWindow()]
    driver["app"] = app
    assert cli.main(["inspect", "libero.exe", "--json", "--timeout", "0.3"]) == 1
    assert "stayed open long enough" in capsys.readouterr().err


def test_listing_looks_again_until_a_window_stays(driver, monkeypatch, capsys):
    class Live:
        def resolve(self):
            return "o7"

        def tree(self, depth=-1):
            return {"class": "QMainWindow", "children": []}

        def __repr__(self):
            return "<Window 'Information'>"

    class Arriving(BusyApp):
        reads = 0

        @property
        def windows(self):
            Arriving.reads += 1
            return [GoneWindow()] if Arriving.reads == 1 else [Live()]

        @windows.setter
        def windows(self, value):
            pass

    # Without the wait before it, which would do the first look here.
    monkeypatch.setattr(cli, "_wait_for_windows", lambda app, timeout: None, raising=False)
    driver["app"] = Arriving(busy=False)
    assert cli.main(["inspect", "libero.exe", "--json", "--timeout", "5"]) == 0
    assert "<Window 'Information'>" in capsys.readouterr().out


# ------------------------------------------------------------------ choosing and writing

class Window:
    def __init__(self, handle, title, tree):
        self.handle, self.title, self._tree = handle, title, tree

    def resolve(self):
        return self.handle

    def tree(self, depth=-1):
        return self._tree

    def __repr__(self):
        return f"<Window {self.title!r}>"


def _node(cls, handle, text="", name="", children=()):
    return {"class": cls, "handle": handle, "text": text, "objectName": name,
            "children": list(children)}


@pytest.fixture
def designer(monkeypatch):
    """Qt Designer as inspect sees it: its New Form dialog is a child of the main window."""
    dialog = [_node("QPushButton", "o3", text="Create"), _node("QHeaderView", "o4")]
    main = Window("w1", "Qt Designer", _node("QMainWindow", "w1", children=[
        _node("QToolBar", "o1", name="fileToolBar", children=[
            _node("QToolButton", "o2", text="New")]),
        _node("NewForm", "d1", text="New Form", children=dialog),
        _node("QHeaderView", "o5"),
        _node("QHeaderView", "o6"),
    ]))
    new_form = Window("d1", "New Form", _node("NewForm", "d1", text="New Form", children=dialog))
    found = {
        "w1": {"QToolBar#fileToolBar": ["o1"], "QToolButton[text='New']": ["o2"],
               "QPushButton[text='Create']": ["o3"], "QHeaderView": ["o4", "o5", "o6"]},
        "d1": {"QPushButton[text='Create']": ["o3"], "QHeaderView": ["o4"]},
    }

    class App:
        windows = [main, new_form]
        _session = object()

        def wait_for_idle(self, timeout=None):
            pass

    class FakeLiberaQt:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def launch(self, exe, **kwargs):
            return App()

    import liberaqt.suggest as suggest
    monkeypatch.setattr(cli, "LiberaQt", FakeLiberaQt)
    monkeypatch.setattr(cli, "WINDOWS_QUIET", 0.0, raising=False)
    monkeypatch.setattr(suggest, "resolver_for",
                        lambda session, root: lambda selector: found[root].get(selector, []))
    return App


@pytest.fixture
def late_dialog(designer, monkeypatch):
    """Designer from Qt 6.12 on: idle at once, and its New Form dialog opens 0.1 s later."""
    main, new_form = designer.windows
    idle = []

    monkeypatch.setattr(designer, "wait_for_idle",
                        lambda self, timeout=None: idle.append(time.monotonic()))
    monkeypatch.setattr(designer, "windows", property(
        lambda self: [main, new_form] if time.monotonic() - idle[-1] > 0.1 else [main]))
    monkeypatch.setattr(cli, "WINDOWS_QUIET", 0.3, raising=False)


def test_a_window_that_opens_just_after_the_start_is_listed(late_dialog, capsys):
    """Designer asks for its dialog through a timer, and idle says nothing about a timer."""
    assert cli.main(["inspect", "designer.exe"]) == 0
    assert "=== <Window 'New Form'> ===" in capsys.readouterr().out


def test_a_map_is_checked_against_the_windows_the_start_brings(late_dialog, tmp_path, capsys):
    """Its first entries were checked before the dialog was there, and 102 of 103 were found."""
    pytest.importorskip("yaml")
    path = tmp_path / "objects.yaml"
    path.write_text("a_form:\n  create: \"QPushButton[text='Create']\"\n"
                    'b_form:\n  header_view: "QHeaderView"\n', encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 0
    assert "2/2 entries resolve uniquely" in capsys.readouterr().out


def test_windows_that_never_settle_are_listed_as_they_are(designer, monkeypatch, capsys):
    """An application that opens and closes something all the time is still worth seeing."""
    main, new_form = designer.windows
    looks = []

    def windows(self):
        looks.append(1)
        return [main, new_form] if len(looks) % 2 else [main]

    monkeypatch.setattr(designer, "windows", property(windows))
    monkeypatch.setattr(cli, "WINDOWS_QUIET", 0.2, raising=False)
    begun = time.monotonic()
    assert cli.main(["inspect", "designer.exe", "--timeout", "0.4"]) == 0
    assert "=== <Window 'Qt Designer'> ===" in capsys.readouterr().out
    assert time.monotonic() - begun < 3


def test_a_window_inside_another_is_left_out_of_its_table(designer, capsys):
    """Designer's New Form dialog was printed twice, positions counted across the main window."""
    assert cli.main(["inspect", "designer.exe"]) == 0
    out = capsys.readouterr().out
    main, dialog = out.split("=== <Window 'New Form'> ===")
    assert "Create" not in main
    assert "NewForm 'New Form' inside it is a window of its own" in main
    assert "QPushButton[text='Create']" in dialog


def test_window_chooses_by_part_of_the_title_and_still_leaves_the_others_out(designer, capsys):
    assert cli.main(["inspect", "designer.exe", "--window", "designer"]) == 0
    out = capsys.readouterr().out
    assert "<Window 'Qt Designer'>" in out and "<Window 'New Form'>" not in out
    assert "Create" not in out, "the dialog is left out even when it gets no table of its own"


def test_window_that_matches_nothing_says_what_there_is(designer, capsys):
    assert cli.main(["inspect", "designer.exe", "--window", "Preferences",
                     "--timeout", "0.3"]) == 1
    assert "the titles seen were ['New Form', 'Qt Designer']" in capsys.readouterr().err


def test_grep_keeps_the_rows_that_mention_it(designer, capsys):
    assert cli.main(["inspect", "designer.exe", "--window", "designer", "--grep", "NEW"]) == 0
    out = capsys.readouterr().out
    assert "QToolButton[text='New']" in out
    assert "QHeaderView" not in out.split("(1 of 4 rows mention 'NEW')")[0]


def test_map_writes_an_object_map_that_validates(designer, tmp_path, capsys):
    pytest.importorskip("yaml")
    from liberaqt.session import ObjectMap

    path = tmp_path / "objects.yaml"
    assert cli.main(["inspect", "designer.exe", "--map", str(path)]) == 0
    assert f"wrote 4 entries to {path}" in capsys.readouterr().out
    assert dict(ObjectMap.load(str(path)).items()) == {
        "qt_designer.file_tool_bar": "QToolBar#fileToolBar",
        "qt_designer.new": "QToolButton[text='New']",
        "new_form.create": "QPushButton[text='Create']",
        "new_form.header_view": "QHeaderView",
    }

    # The dialog's header view is unique in the dialog and one of three in the main window. That
    # is not ambiguous: the largest count used to decide, and failed the map just written.
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 0
    out = capsys.readouterr().out
    assert "4/4 entries resolve uniquely" in out
    assert "(also matches 3 in 'Qt Designer')" in out


def test_map_will_not_overwrite_a_file_and_says_so_before_launching(designer, tmp_path,
                                                                    monkeypatch, capsys):
    path = tmp_path / "objects.yaml"
    path.write_text("mine: {}\n", encoding="utf-8")
    monkeypatch.setattr(designer, "wait_for_idle", lambda self, timeout=None: pytest.fail(
        "launched before refusing"))
    assert cli.main(["inspect", "designer.exe", "--map", str(path)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "mine: {}\n"


def test_validate_reports_an_empty_or_broken_entry_and_goes_on(designer, tmp_path, capsys):
    pytest.importorskip("yaml")
    path = tmp_path / "objects.yaml"
    path.write_text('main:\n  ok: "QToolBar#fileToolBar"\n  empty:\n  comment: #okButton\n'
                    '  list: [text=OK]\n  broken: "QPushButton["\n  nth: "QPushButton:nth(x)"\n',
                    encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 1
    out = capsys.readouterr().out
    assert "INVALID    main.empty" in out and "not a selector: empty" in out
    assert "INVALID    main.comment" in out and "YAML needs quotes" in out
    assert "INVALID    main.list" in out and "not a selector: ['text=OK']" in out
    assert "INVALID    main.broken" in out and "expected an identifier" in out
    # int("x") ended the command with a traceback, and nothing was said about the rest.
    assert "INVALID    main.nth" in out and "':nth()' takes a number" in out
    assert "1/6 entries resolve uniquely" in out


def test_validate_reports_an_entry_only_the_agent_can_refuse_and_goes_on(
        designer, monkeypatch, tmp_path, capsys):
    """Whether a regular expression is one is for the application's own Qt to say."""
    pytest.importorskip("yaml")
    import liberaqt.suggest as suggest

    def ask(selector):
        if "~=" in selector:
            raise InvalidSelectorError("[text~='('] is not a regular expression: missing )")
        return ["o1"]
    monkeypatch.setattr(suggest, "resolver_for", lambda session, root: ask)
    path = tmp_path / "objects.yaml"
    path.write_text("main:\n  broken: \"QPushButton[text~='(']\"\n  other: QStatusBar\n",
                    encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 1
    out = capsys.readouterr().out
    assert "INVALID    main.broken" in out and "is not a regular expression" in out
    assert "ok         main.other" in out and "1/2 entries resolve uniquely" in out


@pytest.mark.parametrize("written", ["just a string\n", "- QPushButton\n", 'main: "QLabel\n'])
def test_validate_refuses_a_file_that_is_no_map_before_launching(monkeypatch, written, tmp_path,
                                                                 capsys):
    """Each was a traceback, and only after the application had been launched."""
    pytest.importorskip("yaml")
    monkeypatch.setattr(cli, "LiberaQt", lambda **kw: pytest.fail("the application was launched"))
    path = tmp_path / "objects.yaml"
    path.write_text(written, encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 1
    assert f"error: the object map {path}" in capsys.readouterr().err


def test_validate_refuses_a_map_that_holds_nothing(designer, tmp_path, capsys):
    """A file cut short, or the wrong one, was "0/0 entries resolve uniquely" and exit code 0."""
    pytest.importorskip("yaml")
    path = tmp_path / "objects.yaml"
    path.write_text("# nothing here yet\n", encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 1
    said = capsys.readouterr()
    assert f"{path} holds no entries" in said.err and "resolve uniquely" not in said.out


def test_validate_accepts_an_entry_unique_in_one_window_and_repeated_in_another(designer,
                                                                                tmp_path, capsys):
    pytest.importorskip("yaml")
    path = tmp_path / "objects.yaml"
    path.write_text('new_form:\n  header_view: "QHeaderView"\n', encoding="utf-8")
    assert cli.main(["inspect", "designer.exe", "--validate", str(path)]) == 0
    assert "1/1 entries resolve uniquely" in capsys.readouterr().out
