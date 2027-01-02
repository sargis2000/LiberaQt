// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QVariantMap>

#include <functional>

namespace liberaqt {

class CommandError;
class ObjectRegistry;

// Synthesises input events.
//
// Two delivery strategies, chosen per session or per command:
//
//   Native (the default) -- events are queued through QWindowSystemInterface, the same seam a
//     platform plugin pushes real input through. Qt then does everything it does for a real user:
//     hit-testing to find the receiver, hover and enter/leave tracking, the implicit mouse grab
//     between press and release, double-click detection, popup dismissal, focus changes, and
//     blocking input to a window a modal dialog has disabled. Widgets see spontaneous() events.
//
//   Synthetic -- events aimed at one widget. None of the above happens; the widget's handler is
//     simply called. Retained because it still reaches a target that is scrolled out of view or
//     covered, which a real click cannot.
//
// Everything here only *queues*, in both: the event loop delivers it on its next pass. Callers must
// therefore be asynchronous commands that resolve a turn later -- see the note in compat.h.
class InputSynth
{
public:
    enum class Mode { Native, Synthetic };

    // Session default, settable over the wire with session.set_options({"input_mode": ...}).
    // An individual command overrides it with a "mode" parameter.
    static Mode mode();
    static void setMode(Mode mode);
    static bool parseMode(const QString &name, Mode *out);

    // The mode a command should run in: its own "mode" parameter if present, else the session
    // default. Throws invalid_params on a name that is neither delivery mode.
    static Mode modeOf(const QVariantMap &params);

    // One native press-and-release (with the leading move) at a point inside `widget`. This is
    // the building block the composite user actions are made of -- clicking a tab, walking a
    // menu open, picking an entry in a combo popup. Queued like everything native, so the click
    // has not happened yet when this returns.
    static void clickNative(QWidget *widget, const QPoint &point,
                            Qt::MouseButton button = Qt::LeftButton);

    // A native right-click plus the QContextMenuEvent the platform sends after one -- without
    // it a synthesised right-click selects and nothing more. What context-menu walking starts
    // with.
    static void contextClickNative(QWidget *widget, const QPoint &point);

    static QVariantMap click(ObjectRegistry &registry, const QVariantMap &params);
    static QVariantMap hover(ObjectRegistry &registry, const QVariantMap &params);
    static QVariantMap key(ObjectRegistry &registry, const QVariantMap &params);

    // Types a text, and calls `typed` once all of it has been queued, or `failed` when the window
    // closed before that. Both may come later: with a delay, one character follows another.
    //
    // The text is aimed at one object, and goes on where the keys in it lead: after a Tab, into the
    // next field. With `follow`, so does a command: it is the continuation of the one before, and
    // goes where the focus is by now instead of back to its object.
    static void typeText(ObjectRegistry &registry, const QVariantMap &params,
                         std::function<void(const QVariantMap &)> typed,
                         std::function<void(const CommandError &)> failed);

    // Writes the text of a field at once. Refused where a user could not have entered it: in what
    // is no field, or read-only, or disabled, and when the field does not take this text.
    static QVariantMap setText(ObjectRegistry &registry, const QVariantMap &params);

    // Held keys and buttons, for shortcuts and modifier-dependent behaviour. Unlike key(), these
    // do not pair a press with a release, so the caller is responsible for letting go again.
    static QVariantMap press(ObjectRegistry &registry, const QVariantMap &params);
    static QVariantMap release(ObjectRegistry &registry, const QVariantMap &params);

    static QVariantMap wheel(ObjectRegistry &registry, const QVariantMap &params);

    // Whether a button of the agent's mouse is down, as far as the application can know.
    static bool isPressing();

    // Lets go of every key and button input.press left down, drops nothing that is being dragged,
    // and types no further. Called when the driver disconnects, or asks for it between two tests: a
    // test that dies mid-drag must not leave the application with a button down or Shift held for
    // whatever comes next.
    static void releaseHeld();

    // Press on the source, move across in steps, release on the target, and then call `dropped`.
    // The intermediate moves matter: many widgets only begin a drag once the pointer has travelled
    // far enough.
    static void drag(ObjectRegistry &registry, const QVariantMap &params,
                     std::function<void(const QVariantMap &)> dropped);

    // TODO(m2): IME composition
};

} // namespace liberaqt
