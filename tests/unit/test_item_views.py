"""Addressing item views: auto-wait, column numbering, and reading a bounded slice.

Regression cover for four defects found by driving Qt Assistant, all of which produced a wrong
answer rather than an error:

* ``row()`` / ``item()`` / ``cell()`` did not retry, so a view still filling from a worker
  thread raised immediately -- the one corner of the API that did not wait.
* ``to_records()`` could not be bounded, so polling a 34,517-row view cost a megabyte a time.
* the ``headers`` the agent already returns were discarded by the client.
* the column keys ``to_records()`` produced were 1-based while ``cell()`` is 0-based.

For what a row and a header offer: a cell of the row by its column alone, a look that does not
scroll, and a click on a header by its caption. And for rows being locators like any other: looked
for when they are used, and an error when there are several.
"""

import operator

import pytest

from liberaqt.errors import AmbiguousSelectorError, InvalidArgumentError, ObjectNotFoundError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.expect import _root_cause
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy


class ItemViewSession:
    """Resolves one view, and answers for its rows as an agent does.

    Args:
        texts: What the rows read, top to bottom.
        fills_after: How many looks at the view find it empty before they are there.
        rows: What reading the model gives.
        headers: The names of its columns.
    """

    def __init__(self, texts=("first",), *, fills_after=0, rows=None, headers=None):
        self.timeouts = TimeoutPolicy(2.0)
        self.slowmo = 0.0
        self.calls = []
        self.texts = list(texts)
        self._fills_after = fills_after
        self._rows = rows if rows is not None else [{"0": "first"}]
        self._headers = headers if headers is not None else ["0"]

    def call(self, cmd, params=None, timeout=None, selector=None):
        params = params or {}
        self.calls.append((cmd, params))
        if cmd == "object.find":
            return {"handles": ["view1"]}
        if cmd == "widget.item_rect":
            there = len(self.sent(cmd)) > self._fills_after
            return self._look(params, self.texts if there else [])
        if cmd == "widget.header_rect":
            return {"handle": "header", "rect": [100, 0, 50, 21]}
        if cmd == "object.info":
            return {"handle": params["handle"], "text": "first", "visible": True,
                    "geometry": [0, 20, 300, 20]}
        if cmd == "input.click":
            return {"pos": params.get("pos")}
        if cmd == "widget.model_data":
            rows = self._rows
            limit = params.get("max_rows")
            if limit is not None:
                rows = rows[:limit]
            return {"rows": rows, "headers": self._headers}
        raise AssertionError(f"unexpected command {cmd}")

    def _look(self, params, texts):
        if "text" in params:
            fits = operator.contains if params.get("match") == "contains" else operator.eq
            places = [at for at, text in enumerate(texts) if fits(text, params["text"])]
        else:
            places = [at for at in range(len(texts)) if at == params.get("row", 0)]
        items = [{"handle": f"{params['handle']}/{at}", "row": at, "column": 0, "text": texts[at],
                  "rect": [0, 20 * at, 300, 20]} for at in places]
        if params.get("all"):
            return {"items": items[:params.get("limit", len(items))], "total": len(items)}
        if "nth" in params:
            items = items[params["nth"]:][:1]
        if len(items) > 1:
            raise AmbiguousSelectorError(None, message=f"[ambiguous] rows {places} match", hint="")
        if not items:
            raise ObjectNotFoundError(None, message="[not_found] no such row")
        return items[0]

    def wait_for_idle(self, **kw):
        pass

    def sent(self, cmd):
        return [params for name, params in self.calls if name == cmd]


def _view(session):
    return Locator(session, parse("QTreeView"))


# ------------------------------------------------------------------ a row is a locator


@pytest.mark.parametrize("call", [
    lambda v: v.row(index=0),
    lambda v: v.row("Synth"),
    lambda v: v.item("Synthesize"),
    lambda v: v.cell(0, 0),
])
def test_a_row_is_looked_for_when_it_is_used_and_waited_for(call):
    """A view populated from a worker thread is the commonest async thing a desktop app does."""
    session = ItemViewSession(["Synthesize"], fills_after=3)
    located = call(_view(session))
    assert not session.calls, "building it asks for nothing"

    located.click()
    assert len(session.sent("widget.item_rect")) == 4, "it is looked for until the model is filled"
    assert [params["handle"] for params in session.sent("input.click")] == ["view1/0"]


def test_a_lookup_that_never_succeeds_still_gives_up():
    session = ItemViewSession(fills_after=10_000)
    with pytest.raises(LiberaQtTimeoutError, match="input.click on row 0 in QTreeView"):
        _view(session).row(index=0).click(timeout=0.2)


def test_timeout_zero_means_one_attempt():
    session = ItemViewSession(fills_after=10_000)
    with pytest.raises(LiberaQtTimeoutError):
        _view(session).cell(0, 0).click(timeout=0)
    attempts = len(session.sent("widget.item_rect"))
    assert attempts == 1, f"timeout=0 must not retry, made {attempts} attempts"


def test_a_row_is_found_anew_each_time_it_is_used():
    """It was found when it was named, so once the view had been refreshed, it was "gone"."""
    session = ItemViewSession(["Mango"])
    row = _view(session).item("Mango")
    assert row.resolve() == "view1/0"
    session.texts.insert(0, "Apple")
    assert row.resolve() == "view1/1"


def test_several_rows_with_the_text_are_an_error_that_says_so():
    """The first one was taken without a word, so ``row("Man")`` clicked whichever that was."""
    row = _view(ItemViewSession(["Mandarin", "Kiwi", "Mango"])).row("Man")
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        row.click(timeout=0)
    cause = _root_cause(excinfo.value.__cause__)
    assert isinstance(cause, AmbiguousSelectorError)
    assert "rows [0, 2] match" in str(cause) and "name it exactly with item()" in str(cause)

    assert [chosen.resolve() for chosen in (row.first, row.nth(1), row.last)] == [
        "view1/0", "view1/2", "view1/2"]
    with pytest.raises(LiberaQtTimeoutError, match=r"row containing 'Man':nth\(2\) in QTreeView"):
        row.nth(2).resolve(timeout=0)


def test_rows_are_counted_and_listed_like_any_other_match():
    row = _view(ItemViewSession(["Mandarin", "Kiwi", "Mango"])).row("Man")
    assert (row.count, row.exists) == (2, True)
    assert (row.last.count, row.nth(2).count, row.nth(2).exists) == (1, 0, False)
    assert [repr(found) for found in row.all()] == [
        "<Locator row 0 ('Mandarin') in QTreeView, handle view1/0>",
        "<Locator row 2 ('Mango') in QTreeView, handle view1/2>"]

    absent = _view(ItemViewSession()).item("Fig")
    assert (absent.count, absent.exists, absent.all()) == (0, False, [])


@pytest.mark.parametrize("call, error, message", [
    (lambda v: v.row(), InvalidArgumentError, "takes one of has_text and index"),
    (lambda v: v.row("Man", index=0), InvalidArgumentError, "only one"),
    (lambda v: v.row(""), InvalidArgumentError, "which everything contains"),
    (lambda v: v.row(3), TypeError, "or index="),
    (lambda v: v.row(index=-1), InvalidArgumentError, "there is no row -1"),
    (lambda v: v.item(3), TypeError, "the text of the item"),
    (lambda v: v.cell(), InvalidArgumentError, "takes a column"),
    (lambda v: v.cell(0, -1), InvalidArgumentError, "there is no column -1"),
    (lambda v: v.cell("Volume", "Value"), TypeError, r"view.row\('Volume'\).cell\('Value'\)"),
    (lambda v: v.row("Man").filter(has_text="go"), TypeError, "choose among several with .first"),
    (lambda v: v.row("Man").first.nth(1), IndexError, "one object already"),
    (lambda v: v.cell(0, 0).nth(1), IndexError, "one object already"),
])
def test_what_names_no_row_is_refused_before_anything_is_asked(call, error, message):
    session = ItemViewSession()
    with pytest.raises(error, match=message):
        call(_view(session))
    assert not session.calls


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
    session = ItemViewSession(["Volume"])
    row = _view(session).row("Volume")
    for cell in (row.cell("Value"), row.cell(column=2), row.cell(0, "Value")):
        cell.resolve()

    asked = [p for p in session.sent("widget.item_rect") if p["handle"] == "view1/0"]
    assert [(p.get("row"), p["column"]) for p in asked] == [(None, "Value"), (None, 2),
                                                            (0, "Value")]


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
