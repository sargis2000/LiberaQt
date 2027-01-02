"""Window-scoped `Mouse` and `Keyboard`: per-call mode, and chords that mean one thing.

Two gaps `docs/ACTIONS.md` used to admit to, both closed here:

* every `Locator` action took a per-call ``mode=`` while `Mouse.*` and `Keyboard.*` silently
  followed the session default, so there was no way to make one raw click synthetic;
* `Locator.type` parsed ``<Ctrl+A>`` chords and `Keyboard.type` typed the angle
  brackets as literal characters. Same method name, same-looking string, different meaning.

These assert on the params put on the wire, since that is the entire contract: the client's job
is to say what it wants, and the agent's to deliver it.
"""

import re
from types import SimpleNamespace

import pytest

from liberaqt.application import Application
from liberaqt.errors import ConnectionLostError, InvalidArgumentError
from liberaqt.keyboard import Keyboard, split_chords
from liberaqt.locator import Locator
from liberaqt.mouse import Mouse
from liberaqt.selectors import parse
from liberaqt.session import Session
from liberaqt.waits import TimeoutPolicy


class RecordingSession:
    """Records every command and its params, answering nothing in particular."""

    def __init__(self):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.holds_input = False
        self.calls = []
        self.waited = []

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params or {}))
        self.waited.append(timeout)
        return {"handles": ["o1"]} if cmd == "object.find" else {}

    def wait_for_idle(self, **kw):
        pass

    def inputs(self):
        return [(cmd, params) for cmd, params in self.calls if cmd.startswith("input.")]


@pytest.fixture
def session():
    return RecordingSession()


@pytest.fixture
def field(session):
    return Locator(session, parse("QLineEdit"), "win")


# ------------------------------------------------------------------ per-call mode


MOUSE_CALLS = [
    ("click", (10, 20), "input.click"),
    ("move", (10, 20), "input.hover"),
    ("down", (), "input.press"),
    ("up", (), "input.release"),
    ("wheel", (10, 20), "input.wheel"),
]


@pytest.mark.parametrize(("method", "args", "cmd"), MOUSE_CALLS)
def test_mouse_forwards_an_explicit_mode(session, method, args, cmd):
    getattr(Mouse(session, "win"), method)(*args, mode="synthetic")
    sent_cmd, params = session.calls[-1]
    assert sent_cmd == cmd
    assert params["mode"] == "synthetic"


@pytest.mark.parametrize(("method", "args", "cmd"), MOUSE_CALLS)
def test_mouse_omits_mode_when_not_asked_for(session, method, args, cmd):
    """Omitted, not null: the agent falls back to the session mode on absence."""
    getattr(Mouse(session, "win"), method)(*args)
    _, params = session.calls[-1]
    assert "mode" not in params


def test_mouse_drag_forwards_mode(session):
    Mouse(session, "win").drag((0, 0), (5, 5), mode="native")
    cmd, params = session.calls[-1]
    assert cmd == "input.drag"
    assert params["mode"] == "native"


KEYBOARD_CALLS = [
    ("press", ("Ctrl+S",), "input.key"),
    ("type", ("abc",), "input.type_text"),
    ("down", ("Shift",), "input.press"),
    ("up", ("Shift",), "input.release"),
]


@pytest.mark.parametrize(("method", "args", "cmd"), KEYBOARD_CALLS)
def test_keyboard_forwards_an_explicit_mode(session, method, args, cmd):
    getattr(Keyboard(session, "win"), method)(*args, mode="synthetic")
    sent_cmd, params = session.calls[-1]
    assert sent_cmd == cmd
    assert params["mode"] == "synthetic"


@pytest.mark.parametrize(("method", "args", "cmd"), KEYBOARD_CALLS)
def test_keyboard_omits_mode_when_not_asked_for(session, method, args, cmd):
    getattr(Keyboard(session, "win"), method)(*args)
    _, params = session.calls[-1]
    assert "mode" not in params


def test_the_window_handle_always_rides_along(session):
    Mouse(session, "win-7").click(1, 2)
    assert session.calls[-1][1]["handle"] == "win-7"
    Keyboard(session, "win-7").press("A")
    assert session.calls[-1][1]["handle"] == "win-7"


# ------------------------------------------------------------------ chords


def test_keyboard_type_splits_chords_out_of_the_text(session):
    """The gap that mattered: this used to send one type_text containing "<Ctrl+A>"."""
    Keyboard(session, "win").type("hello<Ctrl+A>replaced")
    assert [c for c, _ in session.calls] == [
        "input.type_text", "input.key", "input.type_text",
    ]
    assert session.calls[0][1]["text"] == "hello"
    assert session.calls[1][1]["key"] == "Ctrl+A"
    assert session.calls[2][1]["text"] == "replaced"


def test_plain_text_is_still_one_call(session):
    Keyboard(session, "win").type("nothing special here")
    assert len(session.calls) == 1
    assert session.calls[0][1]["text"] == "nothing special here"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("abc", [("text", "abc")]),
        ("<Ctrl+A>", [("chord", "Ctrl+A")]),
        ("a<Enter>b", [("text", "a"), ("chord", "Enter"), ("text", "b")]),
        ("<Ctrl+Shift+S>", [("chord", "Ctrl+Shift+S")]),
        # A '<' that does not open a chord-shaped token stays literal.
        ("a < b", [("text", "a < b")]),
        ("2 <3 and 4> 1", [("text", "2 <3 and 4> 1")]),
        ("", []),
    ],
)
def test_split_chords_decides_what_is_a_chord(text, expected):
    assert list(split_chords(text)) == expected


def test_a_text_can_be_typed_as_it_stands(session, field):
    """A text from elsewhere, such as a template, may well have a ``<b>`` in it."""
    Keyboard(session, "win").type("<b>bold</b>", chords=False)
    field.type("<b>bold</b>", chords=False)
    assert [(cmd, params["text"]) for cmd, params in session.inputs()] == [
        ("input.type_text", "<b>bold</b>")] * 2


@pytest.mark.parametrize("type_into", [
    lambda session, field: field.type("List<int>"),
    lambda session, field: Keyboard(session, "win").type("List<int>"),
    lambda session, field: field.type("<int>"),
], ids=["a field", "a window", "at once"])
def test_a_text_in_angle_brackets_says_how_it_is_typed_as_it_stands(session, field, monkeypatch,
                                                                   type_into):
    """The agent only knows that ``int`` is no key, and not that it stood in a text."""
    answer = session.call

    def call(cmd, params=None, **kw):
        if cmd == "input.key":
            raise InvalidArgumentError("[invalid_params] 'int' names no key this Qt knows")
        return answer(cmd, params, **kw)

    monkeypatch.setattr(session, "call", call)
    with pytest.raises(InvalidArgumentError, match="'int' names no key.*\n.*chords=False"):
        type_into(session, field)


def test_what_follows_a_chord_goes_where_the_chord_led(session, field):
    """``type("bob<Tab>secret")`` typed all of it into the first field.

    Each piece was aimed at the field that the typing began in, and gave it the focus back.
    """
    field.type("bob<Tab>secret")
    Keyboard(session, "win").type("bob<Tab>secret")
    follows = [params.get("follow", False) for _, params in session.inputs()]
    assert follows == [False, True, True] * 2


def test_typing_nothing_still_needs_something_to_type_into(session, field):
    """``type("")`` sent nothing at all, so it passed on a field that is not there."""
    field.type("")
    Keyboard(session, "win").type("")
    assert [(cmd, params["text"]) for cmd, params in session.inputs()] == [
        ("input.type_text", "")] * 2


def test_locator_and_keyboard_agree_on_the_same_string():
    """The whole reason the splitter is shared: one string, one meaning."""
    from liberaqt.keyboard import keystrokes
    from liberaqt.locator import keystrokes as from_locator

    assert from_locator is keystrokes


def test_a_delay_is_kept_within_a_text_and_beside_a_chord(monkeypatch):
    """``type("ab", delay=0.1)`` typed both at once: the delay was between two *commands*."""
    from liberaqt import keyboard

    slept = []
    monkeypatch.setattr(keyboard.time, "sleep", slept.append)
    assert list(keyboard.keystrokes("ab<Ctrl+A>c", 0.1)) == [
        ("input.type_text", {"text": "ab", "delay_ms": 100}, 0.2),
        ("input.key", {"key": "Ctrl+A", "follow": True}, 0.0),
        ("input.type_text", {"text": "c", "delay_ms": 100, "follow": True}, 0.1),
    ]
    assert slept == [0.1, 0.1], "one between each two of the three commands"


def test_the_answer_to_slow_typing_is_waited_for_as_long_as_it_takes(session):
    Keyboard(session, "win").type("abcd", delay=2)
    cmd, params = session.calls[-1]
    assert (cmd, params["text"], params["delay_ms"]) == ("input.type_text", "abcd", 2000)
    assert session.waited == [session.timeouts.default + 8]


# ------------------------------------------------------------------ what is held between calls


@pytest.mark.parametrize("hold", [
    lambda session: Keyboard(session, "win").down("Shift"),
    lambda session: Mouse(session, "win").down(),
], ids=["a key", "a button"])
def test_what_is_held_down_can_be_let_go_of_without_knowing_what_it_is(hold):
    sent = []

    class Transport:
        def call(self, cmd, params=None, timeout=None, selector=None):
            sent.append((cmd, params))

    session = Session(Transport())
    session.release_held()
    assert not sent, "nothing was held"
    hold(session)
    del sent[:]
    session.release_held()
    session.release_held()
    assert sent == [("input.release", {"all": True})], "once is enough"


def test_an_application_that_has_gone_holds_nothing():
    class Transport:
        def call(self, *args, **kwargs):
            raise ConnectionLostError("the application is gone")

    session = Session(Transport())
    session.holds_input = True
    session.release_held()


# ------------------------------------------------------------------ arguments that mean nothing


#: What each took for the left button, no key and one click, and reported that it had worked.
MEANS_NOTHING = [
    ("click", {"button": "rihgt"}, "no mouse button is called 'rihgt'"),
    ("click", {"button": None}, "no mouse button is called None"),
    ("click", {"modifiers": ["Ctlr"]}, "no modifier key is called 'Ctlr'"),
    ("click", {"modifiers": "Shift+Hyper"}, "no modifier key is called 'Hyper'"),
    ("click", {"count": 0}, "at least 1, not 0"),
    ("click", {"count": -1}, "at least 1, not -1"),
    ("click", {"mode": "sythetic"}, "no input mode 'sythetic'"),
]


@pytest.mark.parametrize("what, options, message", MEANS_NOTHING)
def test_an_argument_that_means_nothing_is_refused_and_nothing_sent(session, field, what, options,
                                                                    message):
    """``click(button="rihgt")`` was a left click, and so was ``click(count=0)``."""
    for click in (lambda: getattr(field, what)(**options),
                  lambda: getattr(Mouse(session, "win"), what)(5, 5, **options)):
        with pytest.raises(InvalidArgumentError, match=re.escape(message)) as excinfo:
            click()
        assert isinstance(excinfo.value, ValueError)
    assert not session.calls


def test_an_application_has_no_other_input_mode_than_the_two(session):
    session.transport = SimpleNamespace(on=lambda *subscription: None)
    with pytest.raises(InvalidArgumentError, match="no input mode 'sythetic'"):
        Application(session).set_input_mode("sythetic")
    assert not session.calls


@pytest.mark.parametrize("given, sent", [
    ("Shift", ["Shift"]), ("Ctrl+Shift", ["Ctrl", "Shift"]), (["ctrl", "ALT"], ["Ctrl", "Alt"]),
    (("Control",), ["Ctrl"]), (["Ctrl+Shift", "Meta"], ["Ctrl", "Shift", "Meta"]), (None, []),
    ("", []),
])
def test_modifiers_are_named_as_a_list_or_as_one_text(session, field, given, sent):
    """``modifiers="Shift"`` was taken for five keys of one letter, and none of them was held."""
    field.click(modifiers=given)
    Mouse(session, "win").click(5, 5, modifiers=given)
    assert [params["modifiers"] for _, params in session.inputs()] == [sent, sent]


def test_every_call_checks_its_own_arguments(session, field):
    mouse, keyboard = Mouse(session, "win"), Keyboard(session, "win")
    for call in (lambda: mouse.down("rihgt"), lambda: mouse.up("rihgt"),
                 lambda: mouse.move(1, 1, mode="fast"), lambda: mouse.wheel(1, 1, mode="fast"),
                 lambda: mouse.drag((0, 0), (1, 1), mode="fast"),
                 lambda: keyboard.press("A", count=0), lambda: keyboard.press("A", mode="fast"),
                 lambda: keyboard.type("A", mode="fast"), lambda: keyboard.down("A", mode="fast"),
                 lambda: field.press("A", count=0), lambda: field.type("A", mode="fast"),
                 lambda: field.hover(mode="fast"), lambda: field.right_click(modifiers="Hyper")):
        with pytest.raises(InvalidArgumentError):
            call()
    for call in (lambda: mouse.click("5", 5), lambda: mouse.move(None, 5),
                 lambda: mouse.drag(5, (1, 1)), lambda: mouse.drag((0, 0), (1, 1, 1)),
                 lambda: mouse.drag((0, 0), (1, 1), steps="3"),
                 lambda: mouse.wheel(1, 1, dy="3"), lambda: mouse.click(5, 5, count="2"),
                 lambda: mouse.click(5, 5, count=True), lambda: keyboard.press(9),
                 lambda: keyboard.type(None), lambda: keyboard.down(None),
                 lambda: keyboard.up(9), lambda: field.click(position=5),
                 lambda: field.click(position="55"), lambda: field.wheel(dy=0.5),
                 lambda: field.press(None), lambda: field.type(9), lambda: field.fill(None),
                 lambda: field.fill(["a"]), lambda: field.spin("2"), lambda: field.spin(True),
                 lambda: field.drag_to("QLabel"), lambda: field.drag_to(field, steps=None)):
        with pytest.raises(TypeError):
            call()
    assert not session.calls
    assert not session.holds_input, "what was refused is not held down"
