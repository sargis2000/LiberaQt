"""`liberaqt inspect` on an application that is busy when it starts.

Libero stays busy for longer than the 5 s idle default after it starts, and inspect waited with
that default and gave up: "UI did not become idle within 5000 ms", nothing inspected. These run
the real command against a scripted driver.
"""

import pytest

from liberaqt import IdleTimeoutError, cli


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


def test_listing_looks_again_until_a_window_stays(driver, capsys):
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

    driver["app"] = Arriving(busy=False)
    assert cli.main(["inspect", "libero.exe", "--json", "--timeout", "5"]) == 0
    assert "<Window 'Information'>" in capsys.readouterr().out
