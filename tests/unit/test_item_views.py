"""Addressing item views: auto-wait, column numbering, and reading a bounded slice.

Regression cover for four defects found by driving Qt Assistant, all of which produced a wrong
answer rather than an error:

* ``row()`` / ``item()`` / ``cell()`` did not retry, so a view still filling from a worker
  thread raised immediately -- the one corner of the API that did not wait.
* ``to_records()`` could not be bounded, so polling a 34,517-row view cost a megabyte a time.
* the ``headers`` the agent already returns were discarded by the client.
* the column keys ``to_records()`` produced were 1-based while ``cell()`` is 0-based.

And for what a row and a header offer: a cell of the row by its column alone, a look that does not
scroll, and a click on a header by its caption.
"""

import pytest

from liberaqt.errors import ObjectNotFoundError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy


class ItemViewSession:
    """Resolves one handle, then answers item-view commands from a script."""

    def __init__(self, *, fills_after=0, rows=None, headers=None):
        self.timeouts = TimeoutPolicy(2.0)
        self.slowmo = 0.0
        self.calls = []
        self._attempts = 0
        self._fills_after = fills_after
        self._rows = rows if rows is not None else [{"0": "first"}]
        self._headers = headers if headers is not None else ["0"]

    def call(self, cmd, params=None, timeout=None, selector=None):
        params = params or {}
        self.calls.append((cmd, params))
        if cmd == "object.find":
            return {"handles": ["view1"]}
        if cmd == "widget.item_rect":
            self._attempts += 1
            if self._attempts <= self._fills_after:
                raise ObjectNotFoundError("row 0 is out of range; the view has 0")
            return {"handle": f"item{self._attempts - self._fills_after}"}
        if cmd == "widget.header_rect":
            return {"handle": "header", "rect": [100, 0, 50, 21]}
        if cmd == "object.info":
            return {"handle": params["handle"], "text": "first", "visible": True,
                    "geometry": [0, 20, 300, 20]}
        if cmd == "input.click":
            return {"pos": params["pos"]}
        if cmd == "widget.model_data":
            rows = self._rows
            limit = params.get("max_rows")
            if limit is not None:
                rows = rows[:limit]
            return {"rows": rows, "headers": self._headers}
        raise AssertionError(f"unexpected command {cmd}")

    def wait_for_idle(self, **kw):
        pass

    def sent(self, cmd):
        return [params for name, params in self.calls if name == cmd]


def _view(session):
    return Locator(session, parse("QTreeView"))


# ------------------------------------------------------------------ auto-wait


@pytest.mark.parametrize("call", [
    lambda v: v.row(index=0),
    lambda v: v.item("Synthesize"),
    lambda v: v.cell(0, 0),
])
def test_an_item_view_lookup_waits_for_the_model_to_fill(call):
    """A view populated from a worker thread is the commonest async thing a desktop app does."""
    session = ItemViewSession(fills_after=3)
    located = call(_view(session))

    assert located is not None
    attempts = sum(1 for cmd, _ in session.calls if cmd == "widget.item_rect")
    assert attempts == 4, f"expected retries until the model filled, made {attempts} attempts"


def test_a_lookup_that_never_succeeds_still_gives_up():
    session = ItemViewSession(fills_after=10_000)
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        _view(session).row(index=0, timeout=0.2)
    assert "row" in str(excinfo.value)


def test_timeout_zero_means_one_attempt():
    session = ItemViewSession(fills_after=10_000)
    with pytest.raises(LiberaQtTimeoutError):
        _view(session).cell(0, 0, timeout=0)
    attempts = sum(1 for cmd, _ in session.calls if cmd == "widget.item_rect")
    assert attempts == 1, f"timeout=0 must not retry, made {attempts} attempts"


# ------------------------------------------------------------------ reading the model


def test_to_records_can_be_bounded():
    session = ItemViewSession(rows=[{"0": str(i)} for i in range(100)])
    assert len(_view(session).to_records(max_rows=5)) == 5
    sent = [p for c, p in session.calls if c == "widget.model_data"][0]
    assert sent["max_rows"] == 5, "the bound has to reach the agent, not just trim locally"


def test_to_records_unbounded_sends_no_limit():
    session = ItemViewSession()
    _view(session).to_records()
    sent = [p for c, p in session.calls if c == "widget.model_data"][0]
    assert "max_rows" not in sent


def test_a_record_has_its_columns_in_the_order_of_the_view():
    """JSON sorts them by name, so the first value of a row was that of any column."""
    session = ItemViewSession(headers=["Name", "Amount", "Name [2]"],
                              rows=[{"Amount": 4, "Name": "leaf", "Name [2]": "Blatt"}])
    record, = _view(session).to_records()
    assert list(record.items()) == [("Name", "leaf"), ("Amount", 4), ("Name [2]", "Blatt")]


def test_headers_are_reachable():
    """The agent has always returned them; the client used to drop them on the floor."""
    session = ItemViewSession(headers=["Name", "Value"])
    assert _view(session).headers() == ["Name", "Value"]


def test_reading_headers_does_not_drag_the_whole_model_across():
    session = ItemViewSession(rows=[{"0": str(i)} for i in range(50_000)])
    _view(session).headers()
    sent = [p for c, p in session.calls if c == "widget.model_data"][0]
    assert sent["max_rows"] == 0


# ------------------------------------------------------------------ a cell of a row, a header


def test_a_row_gives_a_cell_by_its_column_alone():
    """``row.cell(0, "Value")`` was the only way, and it is a cell of a row beneath that one."""
    session = ItemViewSession()
    row = _view(session).row("Volume")
    row.cell("Value")
    row.cell(column=2)
    row.cell(0, "Value")

    asked = [(p["handle"], p["row"], p["column"]) for p in session.sent("widget.item_rect")[1:]]
    assert asked == [("item1", None, "Value"), ("item1", None, 2), ("item1", 0, "Value")]


def test_looking_at_a_row_does_not_scroll_to_it():
    """Reading one opened the branch it was in, so the test changed what it was looking at."""
    session = ItemViewSession()
    row = _view(session).row(index=0)
    assert (row.text, row.is_visible, row.is_checked) == ("first", True, False)
    assert [p["reveal"] for p in session.sent("object.info")] == [False] * 3

    assert row.geometry == (0, 20, 300, 20)
    assert session.sent("object.info")[-1]["reveal"], "control: it has no place unless it shows"


def test_a_header_is_clicked_in_the_middle_by_its_caption():
    session = ItemViewSession()
    _view(session).click_header("Size", button="right", modifiers=["Ctrl"], mode="synthetic")

    assert session.sent("widget.header_rect") == [{"handle": "view1", "column": "Size"}]
    click, = session.sent("input.click")
    assert (click["handle"], click["pos"]) == ("header", [125, 10])
    assert (click["button"], click["modifiers"]) == ("right", ["Ctrl"])
    assert click["mode"] == "synthetic"
