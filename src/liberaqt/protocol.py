# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Protocol constants and payload helpers. Mirrors docs/PROTOCOL.md."""

from __future__ import annotations

from typing import Any

PROTOCOL_VERSION = 1

DEFAULT_TIMEOUT = 5.0        # seconds, per action
STARTUP_TIMEOUT = 30.0       # seconds, launch -> agent connected
POLL_INTERVAL = 0.05         # seconds, retry granularity


class Cmd:
    """Command names. Keep in sync with the agent's dispatcher table."""

    # session
    PING = "session.ping"
    INFO = "session.info"
    QUIT = "session.quit"
    SET_OPTIONS = "session.set_options"

    # discovery
    FIND = "object.find"
    TREE = "object.tree"
    OBJ_INFO = "object.info"
    EXISTS = "object.exists"
    ANCESTOR = "object.ancestor"
    WINDOW_LIST = "window.list"

    # properties / invocation
    GET_PROPERTY = "object.get_property"
    SET_PROPERTY = "object.set_property"
    LIST_PROPERTIES = "object.list_properties"
    LIST_METHODS = "object.list_methods"
    ACCESSIBLE = "object.accessible"
    CALL_NATIVE = "object.call_native"
    INVOKE = "object.invoke"
    QUICK_EVALUATE = "quick.evaluate"

    # input
    CLICK = "input.click"
    PRESS = "input.press"
    RELEASE = "input.release"
    HOVER = "input.hover"
    DRAG = "input.drag"
    WHEEL = "input.wheel"
    KEY = "input.key"
    TYPE_TEXT = "input.type_text"
    SET_TEXT = "input.set_text"

    # widgets / models
    ITEM_RECT = "widget.item_rect"
    HEADER_RECT = "widget.header_rect"
    MODEL_DATA = "widget.model_data"
    SELECT_ITEM = "widget.select_item"
    MENU_TRIGGER = "widget.menu_trigger"
    CONTEXT_MENU = "widget.context_menu"
    TAB_SELECT = "widget.tab_select"
    ENTRIES = "widget.entries"
    MENU_ENTRIES = "widget.menu_entries"
    CONTEXT_MENU_ENTRIES = "widget.context_menu_entries"
    LINKS = "widget.links"

    # desktop: what the application hands to a browser or viewer outside itself
    DESKTOP_CAPTURE_URLS = "desktop.capture_urls"
    DESKTOP_OPENED_URLS = "desktop.opened_urls"
    DESKTOP_RELEASE_URLS = "desktop.release_urls"

    # quick
    QUICK_FIND_BY_ID = "quick.find_by_id"
    QUICK_LIST_VIEW_ITEM = "quick.list_view_item"
    QUICK_WAIT_ANIMATIONS = "quick.wait_animations"

    # visual
    GRAB = "screen.grab"
    HIGHLIGHT = "object.highlight"

    # sync
    WAIT_IDLE = "sync.wait_idle"
    WAIT_SIGNAL = "sync.wait_signal"

    # recorder
    RECORD_START = "record.start"
    RECORD_STOP = "record.stop"


class Event:
    """Events the agent pushes without being asked.

    Unlike commands these arrive unsolicited, so the transport demultiplexes them away from request
    replies and hands them to callbacks registered with ``Application.on()``.
    """

    WINDOW_OPENED = "window.opened"
    WINDOW_CLOSED = "window.closed"
    APP_ABOUT_TO_QUIT = "app.about_to_quit"
    RECORD_ACTION = "record.action"


#: The events that an agent sends. The remaining one waits for the recorder.
EVENTS = frozenset({Event.WINDOW_OPENED, Event.WINDOW_CLOSED, Event.APP_ABOUT_TO_QUIT})


# ---------------------------------------------------------------- QVariant <-> JSON

def decode_value(value: Any) -> Any:
    """Convert an agent-encoded value into a plain Python value.

    The agent encodes non-primitive QVariants as tagged dicts so that round-tripping is explicit
    rather than silently lossy. See PROTOCOL.md section 3.
    """
    if isinstance(value, dict):
        if "__enum" in value:
            return value["value"]
        if "__opaque" in value:
            return OpaqueValue(value["__opaque"], value.get("repr", ""))
        return {k: decode_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode_value(v) for v in value]
    return value


def check_state(info: dict[str, Any]) -> str | None:
    """How something that can be ticked stands, by what ``object.info`` says of it.

    Args:
        info: The reply to ``object.info``.

    Returns:
        ``"checked"``, ``"unchecked"``, or ``"partially checked"`` for a box that shows a dash,
        which is neither. ``None`` for something that cannot be ticked.
    """
    if info.get("checked") is None:
        return None
    if info.get("partially_checked"):
        return "partially checked"
    return "checked" if info["checked"] else "unchecked"


class OpaqueValue:
    """A QVariant type with no JSON representation (QFont, QPixmap, ...)."""

    __slots__ = ("type_name", "repr_")

    def __init__(self, type_name: str, repr_: str = ""):
        self.type_name: str = type_name
        self.repr_: str = repr_

    def __repr__(self) -> str:
        return f"<{self.type_name} {self.repr_}>"

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, OpaqueValue)
            and other.type_name == self.type_name
            and other.repr_ == self.repr_
        )
