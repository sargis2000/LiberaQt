"""The exceptions a test catches: what each one is, and what is in its message."""

import builtins

import pytest

import liberaqt
from liberaqt import errors
from liberaqt.errors import (
    AmbiguousSelectorError,
    IdleTimeoutError,
    InvalidArgumentError,
    InvalidSelectorError,
    LiberaQtError,
    LiberaQtTimeoutError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
    from_agent_error,
)

EVERY = [value for value in vars(errors).values()
         if isinstance(value, type) and issubclass(value, LiberaQtError)]


@pytest.mark.parametrize("error, also", [
    (LiberaQtTimeoutError, builtins.TimeoutError),
    (IdleTimeoutError, LiberaQtTimeoutError),
    (InvalidArgumentError, ValueError),
    (InvalidSelectorError, ValueError),
])
def test_an_error_is_caught_as_the_one_python_has_for_it(error, also):
    """``except TimeoutError`` caught none of the timeouts, though one had that very name."""
    with pytest.raises(also):
        raise error("no")
    assert issubclass(error, LiberaQtError)


def test_the_name_a_timeout_used_to_have_still_works():
    from liberaqt.errors import TimeoutError as by_its_old_name
    assert by_its_old_name is LiberaQtTimeoutError
    assert liberaqt.LiberaQtTimeoutError is LiberaQtTimeoutError


def test_the_package_exports_what_a_test_catches():
    for name in ("LiberaQtError", "LiberaQtTimeoutError", "InvalidArgumentError"):
        assert name in liberaqt.__all__ and getattr(liberaqt, name) is getattr(errors, name)


def test_no_error_hides_one_of_pythons():
    """A star import, or a name typed from memory, must not mean another class than Python's."""
    named_like_pythons = [error.__name__ for error in EVERY if hasattr(builtins, error.__name__)]
    assert named_like_pythons == []
    assert "TimeoutError" not in liberaqt.__all__


@pytest.mark.parametrize("code, error, retried", [
    ("not_found", ObjectNotFoundError, True),
    ("ambiguous", AmbiguousSelectorError, True),
    ("stale", StaleObjectError, True),
    ("invalid_params", InvalidArgumentError, False),
    ("unsupported", UnsupportedOperationError, False),
    ("timeout", LiberaQtTimeoutError, True),
    ("internal", LiberaQtError, True),
    ("something of a later agent", LiberaQtError, True),
])
def test_what_the_agent_says_is_an_error_of_its_kind(code, error, retried):
    raised = from_agent_error({"code": code, "message": "no wheel here", "data": {"at": 3}})
    assert type(raised) is error
    assert raised.retryable is retried
    assert raised.data == {"at": 3}
    assert f"[{code}] no wheel here" in str(raised)


def test_several_rows_or_tabs_keep_the_words_of_the_agent():
    """They were "selector matched 3 objects ... .first / .nth(i)", which fits neither of them."""
    raised = from_agent_error({
        "code": "ambiguous", "data": {"total": 3},
        "message": "2 tabs read 'Log', at 0 and 4; choose one by its index"})
    assert str(raised) == "[ambiguous] 2 tabs read 'Log', at 0 and 4; choose one by its index"
    assert raised.matches == []


def test_an_ambiguous_selector_lists_the_first_matches_and_counts_them_all():
    raised = AmbiguousSelectorError("QLabel", [{"handle": f"o{n}"} for n in range(8)], total=30)
    message = str(raised)
    assert "selector matched 30 objects, expected exactly 1: QLabel" in message
    assert "o7" in message and "... and 22 more" in message and ".nth(i)" in message
