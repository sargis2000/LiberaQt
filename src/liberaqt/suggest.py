# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Turn a live object tree into selectors a user can paste into a test.

The hard part is not generating candidate selectors, it is knowing whether one actually
identifies the object you meant. That question is only answerable by the selector engine itself:
type matching walks the metaobject inheritance chain, so a custom ``MyButton : QPushButton``
makes ``QPushButton`` match two objects even though the tree dump shows one of each class.
Guessing client-side would confidently report "unique" and be wrong.

So candidate *generation* lives here as pure functions, and candidate *verification* is delegated
to a resolver callable. The CLI passes one backed by the agent; tests pass a fake.

An object with nothing distinctive about it is looked for again beneath its nearest ancestor that
has a unique selector of its own, and numbered only as a last resort, inside that ancestor when
there is one. A position counted across a whole window changes whenever anything before it does
(Qt Assistant's Index field was ``QLineEdit:nth(0)`` of five); ``QDockWidget#IndexWindow
QLineEdit`` survives everything outside that dock.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .protocol import Cmd
from .selectors import parse

if TYPE_CHECKING:
    from .session import Session

#: Longer strings make unwieldy selectors and are usually dynamic anyway. A longer caption is
#: offered by its start instead, ``[text^='...']``.
MAX_TEXT = 40

#: The shortest start of a long caption worth offering: a shorter one matches too much.
MIN_PREFIX = 12

#: The widest the selector column grows before a longer selector pushes its row out of line.
MAX_WIDTH = 72

#: An objectName that can be written after '#'. Anything else needs the quoted attribute form.
_BARE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")

#: Qt's own internal children (qt_scrollarea_viewport, qt_menubar, ...). Real, but never what a
#: test author is looking for, and they bury the handful of objects that are. What is inside one
#: is kept: a scroll area's viewport holds the application's own widgets.
INTERNAL_PREFIX = "qt_"

#: Internal parts that hold nothing but more of Qt's own parts, left out with everything inside.
#: Every scroll area keeps its two scroll bars in these: 20 of the 113 rows inspect printed for
#: Qt Assistant were those scroll bars, numbered across the whole window.
INTERNAL_CONTAINERS = frozenset({"qt_scrollarea_hcontainer", "qt_scrollarea_vcontainer"})

#: Qt's private classes, which it builds inside public widgets: a line edit's clear button, a tool
#: bar's separators, a combo box's popup. The application neither creates nor can name one, so
#: each is left out with everything inside it.
QT_PRIVATE_CLASSES = frozenset({
    "QLineEditIconButton", "QToolBarSeparator", "QToolBarExtension", "QMenuBarExtension",
    "QComboBoxPrivateContainer", "QComboBoxListView", "QDockWidgetTitleButton",
    "QTableCornerButton",
})

#: Parts Qt builds inside composite widgets. They have no objectName and the application never
#: gets the chance to give them one, so they are excluded from "you should name these" advice.
QT_INTERNAL_CLASSES = frozenset({
    "QScrollBar", "QHeaderView", "QWidget", "QFrame", "QScrollArea", "QAbstractScrollArea",
    "QViewport", "QMenu", "QMenuBar",
}) | QT_PRIVATE_CLASSES

#: Widgets whose text is a value the user enters or picks, not a caption: it changes as soon as a
#: test types into one or picks another entry, so it cannot find the widget again. An agent
#: marks every subclass of these (``"input": true``); the list stands in for one that predates it.
INPUT_CLASSES = frozenset({
    "QLineEdit", "QTextEdit", "QPlainTextEdit", "QTextBrowser", "QAbstractSpinBox", "QSpinBox",
    "QDoubleSpinBox", "QDateTimeEdit", "QDateEdit", "QTimeEdit", "QComboBox", "QFontComboBox",
    "QKeySequenceEdit",
})

#: Properties that can tell an object apart when its name and caption do not, most telling first.
#: Each is a ``Q_PROPERTY`` of every widget that has one, so any agent evaluates it.
DESCRIPTIVE_KEYS = ("placeholderText", "accessibleName", "toolTip")


def resolver_for(session: Session, root_handle: str) -> Callable[[str], list[str]]:
    """A resolver backed by a live agent, scoped to ``root_handle``.

    Answers come from the same engine the tests will use, which is the point: uniqueness cannot
    be inferred from a tree dump when type matching follows the inheritance chain.

    Args:
        session: Live session to ask.
        root_handle: Object to search beneath, normally a window.

    Returns:
        A callable mapping a selector string to the handles it matches.
    """
    def resolve(selector: str) -> list[str]:
        result = session.call(
            Cmd.FIND,
            {"selector": parse(selector).to_json(), "root": root_handle, "limit": 0},
        )
        return result.get("handles", [])

    return resolve


def walk(node: dict[str, Any] | None, depth: int = 0) -> Iterator[tuple[int, dict[str, Any]]]:
    """Depth-first walk of an ``object.tree`` dump, mirroring the engine's own ordering.

    Args:
        node: The tree, or a subtree. ``None`` yields nothing.
        depth: Depth of ``node`` itself, used for the recursion.

    Yields:
        ``(depth, node)`` for every object, parents before children.
    """
    if not node:
        return
    yield depth, node
    for child in node.get("children") or []:
        yield from walk(child, depth + 1)


def quote(value: str) -> str:
    """Quote a string for use inside a selector attribute test.

    Args:
        value: Raw text, which may contain quotes or backslashes.

    Returns:
        The value single-quoted, with backslashes and quotes escaped.
    """
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def is_internal(node: dict[str, Any]) -> bool:
    """Whether a node is one of Qt's own internal parts.

    Args:
        node: A node from an ``object.tree`` dump.

    Returns:
        True for objects named ``qt_*`` and for Qt's private classes, neither of which the
        application created.
    """
    return ((node.get("objectName") or "").startswith(INTERNAL_PREFIX)
            or node.get("class") in QT_PRIVATE_CLASSES)


def _hides_contents(node: dict[str, Any]) -> bool:
    """Whether everything inside an internal node is Qt's own too."""
    return (node.get("objectName") in INTERNAL_CONTAINERS
            or node.get("class") in QT_PRIVATE_CLASSES)


def is_input(node: dict[str, Any]) -> bool:
    """Whether a node's text is a value the user enters or picks, rather than a caption.

    Args:
        node: A node from an ``object.tree`` dump.

    Returns:
        What the agent says (``"input"``), or, from an agent that does not say, whether the class
        is one of Qt's input widgets.
    """
    if "input" in node:
        return bool(node["input"])
    return node.get("class") in INPUT_CLASSES


def _one_line(value: str) -> str:
    """A value collapsed as the engine collapses it before comparing, or empty if it spans lines.

    A caption on several lines is a paragraph, and a tool tip on several lines is a description or
    a template the application fills in: a label in Qt Designer's property editor has "Object:"
    and "Class:" on two lines of its tool tip until something is selected, and the selector built
    from it found nothing as soon as a form was open.
    """
    value = value or ""
    if "\n" in value or "\r" in value:
        return ""
    return " ".join(value.split())


def _plain(value: str) -> str:
    """Text a selector can carry and a reader can read: short, on one line, not rich text."""
    value = _one_line(value)
    if not value or len(value) > MAX_TEXT or value.startswith("<"):
        return ""
    return value


def _prefix(value: str) -> str:
    """The start of a caption too long to quote whole, cut at a word boundary."""
    value = _one_line(value)
    if len(value) <= MAX_TEXT or value.startswith("<"):
        return ""
    cut = value[:MAX_TEXT]
    if " " in cut:
        cut = cut[:cut.rfind(" ")]
    return cut if len(cut) >= MIN_PREFIX else ""


def _may_change(value: str) -> bool:
    """Whether a caption looks like something the application fills in as it runs.

    A digit is the tell: a count, a size, a version, a date. Qt Assistant's search results say
    "0 - 0 of 0 Hits" until the first search, and a selector built from that finds nothing after
    it. An objectName is never judged this way: ``label_2`` is a name Designer gave and keeps.
    """
    return any(ch.isdigit() for ch in value)


def _tiers(node: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """``(what identifies it, selector)`` pairs that last, then those that may change."""
    cls = node.get("class") or "*"
    name = (node.get("objectName") or "").strip()

    stable: list[tuple[str, str]] = []
    if name:
        # `#name` is the readable form, but it only lexes while the name is a bare identifier.
        # Applications set names like "comment/context view", so anything else has to go through
        # the quoted attribute form instead.
        stable.append(("objectName", f"{cls}#{name}" if _BARE_NAME.fullmatch(name)
                       else f"{cls}[objectName={quote(name)}]"))
    caption = "" if is_input(node) else (node.get("text") or "")
    text = _plain(caption)
    found = []
    if text:
        found.append(("text", f"{cls}[text={quote(text)}]", text))
    for key in DESCRIPTIVE_KEYS:
        value = _plain(node.get(key) or "")
        if value and value != text:
            found.append((key, f"{cls}[{key}={quote(value)}]", value))
    prefix = _prefix(caption)
    if prefix:
        found.append(("text", f"{cls}[text^={quote(prefix)}]", prefix))

    volatile = [(by, selector) for by, selector, value in found if _may_change(value)]
    stable += [(by, selector) for by, selector, value in found if not _may_change(value)]
    stable.append(("type", cls))
    return stable, volatile


def candidates(node: dict[str, Any]) -> list[str]:
    """Selectors for this object, in the order they are tried.

    Mirrors the recorder's ranking in docs/ARCHITECTURE.md section 6: an objectName is stable
    across redesigns, visible text survives layout changes but not translation, and a bare type
    is a coin flip. An input's text is never used, because it is whatever was last typed into it:
    a test that finds a field by its text cannot find it again after filling it. A placeholder, an
    accessible name and a tool tip come after the caption, then the start of a caption too long to
    quote whole; text on several lines is not used at all. A caption with a digit in it comes after
    the bare type, because it is usually a count or a version the application changes as it runs.
    Position is deliberately absent -- it is only ever a fallback, and ``suggest()`` adds it once
    everything better has been ruled out.

    Args:
        node: A node from an ``object.tree`` dump.

    Returns:
        The selectors that last, ending with the bare type, then any that may change.
    """
    stable, volatile = _tiers(node)
    return [selector for _, selector in stable + volatile]


@dataclass
class Suggestion:
    """A selector for one object, and how well it pins it down."""

    node: dict[str, Any]
    depth: int
    selector: str
    matches: int
    positional: bool = False        # needed :nth(), i.e. nothing about the object is distinctive
    anchor: str = ""                # the ancestor's selector this one is scoped beneath, if any
    by: str = ""                    # what told it apart: objectName, text, toolTip, type...

    @property
    def unique(self) -> bool:
        """Whether the selector identifies this object and no other."""
        return self.matches == 1 and not self.positional

    @property
    def scoped(self) -> bool:
        """Whether the selector is only unique beneath one of the object's ancestors."""
        return bool(self.anchor)

    @property
    def hidden(self) -> bool:
        """Whether the object was hidden when it was inspected (a closed menu, a page not shown)."""
        return self.node.get("visible") is False

    @property
    def text(self) -> str:
        """The object's display text, trimmed. Empty when it has none."""
        return (self.node.get("text") or "").strip()

    @property
    def status(self) -> str:
        """A short verdict for the table: unique, positional or ambiguous, and whether hidden."""
        if self.unique:
            verdict = "unique"
        elif not self.matches:
            verdict = "not found: gone since the tree was read"
        elif self.positional:
            verdict = f"positional ({self.matches} of this type)"
        else:
            verdict = f"AMBIGUOUS ({self.matches} matches)"
        return f"{verdict}, hidden" if self.hidden else verdict


def _only(handles: list[str], handle: str | None) -> bool:
    return len(handles) == 1 and handles[0] == handle


def suggest(node: dict[str, Any], depth: int, resolve: Callable[[str], list[str]],
            anchor: str = "") -> Suggestion:
    """Pick the best selector for ``node``.

    Candidates are tried best-first and the first that resolves to exactly this object wins:
    those that last, across the tree and then beneath ``anchor`` -- the unique selector of the
    object's nearest ancestor that has one -- and only then a caption that may change as the
    application runs, in the same two places. When none is unique the object is numbered among
    its type inside that ancestor before it is ever numbered across the whole tree.

    Args:
        node: The object to describe, from an ``object.tree`` dump.
        depth: Its depth in the tree, carried into the result for display.
        resolve: Maps a selector to the handles it matches, in engine order.
        anchor: A selector resolving to exactly one ancestor of ``node``, or empty for none.

    Returns:
        The best candidate and how it fared: unique, positional, or ambiguous.
    """
    handle = node.get("handle")
    answers: dict[str, list[str]] = {}

    def ask(selector: str) -> list[str]:
        if selector not in answers:
            answers[selector] = resolve(selector)
        return answers[selector]

    stable, volatile = _tiers(node)
    bare = stable[-1][1]
    for tier in (stable, volatile):
        for by, selector in tier:
            if _only(ask(selector), handle):
                return Suggestion(node, depth, selector, 1, by=by)
        if anchor:
            for by, selector in tier:
                scoped = f"{anchor} {selector}"
                if _only(ask(scoped), handle):
                    return Suggestion(node, depth, scoped, 1, anchor=anchor, by=by)

    # Nothing distinctive: a position among its type, inside the ancestor when there is one,
    # which nothing outside the ancestor can change. The engine's own ordering, so the index means
    # the same thing on the next run.
    if anchor:
        handles = ask(f"{anchor} {bare}")
        if handle in handles:
            return Suggestion(node, depth, f"{anchor} {bare}:nth({handles.index(handle)})",
                              len(handles), positional=True, anchor=anchor, by="position")
    handles = ask(bare)
    if handle in handles:
        return Suggestion(node, depth, f"{bare}:nth({handles.index(handle)})", len(handles),
                          positional=True, by="position")
    return Suggestion(node, depth, bare, len(handles), positional=True, by="position")


class Inspection(list[Suggestion]):
    """The suggestions for one tree, in tree order, and what was left out of them.

    A list of ``Suggestion``, so it filters and indexes like one. ``print()`` it, or look at it in a
    REPL, for the table ``liberaqt inspect`` shows.

    Args:
        suggestions: The suggestions, in tree order.
        internal: How many of Qt's own internal parts were left out.
        skipped: Nodes left out with everything inside them, because they are inspected on their
            own: a dialog that is a child of the window inspected.
    """

    def __init__(self, suggestions: Iterable[Suggestion] = (), internal: int = 0,
                 skipped: Iterable[dict[str, Any]] = ()):
        super().__init__(suggestions)
        self.internal = internal
        self.skipped: list[dict[str, Any]] = list(skipped)

    def table(self) -> str:
        """The table of selectors, text and status.

        Returns:
            The table, or a line saying nothing was found.
        """
        return format_table(self)

    def summary(self) -> str:
        """How many objects are addressable, and how, with advice where it helps.

        Returns:
            One or more lines of text.
        """
        return summarize(self)

    def __str__(self) -> str:
        return f"{self.table()}\n\n{self.summary()}"

    def __repr__(self) -> str:
        return str(self)


def suggest_all(tree: dict[str, Any] | None, resolve: Callable[[str], list[str]],
                include_internal: bool = False, skip_root: bool = True,
                skip: Collection[str] = ()) -> Inspection:
    """Suggest a selector for every object in the tree.

    The root is skipped by default. Searches are rooted *at* the window, so the window can never
    appear among its own descendants -- it would always report zero matches. Windows are reached
    with ``app.window(title=...)``, not a locator.

    Every answer from ``resolve`` is kept for the rest of the walk, because a large application
    asks the same question over and over: every object of a class asks about its bare type.

    Args:
        tree: An ``object.tree`` dump. ``None`` yields nothing.
        resolve: Maps a selector to the handles it matches.
        include_internal: Keep Qt's own parts, such as ``qt_scrollarea_viewport``, the scroll bars
            of a scroll area and a line edit's clear button, which are normally noise.
        skip_root: Leave the root out, for the reason above.
        skip: Handles of objects to leave out with everything inside them: windows that are
            children of this one and are inspected on their own.

    Returns:
        One suggestion per object shown, in tree order, and a count of what was left out.
    """
    answers: dict[str, list[str]] = {}

    def cached(selector: str) -> list[str]:
        if selector not in answers:
            answers[selector] = resolve(selector)
        return answers[selector]

    result = Inspection()

    def visit(node: dict[str, Any], depth: int, anchor: str) -> None:
        if depth and node.get("handle") in skip:
            result.skipped.append(node)
            return
        internal = not include_internal and is_internal(node)
        if internal and _hides_contents(node):
            result.internal += sum(1 for _ in walk(node))
            return
        if internal:
            result.internal += 1
        elif depth or not skip_root:
            item = suggest(node, depth, cached, anchor)
            result.append(item)
            # Only a selector that is unique on its own anchors what is inside: one that is itself
            # scoped would make every selector beneath it longer by a step.
            if item.unique and not item.scoped:
                anchor = item.selector
        for child in node.get("children") or []:
            visit(child, depth + 1, anchor)

    if tree:
        visit(tree, 0, "")
    return result


def inspect_tree(session: Session, root_handle: str, depth: int = -1,
                 include_internal: bool = False, skip: Collection[str] | None = None) -> Inspection:
    """Suggest a selector for everything beneath one object, each checked against the agent.

    Args:
        session: Live session to ask.
        root_handle: The object to inspect beneath, normally a window. Every suggestion is a
            selector for a locator searching beneath it.
        depth: How many levels to descend; ``-1`` for all of them.
        include_internal: Keep Qt's own internal parts.
        skip: Handles of objects to leave out with everything inside them. By default every other
            open window: a dialog is a child of the window that opened it, and its objects
            counted among the main window's made every position there depend on the dialog.

    Returns:
        The suggestions, in tree order.
    """
    if skip is None:
        skip = {entry["handle"] for entry in session.call(Cmd.WINDOW_LIST) or []} - {root_handle}
    tree = session.call(Cmd.TREE, {"root": root_handle, "depth": depth, "visual_only": True})
    return suggest_all(tree, resolver_for(session, root_handle),
                       include_internal=include_internal, skip=skip)


def format_table(suggestions: list[Suggestion], width: int | None = None) -> str:
    """Render suggestions as a scannable, paste-ready table.

    Args:
        suggestions: What to show, in the order given.
        width: Column width for the selector, before the text and status columns. By default it
            fits the longest selector, up to ``MAX_WIDTH``.

    Returns:
        The table, or a line saying nothing was found.
    """
    if not suggestions:
        return "no objects found"
    if width is None:
        width = max(len("SELECTOR"), min(max(len(s.selector) for s in suggestions), MAX_WIDTH))

    lines = [f"{'SELECTOR'.ljust(width)}  {'TEXT'.ljust(20)}  STATUS"]
    for item in suggestions:
        text = item.text
        if len(text) > 20:
            text = text[:17] + "..."
        lines.append(f"{item.selector.ljust(width)}  {text.ljust(20)}  {item.status}")
    return "\n".join(lines)


def summarize(suggestions: list[Suggestion]) -> str:
    """A count, plus advice only where advice would actually help.

    Args:
        suggestions: What was inspected; an ``Inspection`` also says what it left out.

    Returns:
        One or more lines of text.
    """
    total = len(suggestions)
    unique = [s for s in suggestions if s.unique]
    by_name = sum(1 for s in unique if s.by == "objectName")
    by_text = sum(1 for s in unique if s.by == "text")
    by_other = sum(1 for s in unique if s.by in DESCRIPTIVE_KEYS)
    by_type = sum(1 for s in unique if s.by == "type")
    scoped = sum(1 for s in unique if s.scoped)
    positional = sum(1 for s in suggestions if s.positional)
    hidden = sum(1 for s in suggestions if s.hidden)

    first = (f"{total} object{'' if total == 1 else 's'}: {len(unique)} uniquely addressable "
             f"({by_name} by objectName, {by_text} by text")
    if by_other:
        first += f", {by_other} by a placeholder, accessible name or tool tip"
    if by_type:
        first += f", {by_type} by type"
    first += ")"
    if positional:
        first += f", {positional} only by position"
    lines = [first]
    if scoped:
        lines.append(f"{scoped} of the unique ones {_is(scoped)} unique only beneath an "
                     "ancestor, which the selector names first.")
    if hidden:
        lines.append(f"{hidden} {_is(hidden)} hidden right now (a closed menu, a tool bar that is "
                     "off, a page not shown). A hidden object resolves, but a click reaches it "
                     "only once it is shown.")

    internal = getattr(suggestions, "internal", 0)
    if internal:
        lines.append(f"{internal} of Qt's own internal parts {_is(internal)} not listed (scroll "
                     "bars, a line edit's clear button, a combo box's popup); --all, or "
                     "include_internal=True, lists them.")
    for node in getattr(suggestions, "skipped", ()):
        text = (node.get("text") or "").strip()
        lines.append(f"{node.get('class')}{f' {text!r}' if text else ''} inside it is a window "
                     "of its own, so it is not in this table: inspect it on its own.")

    # Only widgets the application itself created are worth naming. Qt builds scrollbars, headers
    # and viewports inside composite widgets, and telling someone to name those is bad advice.
    # An input's text is what was typed into it, so it tells nothing apart either.
    nameable = [s for s in suggestions
                if not s.unique and not (s.text and not is_input(s.node))
                and s.node.get("class") not in QT_INTERNAL_CLASSES]
    if nameable:
        lines.append(
            f"{len(nameable)} can be told apart only by position. If any is one of your own "
            "widgets, give it an objectName in the application -- it is the only selector that "
            "survives a redesign. The others are Qt's internals and are usually reached through "
            "their parent instead."
        )
    return "\n".join(lines)


def _is(count: int) -> str:
    return "is" if count == 1 else "are"


#: Words YAML reads as something other than a string when they are left unquoted.
_YAML_WORDS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null", "none"})


def _slug(value: str) -> str:
    """A lower_snake_case key from a name, a caption or a class name."""
    value = value.split("::")[-1]
    if re.fullmatch(r"Q[A-Z]\w*", value):
        value = value[1:]                     # QDockWidget -> dock_widget
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value)
    value = re.sub(r"[^0-9A-Za-z]+", "_", value).strip("_").lower()
    return "_".join(value.split("_")[:5])


def _yaml_key(key: str) -> str:
    return f'"{key}"' if key in _YAML_WORDS or key[:1].isdigit() else key


def _yaml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _entry_key(item: Suggestion) -> str:
    """A key from what identifies the object, never from a value someone typed into it."""
    node = item.node
    sources = [node.get("objectName")]
    if item.by in DESCRIPTIVE_KEYS:
        sources.append(node.get(item.by))
    if not is_input(node):
        sources.append(item.text)
    sources.append(node.get("class"))
    for source in sources:
        slug = _slug(source or "")
        if slug:
            return slug
    return "object"


def object_map(sections: Iterable[tuple[str, list[Suggestion]]], source: str = "") -> str:
    """An object map skeleton, as YAML, from what each window's inspection found.

    One mapping per window, one entry per object that has a unique selector. An object
    addressable only by position is written as a comment instead: those are the first entries
    to break, and are better named in the application or scoped by hand.

    Args:
        sections: ``(window title, suggestions)`` for each window, in order.
        source: What was inspected, for the header comment.

    Returns:
        YAML text that ``ObjectMap.load()`` reads.
    """
    lines = [
        f"# Written by `liberaqt inspect`{f' from {source}' if source else ''}. Every entry",
        "# resolved to exactly one object in the window it is listed under when this was written;",
        "# rename the keys to what they mean in your tests. Objects only addressable by position",
        "# are left as comments: give those widgets an objectName, or scope them by hand.",
    ]
    used_sections: set[str] = set()
    for title, suggestions in sections:
        title = " ".join((title or "").split())
        section = _unique_key(_slug(title) or "window", used_sections)
        # A section whose every entry is a comment would load as `section: None`, an entry whose
        # selector is None; an empty mapping loads as nothing at all.
        empty = not any(item.unique for item in suggestions)
        lines.append("")
        lines.append(f"{_yaml_key(section)}:{' {}' if empty else ''}"
                     f"{f'   # {title}' if title else ''}")
        used: set[str] = set()
        keys: dict[str, str] = {}
        for item in suggestions:
            if item.unique:
                # Named after the ancestor it is scoped beneath, which is always listed before it:
                # Qt Assistant has five line edits, and `index_window_line_edit` says which.
                own = _entry_key(item)
                if item.scoped and item.anchor in keys:
                    own = f"{keys[item.anchor]}_{own}"
                key = keys[item.selector] = _unique_key(own, used)
                lines.append(f"  {_yaml_key(key)}: {_yaml_string(item.selector)}")
            else:
                lines.append(f"  # {item.selector}    ({item.status})")
    return "\n".join(lines) + "\n"


def _unique_key(key: str, used: set[str]) -> str:
    candidate, n = key, 2
    while candidate in used:
        candidate, n = f"{key}_{n}", n + 1
    used.add(candidate)
    return candidate
