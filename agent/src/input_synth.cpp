// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "input_synth.h"

#include "compat.h"
#include "dispatcher.h"
#include "object_registry.h"
#include "widget_backend.h"

#ifdef LIBERAQT_HAVE_QUICK
#  include "quick_backend.h"
#endif

#include <QAbstractScrollArea>
#include <QApplication>
#include <QContextMenuEvent>
#include <QEnterEvent>
#include <QGuiApplication>
#include <QKeyEvent>
#include <QKeySequence>
#include <QMouseEvent>
#include <QPoint>
#include <QPointer>
#include <QStringList>
#include <QStyleHints>
#include <QTimer>
#include <QWheelEvent>
#include <QWidget>
#include <QWindow>

namespace liberaqt {

namespace {

InputSynth::Mode g_mode = InputSynth::Mode::Native;

Qt::MouseButton parseButton(const QString &name)
{
    if (name == QLatin1String("right"))
        return Qt::RightButton;
    if (name == QLatin1String("middle"))
        return Qt::MiddleButton;
    return Qt::LeftButton;
}

Qt::KeyboardModifiers parseModifiers(const QVariantList &names)
{
    Qt::KeyboardModifiers mods = Qt::NoModifier;
    for (const QVariant &raw : names) {
        const QString name = raw.toString().toLower();
        if (name == QLatin1String("ctrl") || name == QLatin1String("control"))
            mods |= Qt::ControlModifier;
        else if (name == QLatin1String("shift"))
            mods |= Qt::ShiftModifier;
        else if (name == QLatin1String("alt"))
            mods |= Qt::AltModifier;
        else if (name == QLatin1String("meta"))
            mods |= Qt::MetaModifier;
    }
    return mods;
}

InputSynth::Mode modeFor(const QVariantMap &params)
{
    const QString name = params.value(QStringLiteral("mode")).toString();
    InputSynth::Mode mode = InputSynth::mode();
    if (!name.isEmpty() && !InputSynth::parseMode(name, &mode)) {
        throw CommandError(ErrorCode::InvalidParams,
                           QStringLiteral("unknown input mode '%1'; expected 'native' or "
                                          "'synthetic'").arg(name));
    }
    if (mode == InputSynth::Mode::Native && !compat::hasPlatformInput()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("this Qt %1 lacks a private function that native input "
                                          "goes through; use mode 'synthetic'")
                               .arg(QString::fromLatin1(qVersion())));
    }
    return mode;
}

// A point to aim at, in every coordinate system the two delivery paths need.
struct Target
{
    QWidget *widget = nullptr; // what the caller named
    QPoint point;              // the interaction point, in that widget's coordinates
    QPoint global;             // the same point on the screen
    QWindow *window = nullptr; // the platform window it belongs to, if the widget is mapped
};

// What the agent's keyboard and mouse are holding between commands: input.press of a modifier
// key or a mouse button, until its input.release. A real device reports this in every event, and
// Qt reads it from each event rather than remembering it, so an event sent without it says the key
// is up -- keyboard.down("Shift") followed by press("Left") moved the caret instead of selecting.
// The pointer position is held for the same reason: a button goes down where the pointer is.
struct Held
{
    Qt::KeyboardModifiers modifiers = Qt::NoModifier;
    Qt::MouseButtons buttons = Qt::NoButton;
    QPointer<QWindow> keyWindow;   // where the held keys were pressed
    QPointer<QWindow> window;      // where the native pointer last was
    QPoint global;
};

Held &held()
{
    static Held state;
    return state;
}

// The time stamped on every native mouse event.
//
// Two presses of one button at one spot within the double-click interval are a double click to Qt,
// which goes by their stamps, and a test's calls come milliseconds apart. So the second of two
// click()s arrived as a double click: it opened the folder it was only to select, and a row just
// ticked could not be unticked. A command's first press is therefore stamped as if the user had let
// the interval run out before it. Nothing waits; the stamps run ahead of the time that has passed,
// and never go back.
//
// Two presses still make a double click where that was asked for: within one click command, and by
// a mouse.down() that follows another. They follow each other within a millisecond, and since 6.9
// Qt takes two presses with the same stamp for two clicks, so no two get the same.
struct MouseClock
{
    qint64 ahead = 0;
    qint64 lastPress = 0;
    bool byHand = false; // the last press was a mouse.down()

    qint64 now() const { return compat::inputTime() + ahead; }
};

MouseClock &mouseClock()
{
    static MouseClock clock;
    return clock;
}

// To be called before a command's first press.
void beginPress(bool byHand = false)
{
    MouseClock &clock = mouseClock();
    if (!byHand || !clock.byHand) {
        const qint64 due = clock.lastPress
                           + QGuiApplication::styleHints()->mouseDoubleClickInterval();
        clock.ahead += qMax<qint64>(0, due - clock.now());
    }
    clock.byHand = byHand;
}

void postMouse(QWindow *window, const QPoint &global, Qt::MouseButtons buttons,
               Qt::MouseButton button, QEvent::Type type, Qt::KeyboardModifiers mods)
{
    MouseClock &clock = mouseClock();
    if (type == QEvent::MouseButtonPress) {
        clock.ahead += qMax<qint64>(0, clock.lastPress + 1 - clock.now());
        clock.lastPress = clock.now();
    }
    compat::postMouse(window, ulong(clock.now()), QPointF(window->mapFromGlobal(global)),
                      QPointF(global), buttons, button, type, mods);
}

Qt::KeyboardModifier modifierOf(int key)
{
    switch (key) {
    case Qt::Key_Shift: return Qt::ShiftModifier;
    case Qt::Key_Control: return Qt::ControlModifier;
    case Qt::Key_Alt: return Qt::AltModifier;
    case Qt::Key_Meta: return Qt::MetaModifier;
    default: return Qt::NoModifier;
    }
}

Target locate(QWidget *widget, QPoint point)
{
    Target target;
    target.widget = widget;
    target.point = point;
    target.global = widget->mapToGlobal(point);
    target.window = widget->window()->windowHandle();
    return target;
}

QWidget *targetWidget(ObjectRegistry &registry, const QVariantMap &params, QPoint *point)
{
    QObject *object = registry.resolve(params.value(QStringLiteral("handle")).toString());
    auto *widget = qobject_cast<QWidget *>(object);
    if (!widget) {
        const QString cls = QString::fromUtf8(object->metaObject()->className());
        throw CommandError(ErrorCode::Unsupported,
                           object->inherits("QQuickItem") || object->inherits("QQuickWindow")
                               ? QStringLiteral("%1 is Qt Quick, and mouse input at Qt Quick is "
                                                "not supported yet")
                                     .arg(cls)
                               : QStringLiteral("%1 is not a widget, so it cannot take mouse "
                                                "input")
                                     .arg(cls));
    }
    const QVariant pos = params.value(QStringLiteral("pos"));
    const QString part = params.value(QStringLiteral("part")).toString();
    if (!part.isEmpty() && (!pos.isValid() || pos.isNull())) {
        // A named sub-part -- a spin box arrow -- located through the widget's style.
        if (!WidgetBackend::partPoint(widget, part, point)) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("%1 has no clickable part '%2'")
                                   .arg(QString::fromUtf8(widget->metaObject()->className()),
                                        part));
        }
    } else if (!WidgetBackend::interactionPointFor(
                   widget, params.value(QStringLiteral("handle")).toString(), registry, pos,
                   point)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("cannot compute an interaction point"));
    }
    return widget;
}

// Native input enters through a platform window, so a widget whose window has not been created
// yet cannot receive any. Saying so beats queuing events into nothing and reporting success.
const Target &requireWindow(const Target &target)
{
    if (!target.window) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 has no platform window yet, so it cannot receive "
                                          "input; is it shown?")
                               .arg(QString::fromUtf8(target.widget->metaObject()->className())));
    }
    return target;
}

// A real click on a window that is not in front activates it, and the platform does that before
// the press arrives. Injected input has to do the same or the application stays permanently "in
// the background" however hard the test clicks: QApplication::activeWindow() stays null, and
// window-context shortcuts -- which is nearly all of them -- quietly match nothing.
//
// Not past a modal dialog, though. A user cannot bring the window behind one to the front either;
// left inactive, the event is dropped by Qt's own modal check, which is the right answer.
//
// `widget` is null for a target that has none -- a Qt Quick item or window -- and the modal
// check is then made between windows: a window opened from the modal one is not behind it.
void ensureActive(QWidget *widget, QWindow *window)
{
    if (window->isActive() || window->type() == Qt::Popup || window->type() == Qt::ToolTip)
        return;
    if (widget) {
        if (QWidget *modal = QApplication::activeModalWidget()) {
            if (modal != widget->window() && !modal->isAncestorOf(widget))
                return;
        }
    } else if (QWindow *modal = QGuiApplication::modalWindow()) {
        bool insideModal = false;
        for (const QWindow *w = window; w && !insideModal; w = w->transientParent())
            insideModal = (w == modal);
        if (!insideModal)
            return;
    }
    compat::postWindowActivated(window);
}

void nativeMouse(const Target &target, QEvent::Type type, Qt::MouseButtons buttons,
                 Qt::MouseButton button, Qt::KeyboardModifiers mods)
{
    Held &state = held();
    // A move reports the buttons that are down: that is what makes it a drag and not a hover.
    if (type == QEvent::MouseMove)
        buttons |= state.buttons;
    postMouse(target.window, target.global, buttons, button, type, mods | state.modifiers);
    state.window = target.window;
    state.global = target.global;
}

// The pointer arriving in the target's window. A real pointer crosses a boundary to get
// anywhere, and the platform reports that crossing separately from the move.
//
// Popups need a second, direct delivery. QMenu::mousePressEvent begins
// `if (!d->hasReceievedEnter) return;`, and that flag is only set by QMenu::enterEvent -- but
// QWidgetWindow::handleEnterLeaveEvent deliberately *discards* platform enter events for the
// active popup, on the grounds that it will fake its own from the following mouse move. For
// injected input it never does, so the first press on a freshly opened menu is swallowed
// without a trace and only a second click works. Sending the QEnterEvent straight at the widget
// sets the flag the way the real pointer would have.
void enterWindow(const Target &target)
{
    compat::postEnter(target.window, QPointF(target.window->mapFromGlobal(target.global)),
                      QPointF(target.global));

    QWidget *top = target.widget->window();
    if (top->windowType() != Qt::Popup)
        return;
    const QPointF local(target.point);
    const QPointF inWindow(target.widget->mapTo(top, target.point));
    QEnterEvent enter(local, inWindow, QPointF(target.global));
    QApplication::sendEvent(target.widget, &enter);
}

// The widget Qt would hand a mouse event to at this point. childAt() walks the widget hierarchy
// itself, unlike QApplication::widgetAt(), which asks the window system and so answers nothing
// when another application's window happens to be in front.
QWidget *widgetUnder(const Target &target)
{
    QWidget *top = target.widget->window();
    QWidget *hit = top->childAt(top->mapFromGlobal(target.global));
    return hit ? hit : top;
}

// The QContextMenuEvent that follows a right-click, for the synthetic path only.
//
// Native input needs none: QWidgetWindow::handleMouseEvent generates the context-menu event
// itself from a right button delivered through it, exactly as it does for the platform's own
// input. Posting one as well opens the menu *twice* -- and the second menu outlives whatever
// the first one did, which reads as "the click activated nothing and left a menu on screen".
// Synthetic delivery goes straight at the widget and never passes through QWidgetWindow, so
// there it really is missing and a right-click would otherwise just select.
//
// Posted rather than sent, because showing a context menu runs a nested event loop.
void postContextMenuEvent(const Target &target, Qt::KeyboardModifiers mods)
{
    QWidget *receiver = widgetUnder(target);
    QApplication::postEvent(receiver,
                            new QContextMenuEvent(QContextMenuEvent::Mouse,
                                                  receiver->mapFromGlobal(target.global),
                                                  target.global, mods));
}

// Where a mouse event has to be delivered on the synthetic path, and the point in that widget's
// coordinates. A QAbstractScrollArea does not handle mouse events itself: Qt routes them through
// the viewport, and an item view's press handling hangs off that. An event sent to the frame is
// silently ignored -- the call reports success and nothing happens, which is worse than an error.
// The native path needs none of this, because Qt does the same routing for us.
QWidget *mouseReceiver(QWidget *widget, QPoint *point)
{
    if (auto *area = qobject_cast<QAbstractScrollArea *>(widget)) {
        QWidget *viewport = area->viewport();
        *point = viewport->mapFrom(widget, *point);
        return viewport;
    }
    return widget;
}

void parseChord(const QString &spec, int *keyCode, Qt::KeyboardModifiers *mods)
{
    // A modifier on its own -- keyboard.down("Shift") -- is a key in its own right. Qt 6 parses
    // "Shift" to Key_Shift, but Qt 5.15 answers Key_unknown: measured in Assistant 5.15 and
    // Libero, a held Shift was delivered as key 0x1ffffff with no modifier, so nothing was held
    // and the arrows that followed moved the caret instead of selecting. Named here, so both
    // versions agree.
    static const struct
    {
        const char *name;
        int key;
    } lone[] = {{"shift", Qt::Key_Shift}, {"ctrl", Qt::Key_Control}, {"control", Qt::Key_Control},
                {"alt", Qt::Key_Alt}, {"meta", Qt::Key_Meta}};
    const QString name = spec.trimmed().toLower();
    for (const auto &entry : lone) {
        if (name == QLatin1String(entry.name)) {
            *keyCode = entry.key;
            *mods = Qt::NoModifier;
            return;
        }
    }

    const QKeySequence sequence(spec);
    if (sequence.isEmpty()) {
        throw CommandError(ErrorCode::InvalidParams,
                           QStringLiteral("cannot parse key sequence '%1'").arg(spec));
    }
    compat::firstChord(sequence, keyCode, mods);
    // QKeySequence answers a name it does not know with Key_unknown rather than an error, and
    // posting that "pressed" nothing while reporting success.
    if (*keyCode == Qt::Key_unknown) {
        throw CommandError(ErrorCode::InvalidParams,
                           QStringLiteral("'%1' names no key this Qt knows").arg(spec));
    }
}

// Where a keystroke goes: the window native keys are posted to, and what inside it receives a
// synthetic one -- a widget, or for a Qt Quick target, an item.
struct KeyTarget
{
    // The widget that receives synthetic keys, and through whose window native ones arrive.
    QWidget *widget = nullptr;
    // For a Qt Quick target, the item synthetic keys are delivered to, and on up its parents
    // (QuickBackend::sendKey). Native keys go to the window, which hands them to its active focus
    // item -- the same one, once the window is active.
    QObject *item = nullptr;
    // Where native keys are posted. With neither a widget nor an item -- a bare QWindow -- it
    // takes synthetic keys too.
    QWindow *window = nullptr;
};

// Delivers a synthetic key event to the target.
void sendKey(const KeyTarget &target, QKeyEvent *event)
{
#ifdef LIBERAQT_HAVE_QUICK
    if (target.item) {
        QuickBackend::sendKey(target.item, event);
        return;
    }
#endif
    QApplication::sendEvent(target.widget ? static_cast<QObject *>(target.widget) : target.window,
                            event);
}

QString windowLabel(const QString &title, const QObject *window)
{
    return title.isEmpty() ? QString::fromUtf8(window->metaObject()->className()) : title;
}

// A top-level window no widget stands behind -- a Qt Quick window, say -- and that is on screen.
bool isBareWindow(QWindow *window)
{
    return window->isVisible() && window->handle() && !QWidget::find(window->winId());
}

KeyTarget widgetKeyTarget(QWidget *top)
{
    KeyTarget target;
    // focusWidget() is the window's own focus, tracked whether or not the window is active.
    target.widget = top->focusWidget() ? top->focusWidget() : top;
    return target;
}

// A target that is not a widget: a Qt Quick item or window, or another kind of QWindow.
KeyTarget bareKeyTarget(QObject *object)
{
    KeyTarget target;
#ifdef LIBERAQT_HAVE_QUICK
    if (QuickBackend::prepareKeys(object, &target.window, &target.item))
        return target;
#else
    if (object->inherits("QQuickItem")) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is a Qt Quick item, and this agent was built "
                                          "without Qt Quick support")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }
#endif
    auto *window = qobject_cast<QWindow *>(object);
    if (!window) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is neither a widget, a Qt Quick item nor a window, "
                                          "so it cannot receive keys")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }
    if (!window->isVisible() || !window->handle()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 is not on screen, so it cannot receive keys")
                               .arg(QString::fromUtf8(window->metaObject()->className())));
    }
    target.window = window;
    return target;
}

// The top-level a keystroke belongs to when the caller named nothing, in the order Qt itself
// consults: an open popup grabs the keyboard, then a modal dialog, then the active window.
//
// Deliberately not QApplication::focusWidget(). That is null whenever the application is not the
// foreground one -- which is the normal state of an application being driven by a test, and
// especially of one of several -- so keying off it makes every keystroke fail with "nothing is
// focused" for a reason that has nothing to do with the application.
//
// QApplication knows only widget windows, so with a Qt Quick window in front activeWindow() is
// null: the keys went to the one widget window instead (measured on qmleasing: the shell's spin
// box read "9" after keys meant for its Quick window).
KeyTarget implicitKeyTarget()
{
    if (QWidget *popup = QApplication::activePopupWidget())
        return widgetKeyTarget(popup);
    if (QWidget *modal = QApplication::activeModalWidget())
        return widgetKeyTarget(modal);
    if (QWidget *active = QApplication::activeWindow())
        return widgetKeyTarget(active);
    if (QWindow *focus = QGuiApplication::focusWindow()) {
        if (isBareWindow(focus))
            return bareKeyTarget(focus);
    }

    QWidget *onlyWidget = nullptr;
    QWindow *onlyWindow = nullptr;
    QStringList candidates;
    for (QWidget *top : QApplication::topLevelWidgets()) {
        if (!top->isVisible() || !top->windowHandle())
            continue;
        onlyWidget = top;
        candidates << windowLabel(top->windowTitle(), top);
    }
    for (QWindow *window : QGuiApplication::topLevelWindows()) {
        if (!isBareWindow(window))
            continue;
        onlyWindow = window;
        candidates << windowLabel(window->title(), window);
    }
    if (candidates.size() == 1)
        return onlyWidget ? widgetKeyTarget(onlyWidget) : bareKeyTarget(onlyWindow);
    throw CommandError(ErrorCode::NotActionable,
                       candidates.isEmpty()
                           ? QStringLiteral("the application has no window to type into")
                           : QStringLiteral("no window is active, and there are %1 to choose "
                                            "from: %2. Name a widget, or activate a window first.")
                                 .arg(candidates.size())
                                 .arg(candidates.join(QLatin1String(", "))));
}

// A named target that does not already hold focus is focused first, or the text lands wherever
// the user last clicked. A widget that declines focus is left alone -- a user could not type into
// it either, and the keys go to whatever the window really has focused.
KeyTarget namedWidgetKeyTarget(QWidget *named)
{
    if (!named->hasFocus() && named->focusPolicy() != Qt::NoFocus)
        named->setFocus(Qt::MouseFocusReason);
    // A widget that cannot take focus will not receive what follows: native keys go to the
    // window and Qt routes them to whatever does have focus. Typing at a QStatusBar therefore
    // edited an unrelated field and reported success. Refuse instead of succeeding somewhere
    // else. A window is exempt -- aiming at one is precisely how Window.keyboard.* is meant to
    // work.
    if (!named->isWindow() && !named->hasFocus() && !named->focusProxy()
        && named->focusPolicy() == Qt::NoFocus) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 cannot take keyboard focus, so it would not "
                                          "receive this input; aim at the editable widget "
                                          "itself, or at the window")
                               .arg(QString::fromUtf8(named->metaObject()->className())));
    }
    KeyTarget target;
    // A window passes its keys to its focus widget. Native delivery gets that from Qt, which
    // routes a key arriving at the platform window; a synthetic event sent to the window stops
    // there, so Window.keyboard in synthetic mode typed into nothing at all.
    target.widget = named->isWindow() && named->focusWidget() ? named->focusWidget() : named;
    return target;
}

KeyTarget keyTarget(ObjectRegistry &registry, const QVariantMap &params)
{
    // Only "no handle" means "wherever the keys would go". resolveOrNull answered nullptr for a
    // handle that had died as well, so typing through a Window whose dialog had closed went to
    // the main window's focused field and reported success (measured: Assistant's Bookmarks
    // filter read "zz" after keyboard.type("zz") through its closed About box).
    QObject *object = registry.resolveRoot(params.value(QStringLiteral("handle")).toString());
    KeyTarget target;
    if (!object) {
        target = implicitKeyTarget();
    } else if (auto *named = qobject_cast<QWidget *>(object)) {
        target = namedWidgetKeyTarget(named);
    } else {
        // Anything else named keeps the keys too. Falling back to the active window, as this
        // once did, typed what was aimed at a Qt Quick item into the widget shell beside it and
        // reported success (measured on qmleasing: type("9") at its QQuickText turned the
        // shell's spin box from 500 into 9500).
        target = bareKeyTarget(object);
    }
    if (!target.widget)
        return target;   // not a widget target, so it already has its window

    target.window = target.widget->window()->windowHandle();
    if (!target.window) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the target's window is not mapped yet"));
    }
    return target;
}

struct ModifierKey
{
    Qt::KeyboardModifier flag;
    int key;
};

// Order matters only in that the release mirrors the press, as a hand does.
const ModifierKey ModifierKeys[] = {
    {Qt::ControlModifier, Qt::Key_Control},
    {Qt::AltModifier, Qt::Key_Alt},
    {Qt::ShiftModifier, Qt::Key_Shift},
    {Qt::MetaModifier, Qt::Key_Meta},
};
const int ModifierKeyCount = int(sizeof(ModifierKeys) / sizeof(ModifierKeys[0]));

// What a key enters, which a keyboard sends along with the key. Widgets insert the text and never
// look at the key, so without it press("a") at a line edit typed nothing and reported success.
//
// Only what every keyboard layout agrees on: Shift with a letter is its capital, but Shift with a
// digit is another character on each, so that has none. Ctrl, Alt and Meta make a key a command.
QString textOf(int keyCode, Qt::KeyboardModifiers mods)
{
    if (mods & (Qt::ControlModifier | Qt::AltModifier | Qt::MetaModifier))
        return QString();
    const bool shift = mods.testFlag(Qt::ShiftModifier);
    if (keyCode == Qt::Key_Tab && !shift)
        return QStringLiteral("\t");
    if (keyCode < Qt::Key_Space || keyCode > Qt::Key_ydiaeresis)
        return QString();
    const QChar ch(keyCode);
    if (ch.isLetter())
        return QString(shift ? ch.toUpper() : ch.toLower());
    return shift && keyCode != Qt::Key_Space ? QString() : QString(ch);
}

// One chord, pressed the way a hand presses it: modifiers down, key down, key up, modifiers up.
// Applications do watch the modifier keys themselves -- they swap cursors, switch rubber-band
// modes and underline menu accelerators -- so delivering only the final combination skips
// everything a user would have triggered on the way to it.
void nativeChord(QWindow *window, int keyCode, Qt::KeyboardModifiers mods)
{
    const Qt::KeyboardModifiers base = held().modifiers;   // already down, from input.press
    const QString text = textOf(keyCode, mods | base);
    Qt::KeyboardModifiers down = base;
    for (const ModifierKey &modifier : ModifierKeys) {
        if (mods.testFlag(modifier.flag) && !base.testFlag(modifier.flag)) {
            down |= modifier.flag;
            compat::postKey(window, QEvent::KeyPress, modifier.key, down, QString());
        }
    }
    compat::postKey(window, QEvent::KeyPress, keyCode, mods | base, text);
    compat::postKey(window, QEvent::KeyRelease, keyCode, mods | base, text);
    for (int i = ModifierKeyCount - 1; i >= 0; --i) {
        const ModifierKey &modifier = ModifierKeys[i];
        if (mods.testFlag(modifier.flag) && !base.testFlag(modifier.flag)) {
            down &= ~modifier.flag;
            compat::postKey(window, QEvent::KeyRelease, modifier.key, down, QString());
        }
    }
}

// A keystroke carries a key code as well as its text, and widgets read whichever they need: a
// QLineEdit inserts event->text(), while shortcuts, item-view type-ahead and every keyPressEvent
// override switch on event->key(). Sending text with key 0 types into line edits and is invisible
// to all the rest. Qt::Key values coincide with upper-case ASCII across the printable range.
int keyForChar(QChar ch)
{
    switch (ch.unicode()) {
    case '\n':
    case '\r':
        return Qt::Key_Return;
    case '\t':
        return Qt::Key_Tab;
    case '\b':
        return Qt::Key_Backspace;
    default:
        return ch.toUpper().unicode();
    }
}

} // namespace

InputSynth::Mode InputSynth::mode()
{
    return g_mode;
}

void InputSynth::setMode(Mode mode)
{
    g_mode = mode;
}

bool InputSynth::parseMode(const QString &name, Mode *out)
{
    if (name == QLatin1String("native")) {
        *out = Mode::Native;
        return true;
    }
    if (name == QLatin1String("synthetic")) {
        *out = Mode::Synthetic;
        return true;
    }
    return false;
}

InputSynth::Mode InputSynth::modeOf(const QVariantMap &params)
{
    return modeFor(params);
}

void InputSynth::clickNative(QWidget *widget, const QPoint &point, Qt::MouseButton button)
{
    const Target target = requireWindow(locate(widget, point));
    ensureActive(widget, target.window);
    enterWindow(target);
    nativeMouse(target, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, Qt::NoModifier);
    beginPress();
    nativeMouse(target, QEvent::MouseButtonPress, button, button, Qt::NoModifier);
    nativeMouse(target, QEvent::MouseButtonRelease, Qt::NoButton, button, Qt::NoModifier);
}

void InputSynth::contextClickNative(QWidget *widget, const QPoint &point)
{
    const Target target = requireWindow(locate(widget, point));
    ensureActive(widget, target.window);
    nativeMouse(target, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, Qt::NoModifier);
    beginPress();
    nativeMouse(target, QEvent::MouseButtonPress, Qt::RightButton, Qt::RightButton,
                Qt::NoModifier);
    nativeMouse(target, QEvent::MouseButtonRelease, Qt::NoButton, Qt::RightButton,
                Qt::NoModifier);
    // No QContextMenuEvent by hand: QWidgetWindow makes one from the right button above.
}

QVariantMap InputSynth::click(ObjectRegistry &registry, const QVariantMap &params)
{
    QPoint point;
    QWidget *widget = targetWidget(registry, params, &point);
    const Target target = locate(widget, point);

    const Qt::MouseButton button = parseButton(params.value(QStringLiteral("button")).toString());
    const Qt::KeyboardModifiers mods =
        parseModifiers(params.value(QStringLiteral("modifiers")).toList());
    const int count = qMax(1, params.value(QStringLiteral("count"), 1).toInt());

    if (modeFor(params) == Mode::Native) {
        requireWindow(target);
        ensureActive(widget, target.window);
        // Enter, then move, because real input always arrives that way. Hover highlighting,
        // tooltips and menu tracking all key off the pointer arriving before the button goes
        // down, and a widget that only reacts once entered ignores a click without it.
        enterWindow(target);
        nativeMouse(target, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, mods);
        beginPress();
        for (int i = 0; i < count; ++i) {
            nativeMouse(target, QEvent::MouseButtonPress, button, button, mods);
            nativeMouse(target, QEvent::MouseButtonRelease, Qt::NoButton, button, mods);
        }
        // No MouseButtonDblClick is queued for count == 2. Qt derives one itself from two presses
        // that arrive within the double-click interval, exactly as it does for a user; sending it
        // as well would deliver the second click twice.
    } else {
        QPoint local = point;
        QWidget *receiver = mouseReceiver(widget, &local);
        for (int i = 0; i < count; ++i) {
            const QEvent::Type pressType = (i == 1) ? QEvent::MouseButtonDblClick
                                                    : QEvent::MouseButtonPress;
            QMouseEvent press(pressType, local, target.global, button, button,
                              mods | held().modifiers);
            QApplication::sendEvent(receiver, &press);
            QMouseEvent release(QEvent::MouseButtonRelease, local, target.global, button,
                                Qt::NoButton, mods | held().modifiers);
            QApplication::sendEvent(receiver, &release);
        }
    }

    // Only the synthetic path needs one; see postContextMenuEvent.
    if (button == Qt::RightButton && modeFor(params) == Mode::Synthetic)
        postContextMenuEvent(target, mods);

    QVariantMap out;
    out.insert(QStringLiteral("pos"), QVariantList{point.x(), point.y()});
    return out;
}

QVariantMap InputSynth::hover(ObjectRegistry &registry, const QVariantMap &params)
{
    QPoint point;
    QWidget *widget = targetWidget(registry, params, &point);
    const Target target = locate(widget, point);

    if (modeFor(params) == Mode::Native) {
        requireWindow(target);
        nativeMouse(target, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, Qt::NoModifier);
    } else {
        QPoint local = point;
        QWidget *receiver = mouseReceiver(widget, &local);
        QMouseEvent move(QEvent::MouseMove, local, target.global,
                         Qt::NoButton, held().buttons, held().modifiers);
        QApplication::sendEvent(receiver, &move);
    }

    QVariantMap out;
    out.insert(QStringLiteral("pos"), QVariantList{point.x(), point.y()});
    return out;
}

QVariantMap InputSynth::key(ObjectRegistry &registry, const QVariantMap &params)
{
    int keyCode = 0;
    Qt::KeyboardModifiers mods;
    parseChord(params.value(QStringLiteral("key")).toString(), &keyCode, &mods);

    // TODO(m1): multi-chord sequences. This handles the single-chord case only.
    const KeyTarget target = keyTarget(registry, params);
    const int count = qMax(1, params.value(QStringLiteral("count"), 1).toInt());

    if (modeFor(params) == Mode::Native) {
        // Typing implies the application is the one in front; a window-context shortcut such as
        // Ctrl+F matches nothing at all while QApplication::activeWindow() is null.
        ensureActive(target.widget, target.window);
        for (int i = 0; i < count; ++i)
            nativeChord(target.window, keyCode, mods);
    } else {
        const Qt::KeyboardModifiers all = mods | held().modifiers;
        for (int i = 0; i < count; ++i) {
            QKeyEvent press(QEvent::KeyPress, keyCode, all, textOf(keyCode, all));
            sendKey(target, &press);
            QKeyEvent release(QEvent::KeyRelease, keyCode, all, textOf(keyCode, all));
            sendKey(target, &release);
        }
    }
    return {};
}

QVariantMap InputSynth::typeText(ObjectRegistry &registry, const QVariantMap &params)
{
    const KeyTarget target = keyTarget(registry, params);
    const QString text = params.value(QStringLiteral("text")).toString();

    if (modeFor(params) == Mode::Native) {
        ensureActive(target.widget, target.window);
        for (const QChar &ch : text) {
            // Shift for an upper-case letter, because that is the keystroke that produced it.
            const Qt::KeyboardModifiers mods =
                (ch.isUpper() ? Qt::ShiftModifier : Qt::KeyboardModifiers(Qt::NoModifier))
                | held().modifiers;
            compat::postKey(target.window, QEvent::KeyPress, keyForChar(ch), mods, QString(ch));
            compat::postKey(target.window, QEvent::KeyRelease, keyForChar(ch), mods, QString(ch));
        }
    } else {
        for (const QChar &ch : text) {
            QKeyEvent press(QEvent::KeyPress, 0, held().modifiers, QString(ch));
            sendKey(target, &press);
            QKeyEvent release(QEvent::KeyRelease, 0, held().modifiers, QString(ch));
            sendKey(target, &release);
        }
    }
    return {};
}

QVariantMap InputSynth::setText(ObjectRegistry &registry, const QVariantMap &params)
{
    QObject *object = registry.resolve(params.value(QStringLiteral("handle")).toString());
    const QString text = params.value(QStringLiteral("text")).toString();

    // Fast path used by Locator.fill(): set the property directly so the change signals fire once
    // rather than once per character. This is the one command that is deliberately *not* user
    // input -- it reaches fields a user could not, which is why read-only ones are refused here
    // rather than written to silently.
    const QVariant readOnly = object->property("readOnly");
    if (readOnly.isValid() && readOnly.toBool()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 is read-only; a user could not type into it")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }

    // Disabled, for the same reason as read-only. This command owns its own preconditions
    // because the generic actionability probe is wrong for it: the probe requires visibility,
    // and filling a field on a form page that is not currently shown is exactly what this is
    // for. Enabled and writable are the conditions that actually matter here.
    const QVariant enabled = object->property("enabled");
    if (enabled.isValid() && !enabled.toBool()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 is disabled; a user could not type into it")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }

    static const char *keys[] = {"text", "plainText", "currentText"};
    for (const char *key : keys) {
        if (object->property(key).isValid()) {
            if (object->setProperty(key, text))
                return {};
        }
    }
    throw CommandError(ErrorCode::Unsupported,
                       QStringLiteral("%1 has no writable text property")
                           .arg(QString::fromUtf8(object->metaObject()->className())));
}

namespace {

// press/release serve both halves of the API: Keyboard.down/up send "key", Mouse.down/up send
// "button". One command, because to the caller they are the same idea -- hold something down --
// and splitting them would mean two names for one concept on the wire.
QVariantMap pressOrRelease(ObjectRegistry &registry, const QVariantMap &params, bool down)
{
    const InputSynth::Mode mode = modeFor(params);
    const QVariant key = params.value(QStringLiteral("key"));
    if (key.isValid() && !key.toString().isEmpty()) {
        int keyCode = 0;
        Qt::KeyboardModifiers mods;
        parseChord(key.toString(), &keyCode, &mods);
        const KeyTarget target = keyTarget(registry, params);
        const QEvent::Type type = down ? QEvent::KeyPress : QEvent::KeyRelease;
        // A modifier key changes what every later event says is held: down on its press, up on
        // its release, which is also what the press and release themselves report.
        Held &state = held();
        const Qt::KeyboardModifier modifier = modifierOf(keyCode);
        if (modifier != Qt::NoModifier) {
            if (down)
                state.modifiers |= modifier;
            else
                state.modifiers &= ~Qt::KeyboardModifiers(modifier);
            state.keyWindow = target.window;
        }
        const Qt::KeyboardModifiers effective =
            (mods & ~Qt::KeyboardModifiers(modifier)) | state.modifiers;
        if (mode == InputSynth::Mode::Native) {
            if (down)
                ensureActive(target.widget, target.window);
            compat::postKey(target.window, type, keyCode, effective, textOf(keyCode, effective));
        } else {
            QKeyEvent event(type, keyCode, effective, textOf(keyCode, effective));
            sendKey(target, &event);
        }
        return {};
    }

    QPoint point;
    QWidget *widget = targetWidget(registry, params, &point);
    Target target = locate(widget, point);
    const Qt::MouseButton button = parseButton(params.value(QStringLiteral("button")).toString());
    const Qt::KeyboardModifiers mods =
        parseModifiers(params.value(QStringLiteral("modifiers")).toList());
    const QEvent::Type type = down ? QEvent::MouseButtonPress : QEvent::MouseButtonRelease;
    Held &held = ::liberaqt::held();

    // No position given -- Mouse.down() and up() send none -- means where the pointer already
    // is, as with a real button. It used to mean the window's centre, so move/down/move/up
    // pressed somewhere else entirely and never dragged.
    const QVariant pos = params.value(QStringLiteral("pos"));
    const bool placed = (pos.isValid() && !pos.isNull())
                        || !params.value(QStringLiteral("part")).toString().isEmpty();
    if (!placed && held.window && held.window == target.window) {
        target.global = held.global;
        target.point = widget->mapFromGlobal(held.global);
        point = target.point;
    }

    if (mode == InputSynth::Mode::Native) {
        requireWindow(target);
        if (down) {
            ensureActive(widget, target.window);
            nativeMouse(target, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, mods);
            beginPress(true);
        }
        if (down)
            held.buttons |= button;
        else
            held.buttons &= ~Qt::MouseButtons(button);
        nativeMouse(target, type, held.buttons, button, mods);
    } else {
        if (down)
            held.buttons |= button;
        else
            held.buttons &= ~Qt::MouseButtons(button);
        QPoint local = point;
        QWidget *receiver = mouseReceiver(widget, &local);
        QMouseEvent event(type, local, target.global, button, held.buttons,
                          mods | held.modifiers);
        QApplication::sendEvent(receiver, &event);
    }

    QVariantMap out;
    out.insert(QStringLiteral("pos"), QVariantList{point.x(), point.y()});
    return out;
}

} // namespace

QVariantMap InputSynth::press(ObjectRegistry &registry, const QVariantMap &params)
{
    return pressOrRelease(registry, params, true);
}

QVariantMap InputSynth::release(ObjectRegistry &registry, const QVariantMap &params)
{
    return pressOrRelease(registry, params, false);
}

QVariantMap InputSynth::wheel(ObjectRegistry &registry, const QVariantMap &params)
{
    QPoint point;
    QWidget *widget = targetWidget(registry, params, &point);

    // One "step" is a notch of a real wheel, which Qt defines as 120 eighths of a degree. Positive
    // dy scrolls down, matching how a caller thinks about it, so the angle delta is negated.
    const int dx = params.value(QStringLiteral("dx"), 0).toInt();
    const int dy = params.value(QStringLiteral("dy"), 0).toInt();
    const QPoint angle(dx * -120, dy * -120);
    const QPoint pixels(dx * -20, dy * -20);
    // Ctrl held with keyboard.down() and a wheel is a zoom in most applications.
    const Qt::KeyboardModifiers mods =
        parseModifiers(params.value(QStringLiteral("modifiers")).toList()) | held().modifiers;

    if (modeFor(params) == Mode::Native) {
        const Target target = requireWindow(locate(widget, point));
        compat::postWheel(target.window, QPointF(target.window->mapFromGlobal(target.global)),
                          QPointF(target.global), pixels, angle, mods);
    } else {
        // The viewport is the widget that actually scrolls; sending to the view itself is ignored
        // by QAbstractScrollArea.
        QWidget *receiver = widget;
        if (auto *area = qobject_cast<QAbstractScrollArea *>(widget)) {
            receiver = area->viewport();
            point = receiver->rect().center();
        }
        QWheelEvent event(QPointF(point), QPointF(receiver->mapToGlobal(point)), pixels, angle,
                          Qt::NoButton, mods, Qt::NoScrollPhase, false);
        QApplication::sendEvent(receiver, &event);
    }

    QVariantMap out;
    out.insert(QStringLiteral("pos"), QVariantList{point.x(), point.y()});
    return out;
}

QVariantMap InputSynth::drag(ObjectRegistry &registry, const QVariantMap &params)
{
    QPoint from;
    QWidget *source = targetWidget(registry, params, &from);

    // Two callers, two shapes: Locator.drag_to names another object, while Mouse.drag gives raw
    // coordinates inside the window it is bound to.
    QWidget *target = source;
    QPoint to;
    const QVariant toPos = params.value(QStringLiteral("to_pos"));
    if (toPos.isValid() && !toPos.isNull()) {
        const QVariantList xy = toPos.toList();
        to = QPoint(xy.value(0).toInt(), xy.value(1).toInt());
    } else {
        const QString toHandle = params.value(QStringLiteral("to_handle")).toString();
        if (toHandle.isEmpty()) {
            throw CommandError(ErrorCode::InvalidParams,
                               QStringLiteral("give either 'to_handle' or 'to_pos'"));
        }
        target = qobject_cast<QWidget *>(registry.resolve(toHandle));
        if (!target) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("the drop target is not a widget"));
        }
        if (!WidgetBackend::interactionPointFor(target, toHandle, registry, {}, &to)) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("cannot compute a point on the drop target"));
        }
        if (target == source) {
            // Both ends are in one view, and showing the second may have scrolled the first away
            // from the point worked out for it: a drag from row 3 of 72 to the last one picked up
            // row 54. So the first is shown again, and the second has to show along with it.
            targetWidget(registry, params, &from);
            if (!WidgetBackend::pointWithoutScrolling(target, toHandle, registry, &to)) {
                throw CommandError(ErrorCode::NotActionable,
                                   QStringLiteral("the two items do not fit in the view together, "
                                                  "so one cannot be dragged to the other"));
            }
        }
    }
    const QVariant fromPos = params.value(QStringLiteral("from_pos"));
    if (fromPos.isValid() && !fromPos.isNull()) {
        const QVariantList xy = fromPos.toList();
        from = QPoint(xy.value(0).toInt(), xy.value(1).toInt());
    }

    const int steps = qMax(1, params.value(QStringLiteral("steps"), 10).toInt());
    const QPoint globalFrom = source->mapToGlobal(from);
    const QPoint globalTo = target->mapToGlobal(to);

    if (modeFor(params) == Mode::Native) {
        const Target start = requireWindow(locate(source, from));
        QWindow *window = start.window;
        ensureActive(source, window);
        nativeMouse(start, QEvent::MouseMove, Qt::NoButton, Qt::NoButton, Qt::NoModifier);
        beginPress();
        nativeMouse(start, QEvent::MouseButtonPress, Qt::LeftButton, Qt::LeftButton,
                    Qt::NoModifier);
        // Every later event goes through the *source's* window even when the pointer travels over
        // another one. That is not a shortcut: Qt holds an implicit grab from press to release, so
        // this is where a real drag's events would go too.
        for (int i = 1; i <= steps; ++i) {
            const QPoint global = globalFrom + (globalTo - globalFrom) * i / steps;
            postMouse(window, global, Qt::LeftButton, Qt::NoButton, QEvent::MouseMove,
                      Qt::NoModifier);
        }
        postMouse(window, globalTo, Qt::NoButton, Qt::LeftButton, QEvent::MouseButtonRelease,
                  Qt::NoModifier);
    } else {
        QMouseEvent press(QEvent::MouseButtonPress, from, globalFrom,
                          Qt::LeftButton, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(source, &press);

        // Intermediate moves are what make this a drag rather than a teleport: widgets commonly
        // wait for QApplication::startDragDistance before they treat the gesture as one at all.
        for (int i = 1; i <= steps; ++i) {
            const QPoint global = globalFrom + (globalTo - globalFrom) * i / steps;
            QWidget *under = QApplication::widgetAt(global);
            QWidget *receiver = under ? under : source;
            const QPoint local = receiver->mapFromGlobal(global);
            QMouseEvent move(QEvent::MouseMove, local, global,
                             Qt::NoButton, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(receiver, &move);
        }

        QMouseEvent release(QEvent::MouseButtonRelease, to, globalTo,
                            Qt::LeftButton, Qt::NoButton, Qt::NoModifier);
        QApplication::sendEvent(target, &release);
    }

    QVariantMap out;
    out.insert(QStringLiteral("from"), QVariantList{globalFrom.x(), globalFrom.y()});
    out.insert(QStringLiteral("to"), QVariantList{globalTo.x(), globalTo.y()});
    return out;
}

void InputSynth::releaseHeld()
{
    Held &state = held();
    if (state.keyWindow) {
        for (int i = ModifierKeyCount - 1; i >= 0; --i) {
            const ModifierKey &modifier = ModifierKeys[i];
            if (state.modifiers.testFlag(modifier.flag)) {
                state.modifiers &= ~modifier.flag;
                compat::postKey(state.keyWindow, QEvent::KeyRelease, modifier.key,
                                state.modifiers, QString());
            }
        }
    }
    if (state.window) {
        for (Qt::MouseButton button : {Qt::LeftButton, Qt::RightButton, Qt::MiddleButton}) {
            if (state.buttons.testFlag(button)) {
                state.buttons &= ~Qt::MouseButtons(button);
                postMouse(state.window, state.global, state.buttons, button,
                          QEvent::MouseButtonRelease, state.modifiers);
            }
        }
    }
    state = Held{};
}

} // namespace liberaqt
