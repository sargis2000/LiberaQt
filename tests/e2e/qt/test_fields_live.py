"""Fields: what each one takes, what it reads, and where the next key goes.

A name and a password, a number, a date, a box of choices, a button. Nearly everything here once
let a test pass that should have failed. A password was typed into the name above it, a text was
written where nobody can type, and an empty field read "Your name".

They are Qt's own widgets, in ``fields.ui``, which Designer shows in its preview: no program of
Qt's asks for a password.
"""

from __future__ import annotations

import json

import pytest
from qt_ui import refusal

from liberaqt import (
    AmbiguousSelectorError,
    InvalidArgumentError,
    NotActionableError,
    UnsupportedOperationError,
    expect,
)
from liberaqt.protocol import Cmd

BOTH = pytest.mark.parametrize("mode", ["native", "synthetic"])


# ------------------------------------------------------------------ typing


@pytest.mark.parametrize("how", [
    lambda win, user: user.type("bob<Tab>hunter2"),
    lambda win, user: user.type("bob<Tab>hunter2", delay=0.01),
    lambda win, user: user.type("bob<Tab>hunter2", mode="synthetic"),
    lambda win, user: user.type("bob\thunter2"),
    lambda win, user: win.keyboard.type("bob<Tab>hunter2"),
    lambda win, user: win.locator("#password").type("hunter2<Shift+Tab>bob"),
], ids=["named", "slowly", "synthetic", "as a character", "at the window", "backwards"])
def test_typing_goes_on_in_the_field_a_tab_leads_to(fields, how):
    """The password was typed after the name, in the same field, where everybody reads it."""
    user, password = fields.locator("#user"), fields.locator("#password")
    user.click()
    how(fields, user)
    assert (user["text"], password["text"]) == ("bob", "hunter2")


@BOTH
def test_any_letter_is_a_key(fields, mode):
    """Only Latin ones were: another one was pressed, entered nothing, and nothing said so."""
    user = fields.locator("#user")
    user.click()
    for letter in "яա中€éß":
        user.press(letter, mode=mode)
    assert user["text"] == "яա中€éß"


@BOTH
def test_typing_at_a_read_only_field_is_refused(fields, mode):
    fixed = fields.locator("#fixed")
    why = refusal(lambda: fixed.type("abc", mode=mode, timeout=0))
    assert isinstance(why, NotActionableError) and "read-only" in str(why), repr(why)
    fixed.press("Ctrl+A", mode=mode)            # which a person can do there as well
    assert fixed["selectedText"] == "fixed"


def test_a_password_is_written_down_nowhere(fields):
    """A test that failed left it in liberaqt-trace/, which CI keeps for whoever looks."""
    user, password = fields.locator("#user"), fields.locator("#password")
    user.fill("bob")
    password.fill("hunter2")
    user.type("<Tab>hunter2")                   # and by way of a field that is none
    password.click()
    fields.keyboard.type("<Ctrl+A>hunter2")
    assert password["text"] == password.text == "hunter2"
    expect(password).to_have_text("hunter2")
    password["maxLength"] = 3
    why = refusal(lambda: password.fill("hunter2", timeout=0))
    assert "no more than 3 characters" in str(why)

    kept = json.dumps(fields._session.transport.history)
    assert '"bob"' in kept, "control: what is typed anywhere else is there to be read"
    for told in (kept, str(why), json.dumps(fields.tree()), str(fields.inspect())):
        assert "hunter2" not in told


# ------------------------------------------------------------------ writing


@pytest.mark.parametrize("name, text, why", [
    ("caption", "Saved", "QLabel 'caption' is not a field"),
    ("save", "Pay now", "QPushButton 'save' is not a field"),
    ("size", "Medium", "use select_option()"),
    ("brief", "abcdefgh", "no more than 5 characters, and the text has 8"),
    ("masked", "abcd", "input mask '99-99;_'"),
    ("fixed", "abc", "is read-only"),
    ("number", "11", "does not take '11'"),
    ("day", "tomorrow", "does not take 'tomorrow'"),
])
def test_fill_is_refused_where_nobody_could_type_it(fields, name, text, why):
    """It rewrote captions, cut texts short or dropped them, and reported success each time."""
    entry = fields.locator(f"#{name}")
    before = entry.text
    refused = refusal(lambda: entry.fill(text, timeout=0))
    assert isinstance(refused, NotActionableError) and why in str(refused), repr(refused)
    assert entry.text == before


@pytest.mark.parametrize("name, text, held", [
    ("brief", "abcde", "abcde"), ("masked", "1234", "12-34"), ("number", "7", 7),
    ("day", "2027-03-04", "2027-03-04")])
def test_fill_writes_whatever_the_field_takes(fields, name, text, held):
    """A number or a date is written in its own field, as a person would type it."""
    entry = fields.locator(f"#{name}")
    entry.fill(text)
    assert entry[{"number": "value", "day": "date"}.get(name, "text")] == held


def test_an_arrow_that_is_switched_off_is_not_clicked(fields):
    """The number stayed at its limit, and spin() reported success.

    With Qt 6.13 on Windows no arrow was clicked at all: the click went between the two.
    """
    number = fields.locator("#number")
    number.spin(1)
    assert number["value"] == 10
    why = refusal(lambda: number.spin(1, timeout=0))
    assert isinstance(why, NotActionableError) and "no further than '10'" in str(why), repr(why)
    number.spin(-2)
    assert number["value"] == 8


@pytest.mark.parametrize("name, setting, value", [
    ("number", "buttonSymbols", 2),     # QAbstractSpinBox::NoButtons
    ("day", "calendarPopup", True),     # one button, for the calendar
])
def test_a_field_that_shows_no_arrows_is_not_stepped_by_them(fields_designer, fields, name,
                                                             setting, value):
    """The click went into the text, or opened the calendar, and spin() reported success."""
    entry = fields.locator(f"#{name}")
    entry[setting] = value
    before, open_before = entry.text, fields_designer.windows
    for mode in ("native", "synthetic"):
        why = refusal(lambda how=mode: entry.spin(1, mode=how, timeout=0))
        assert isinstance(why, NotActionableError) and "shows no arrows" in str(why), repr(why)
    assert (entry.text, fields_designer.windows) == (before, open_before)
    entry.press("Up")                   # the keyboard steps it all the same
    assert entry.text != before


# ------------------------------------------------------------------ reading


@pytest.mark.parametrize("held", ["Tom & Jerry", "Tom  Jerry", " padded ", "a&b"])
def test_a_field_reads_exactly_what_it_holds(fields, held):
    """Its text was tidied up like a caption, so it passed for another one: "Tom Jerry"."""
    user = fields.locator("#user")
    user.fill(held)
    assert user.text == held
    expect(user).to_have_text(held)
    with pytest.raises(AssertionError):
        expect(user, timeout=0.2).to_have_text(" ".join(held.replace("&", "").split()))


def test_an_empty_field_reads_nothing(fields):
    """It read its placeholder, so a field nobody had filled in passed for one with a name."""
    user = fields.locator("#user")
    assert user.text == "" and user["placeholderText"] == "Your name"
    expect(user).to_have_text("")
    expect(user).not_.to_contain_text("name")
    assert fields.locator("QLineEdit[text='Your name']").count == 0
    assert fields.locator("QLineEdit[placeholderText='Your name']").resolve() == user.resolve()


def test_a_caption_reads_as_it_shows(fields):
    """``&&`` shows as one ampersand, and was taken out like the ``&`` before an accelerator."""
    save = fields.locator("#save")
    assert save.text == "Save & close" and fields.locator("#caption").text == "User & team"
    assert fields.locator("QPushButton[text='Save & close']").resolve() == save.resolve()
    assert fields.locator("#fruit").row(index=4).text == "Nuts & more"

    save["text"] = "Terms & Conditions"         # which shows as "Terms Conditions"
    expect(save).to_have_text("Terms Conditions")


# ------------------------------------------------------------------ names nobody has


def test_a_property_that_is_not_there_is_refused(fields):
    """Writing to it made it, so the next assertion read back what the test had misspelt."""
    number = fields.locator("#number")
    for name, value, why in (("valeu", 5, "has no property 'valeu'"),
                             ("text", "5", "can only be read"),
                             ("value", "many", "cannot take this value")):
        refused = refusal(lambda n=name, v=value: number.__setitem__(n, v))
        assert isinstance(refused, UnsupportedOperationError), repr(refused)
        assert why in str(refused)
    assert number["value"] == 9
    assert "'value'" in str(refusal(lambda: number["valeu"])), "it says what is close to that"
    assert "valeu" not in [known["name"] for known in number.properties()]


@pytest.mark.parametrize("wrong", [
    {"button": "midle"}, {"modifiers": ["Shfit"]}, {"mode": "nativ"}, {"count": 0}],
    ids=lambda wrong: next(iter(wrong)))
def test_a_word_the_agent_does_not_know_is_refused(fields, wrong):
    """Each made it a plain left click. The client asks first now, and is not alone in asking."""
    save = fields.locator("#save")
    with pytest.raises(InvalidArgumentError):
        fields._session.call(Cmd.CLICK, {"handle": save.resolve(), **wrong})
    assert not save.is_checked


@BOTH
def test_a_click_beside_the_widget_is_refused(fields, mode):
    """It was delivered to whatever is there, or to the widget as if that were in it."""
    save = fields.locator("#save")
    width, height = save.geometry[2:]
    for point in ((width + 3, 5), (5, height), (-1, 5)):
        why = refusal(lambda at=point: save.click(position=at, mode=mode, timeout=0))
        assert isinstance(why, NotActionableError) and "outside" in str(why), repr(why)
    assert not save.is_checked
    save.click(position=(width - 3, height - 3), mode=mode)
    assert save.is_checked


# ------------------------------------------------------------------ two of one name


def test_the_first_of_two_is_not_simply_taken(fields):
    """A locator refuses to guess. A tab, an option and a link were guessed: always the first."""
    tabs, size = fields.locator("#tabs"), fields.locator("#size")
    for choose, chosen in (
            (lambda: tabs.select_tab("Extra", timeout=0), lambda: tabs["currentIndex"]),
            (lambda: size.select_option("Large", timeout=0), lambda: size["currentIndex"])):
        why = refusal(choose)
        assert isinstance(why, AmbiguousSelectorError) and "at 1 and 2" in str(why), repr(why)
        assert chosen() == 0
    tabs.select_tab(index=2)
    size.select_option(index=2)
    assert tabs["currentIndex"] == size["currentIndex"] == 2


def test_two_links_of_one_text_are_told_apart(fields):
    page = fields.locator("#help")
    assert [(link.text, link.href) for link in page.links()] == [
        ("more", "#a"), ("more", "#b"), ("less", "#c")]
    why = refusal(lambda: page.click_link("more", timeout=0))
    assert isinstance(why, AmbiguousSelectorError), repr(why)
    assert "'#a'" in str(why) and "'#b'" in str(why)
    assert page["source"] == "", "the link it was refused for was followed"
    for wanted, followed in (({"href": "#b"}, "#b"), ({"text": "less"}, "#c")):
        page.click_link(**wanted)
        assert page["source"] == followed
