r"""Three selector defects found by driving Libero, pinned on the client side.

* **A regular expression lost its backslashes.** The quoted-value lexer treated every ``\X`` as
  an escape for ``X``, so ``[text~='^lqt_\d+$']`` reached the agent as ``^lqt_d+$`` and matched
  nothing -- every character class, silently.
* **filter(has_not=...) was dropped.** It travelled as an attribute named ``__has_not``, which
  the agent skipped by design, so the filter matched everything. It is a field of the step now,
  and a client refuses to send one to an agent that does not say it evaluates it.
* **exists raised instead of answering.** A locator inside a closed dialog raised
  ``StaleObjectError`` from ``.exists``, while the dialog's own ``.exists`` said False.

The agent's half -- evaluating ``has_not``, and ``:focused`` -- is pinned live in
``tests/e2e/libero/test_libero_widgets.py`` and ``tests/e2e/qt/test_selectors_live.py``.
"""

import pytest

from liberaqt import InvalidArgumentError, StaleObjectError, UnsupportedOperationError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy

# ------------------------------------------------------------------ escapes


def test_a_regex_keeps_its_backslashes():
    attr = parse(r"QLineEdit[text~='^lqt_\d+\.\w$']").steps[-1].attrs[0]
    assert attr.value == r"^lqt_\d+\.\w$"


def test_the_quote_and_the_backslash_are_still_escapes():
    assert parse(r"QLabel[text='it\'s']").steps[-1].attrs[0].value == "it's"
    assert parse(r'QLabel[text="say \"hi\""]').steps[-1].attrs[0].value == 'say "hi"'
    assert parse(r"QLabel[text='a\\b']").steps[-1].attrs[0].value == "a\\b"


# ------------------------------------------------------------------ has_not


class FindSession:
    """Answers object.find; records what was sent; reports chosen selector features."""

    def __init__(self, features=frozenset({"has", "parent", "has_not", "focused"}), stale=False):
        self.timeouts = TimeoutPolicy(0.2)
        self.slowmo = 0.0
        self.selector_features = features
        self.sent = []
        self.stale = stale

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.sent.append((cmd, params))
        if self.stale:
            raise StaleObjectError("handle 'o18' no longer refers to a live object")
        return {"handles": ["o1", "o2"]}


def test_has_not_travels_as_a_field_of_the_step():
    session = FindSession()
    loc = Locator(session, parse("QFrame"), "win").filter(has_not="QLabel")
    assert loc.count == 2
    step = session.sent[-1][1]["selector"]["steps"][-1]
    assert step["has_not"]["steps"][0]["type"] == "QLabel"
    assert "attrs" not in step, "has_not must not travel as an attribute any more"


def test_has_not_is_refused_by_an_agent_that_would_ignore_it():
    session = FindSession(features=frozenset())
    loc = Locator(session, parse("QFrame"), "win").filter(has_not="QLabel")
    with pytest.raises(UnsupportedOperationError, match="has_not"):
        _ = loc.count
    assert session.sent == [], "nothing may be sent that the agent would answer wrongly"


def test_a_selector_without_has_not_needs_no_feature():
    session = FindSession(features=frozenset())
    assert Locator(session, parse("QFrame"), "win").count == 2


def test_has_not_nested_in_has_is_checked_too():
    session = FindSession(features=frozenset())
    inner = Locator(session, parse("QLabel"), "win").filter(has_not="QIcon")._selector
    outer = Locator(session, parse("QFrame"), "win").filter(has=inner)
    with pytest.raises(UnsupportedOperationError):
        _ = outer.count


@pytest.mark.parametrize("condition", ["has", "has_not"])
def test_a_second_condition_of_a_kind_is_refused(condition):
    """A step has room for one of each, so the second replaced the first without a word."""
    once = Locator(FindSession(), parse("QFrame"), "win").filter(**{condition: "QLabel"})
    with pytest.raises(InvalidArgumentError, match=f"{condition}= already"):
        once.filter(**{condition: "QPushButton"})
    assert once.filter(has_text="a").filter(has_text="b").count == 2, "of texts there may be more"


# ------------------------------------------------------------------ exists


def test_nothing_exists_inside_a_closed_window():
    loc = Locator(FindSession(stale=True), parse("QLineEdit#name"), "dead_window")
    assert loc.exists is False


def test_count_still_says_the_scope_is_gone():
    """Only exists answers False; count keeps the error, which says what went wrong."""
    with pytest.raises(StaleObjectError):
        _ = Locator(FindSession(stale=True), parse("QLineEdit"), "dead_window").count
