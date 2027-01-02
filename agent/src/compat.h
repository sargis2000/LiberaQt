// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
// Qt 5.15 / Qt 6.x compatibility shims.
//
// Rule: every #if QT_VERSION in the codebase lives in this file. Feature code stays readable.
#pragma once

#include <QtGlobal>
// QMetaProperty lives here; <QMetaObject> forwards to qobjectdefs.h, which only declares it.
#include <QtCore/qmetaobject.h>
#include <QCoreApplication>
#include <QEvent>
#include <QGuiApplication>
#include <QKeySequence>
#include <QMouseEvent>
#include <QPointer>
#if defined(Q_OS_LINUX)
#  include <QLibrary>
#endif
#include <QString>
#include <QVariant>
#include <QRegularExpression>
#include <QScreen>
#include <QWindow>

#include <algorithm>

// The private headers the agent uses. QWindowSystemInterface is the seam a platform plugin
// pushes real input through, so injecting here is the difference between "Qt behaved as if the
// user did it" and "a widget's handler was called directly". Isolated in this file by the same
// rule that isolates the version checks.
#include <private/qhighdpiscaling_p.h>
#include <qpa/qwindowsysteminterface.h>
#include <qpa/qwindowsysteminterface_p.h>

#if QT_VERSION >= QT_VERSION_CHECK(6, 0, 0)
#  include <QMetaType>
#  define LIBERAQT_QT6 1
#else
#  include <QApplication>
#  include <QWidget>
#  define LIBERAQT_QT6 0
#endif

namespace liberaqt::compat {

#if !LIBERAQT_QT6
// Closes every window as if the user had, and tells whether all of them went: what Qt 6 does
// before it quits.
inline bool closeWindows()
{
    QApplication::closeAllWindows();        // of widgets, and it stops at one that stays
    const QWidgetList widgets = QApplication::topLevelWidgets();
    for (const QWidget *widget : widgets) {
        if (widget->isVisible() && widget->windowType() != Qt::Desktop
            && !widget->testAttribute(Qt::WA_DontShowOnScreen))
            return false;
    }
    // Then those of Qt Quick. The list is read again each time, since closing one may delete others.
    for (;;) {
        const QWindowList windows = QGuiApplication::topLevelWindows();
        const auto open = std::find_if(windows.cbegin(), windows.cend(), [](const QWindow *window) {
            return window->isVisible() && !window->inherits("QWidgetWindow");
        });
        if (open == windows.cend())
            return true;
        const QPointer<QWindow> window(*open);
        if (!window->close() || (window && window->isVisible()))
            return false;
    }
}
#endif

// Asks the application to quit as a user does, by closing its windows, and tells whether it is
// going to: it stays when one of them does. Qt 6 does all that itself. QCoreApplication::quit()
// sends the same event there, but keeps the answer to itself. In Qt 5 it ends the event loop with
// every window open, so what an application does as its window closes was not done: Assistant kept
// no change of its layout, and Libero crashed over the synthesis that it had running.
inline bool quitApplication()
{
#if LIBERAQT_QT6
    QEvent quit(QEvent::Quit);
    QCoreApplication::sendEvent(QCoreApplication::instance(), &quit);
    return quit.isAccepted();
#else
    if (!closeWindows())
        return false;
    QCoreApplication::quit();
    return true;
#endif
}

inline int variantTypeId(const QVariant &v)
{
#if LIBERAQT_QT6
    return v.metaType().id();
#else
    return static_cast<int>(v.type());
#endif
}

inline QString variantTypeName(const QVariant &v)
{
#if LIBERAQT_QT6
    return QString::fromUtf8(v.metaType().name());
#else
    return QString::fromUtf8(v.typeName() ? v.typeName() : "");
#endif
}

inline bool isEnumeration(const QVariant &v)
{
#if LIBERAQT_QT6
    return v.metaType().flags().testFlag(QMetaType::IsEnumeration);
#else
    return QMetaType::typeFlags(v.userType()).testFlag(QMetaType::IsEnumeration);
#endif
}

inline int propertyTypeId(const QMetaProperty &property)
{
#if LIBERAQT_QT6
    return property.metaType().id();
#else
    return property.userType();
#endif
}

// Default-constructed QVariant of a given metatype id, used to hold an invoked method's
// return value before it is encoded.
inline QVariant variantOfType(int typeId)
{
#if LIBERAQT_QT6
    return QVariant(QMetaType(typeId), nullptr);
#else
    return QVariant(typeId, nullptr);
#endif
}

// Qt 6 removed the implicit QString -> QVariant metatype lookups used by invokeMethod helpers.
inline bool canConvert(const QVariant &v, int typeId)
{
#if LIBERAQT_QT6
    return v.canConvert(QMetaType(typeId));
#else
    return v.canConvert(typeId);
#endif
}

inline bool convert(QVariant &v, int typeId)
{
#if LIBERAQT_QT6
    return v.convert(QMetaType(typeId));
#else
    return v.convert(typeId);
#endif
}

// QMetaMethod::parameterTypeName() arrived in Qt 6. Qt 5 only offers the whole list at once,
// which allocates, so callers that need several should hoist parameterTypes() themselves.
inline QByteArray parameterTypeName(const QMetaMethod &method, int index)
{
#if LIBERAQT_QT6
    return method.parameterTypeName(index);
#else
    const QList<QByteArray> types = method.parameterTypes();
    return index >= 0 && index < types.size() ? types.at(index) : QByteArray();
#endif
}

// ---- key sequences -------------------------------------------------------------------------

// One chord of a key sequence, split into a key code and its modifiers. Qt 6 models a chord as
// QKeyCombination; Qt 5 packs both into one int.
inline void chordAt(const QKeySequence &sequence, int index, int *keyCode,
                    Qt::KeyboardModifiers *mods)
{
#if LIBERAQT_QT6
    const QKeyCombination combo = sequence[uint(index)];
    *keyCode = combo.key();
    *mods = combo.keyboardModifiers();
#else
    const int raw = sequence[uint(index)];                  // 0 where there is none
    *keyCode = raw & ~Qt::KeyboardModifierMask;
    *mods = Qt::KeyboardModifiers(raw & Qt::KeyboardModifierMask);
#endif
}

// Whether a text field takes a character beyond U+FFFF, two units of a QString, from a key event.
// Qt 5 looks at the first unit alone, which is no character, and drops the key.
inline constexpr bool keysCarryPairs()
{
    return LIBERAQT_QT6;
}

// ---- mouse events --------------------------------------------------------------------------

// Of a QMouseEvent, or of the QEnterEvent that a window is sent.
template <typename PointerEvent>
inline QPoint globalPosition(const PointerEvent *event)
{
#if LIBERAQT_QT6
    return event->globalPosition().toPoint();
#else
    return event->globalPos();
#endif
}

// For an event that is to be delivered once more.
inline QMouseEvent *copyOf(const QMouseEvent *event)
{
#if LIBERAQT_QT6
    return event->clone();
#else
    return new QMouseEvent(*event);
#endif
}

// ---- private parts of QtGui ----------------------------------------------------------------

#if defined(Q_OS_LINUX)
// A private function or variable of the QtGui that is there, by its mangled name, or null.
//
// Looked up, because an agent linked with them does not load everywhere. The loader wants a
// function in the version it had when the agent was linked. Qt's own installer and most
// distributions file the private ones under Qt_6_PRIVATE_API, but openSUSE names the exact
// release, Qt_6.6.3_PRIVATE_API, and Fedora the minor one, Qt_6.10_PRIVATE_API. Where that differs
// the plugin is refused, and Qt says nothing. QLibrary and not dlsym(), which asks for the glibc
// of the machine the agent was built on.
inline QFunctionPointer privateGuiSymbol(const char *name)
{
    static QLibrary gui(QStringLiteral("Qt" QT_STRINGIFY(QT_VERSION_MAJOR) "Gui"),
                        QT_VERSION_MAJOR);
    return gui.resolve(name);
}
#endif

// ---- window-system input -------------------------------------------------------------------
//
// These queue an event and return; the platform event dispatcher drains the queue on the next
// pass through the event loop. Queuing rather than delivering is deliberate. Synchronous delivery
// would not return until any modal dialog the input opened had closed, which is the one failure
// mode this codebase keeps rediscovering -- so every caller here is an asynchronous command that
// resolves a turn later, once the queue has been drained.
//
// The signatures below are identical on Qt 5.15 and Qt 6, hence no version guards; they are
// wrapped anyway so that the private include stays in this file.
//
// The one that reports a window coming to the front was renamed *within* Qt 6, not at the 5-to-6
// boundary as this once assumed, and in 6.7 rather than the 6.6 it assumed next: read from the
// headers and the libraries of 5.15.2, 6.5.3, 6.6.3, 6.7.3, 6.8.3 and 6.10.1. No version has both
// names. So an agent built against 6.5 or 6.6 does not serve 6.7 or newer, although Qt promises
// that much for its public interface; agent_registry.py keeps that boundary as
// PRIVATE_API_CHANGES.
struct PlatformInput
{
    using Delivery = QWindowSystemInterface::DefaultDelivery;

    // Each cast names one overload, so a Qt whose header has another signature does not compile.
    decltype(static_cast<bool (*)(QWindow *, ulong, const QPointF &, const QPointF &,
                                  Qt::MouseButtons, Qt::MouseButton, QEvent::Type,
                                  Qt::KeyboardModifiers, Qt::MouseEventSource)>(
        &QWindowSystemInterface::handleMouseEvent<Delivery>)) mouse;
    decltype(static_cast<bool (*)(QWindow *, QEvent::Type, int, Qt::KeyboardModifiers,
                                  const QString &, bool, ushort)>(
        &QWindowSystemInterface::handleKeyEvent<Delivery>)) key;
    decltype(static_cast<void (*)(QWindow *, const QPointF &, const QPointF &)>(
        &QWindowSystemInterface::handleEnterEvent<Delivery>)) enter;
    decltype(static_cast<bool (*)(QWindow *, const QPointF &, const QPointF &, QPoint, QPoint,
                                  Qt::KeyboardModifiers, Qt::ScrollPhase,
                                  Qt::MouseEventSource)>(
        &QWindowSystemInterface::handleWheelEvent)) wheel;
#if QT_VERSION >= QT_VERSION_CHECK(6, 7, 0)
    decltype(static_cast<void (*)(QWindow *, Qt::FocusReason)>(
        &QWindowSystemInterface::handleFocusWindowChanged<Delivery>)) activated;
#else
    decltype(static_cast<void (*)(QWindow *, Qt::FocusReason)>(
        &QWindowSystemInterface::handleWindowActivated<Delivery>)) activated;
#endif
    decltype(static_cast<QPoint (*)(const QPoint &, const QPlatformScreen *)>(
        &QHighDpiScaling::mapPositionToNative)) toNative;
    const QElapsedTimer *clock;
};

inline const PlatformInput &platformInput()
{
#if defined(Q_OS_LINUX)
    static const PlatformInput input = [] {
        PlatformInput found{};
        const auto look = [](auto &function, const char *name) {
            function = reinterpret_cast<std::remove_reference_t<decltype(function)>>(
                privateGuiSymbol(name));
        };
        look(found.mouse,
             "_ZN22QWindowSystemInterface16handleMouseEventINS_15DefaultDeliveryEEEbP7QWindowm"
             "RK7QPointFS6_6QFlagsIN2Qt11MouseButtonEES9_N6QEvent4TypeES7_INS8_16KeyboardModifier"
             "EENS8_16MouseEventSourceE");
        look(found.key,
             "_ZN22QWindowSystemInterface14handleKeyEventINS_15DefaultDeliveryEEEbP7QWindow"
             "N6QEvent4TypeEi6QFlagsIN2Qt16KeyboardModifierEERK7QStringbt");
        look(found.enter,
             "_ZN22QWindowSystemInterface16handleEnterEventINS_15DefaultDeliveryEEEvP7QWindow"
             "RK7QPointFS6_");
        look(found.wheel,
             "_ZN22QWindowSystemInterface16handleWheelEventEP7QWindowRK7QPointFS4_6QPointS5_"
             "6QFlagsIN2Qt16KeyboardModifierEENS7_11ScrollPhaseENS7_16MouseEventSourceE");
        look(found.activated,
#if QT_VERSION >= QT_VERSION_CHECK(6, 7, 0)
             "_ZN22QWindowSystemInterface24handleFocusWindowChangedINS_15DefaultDeliveryEEEv"
#else
             "_ZN22QWindowSystemInterface21handleWindowActivatedINS_15DefaultDeliveryEEEv"
#endif
             "P7QWindowN2Qt11FocusReasonE");
        look(found.toNative,
             "_ZN15QHighDpiScaling19mapPositionToNativeERK6QPointPK15QPlatformScreen");
        look(found.clock, "_ZN29QWindowSystemInterfacePrivate9eventTimeE");
        return found;
    }();
#else
    using Q = QWindowSystemInterface;
    using D = PlatformInput::Delivery;
    static const PlatformInput input{&Q::handleMouseEvent<D>, &Q::handleKeyEvent<D>,
                                     &Q::handleEnterEvent<D>, &Q::handleWheelEvent,
#if QT_VERSION >= QT_VERSION_CHECK(6, 7, 0)
                                     &Q::handleFocusWindowChanged<D>,
#else
                                     &Q::handleWindowActivated<D>,
#endif
                                     &QHighDpiScaling::mapPositionToNative,
                                     &QWindowSystemInterfacePrivate::eventTime};
#endif
    return input;
}

// Whether this process's Qt has all of them. To be asked before any of the functions below.
inline bool hasPlatformInput()
{
    const PlatformInput &input = platformInput();
    return input.mouse && input.key && input.enter && input.wheel && input.activated
           && input.toNative && input.clock;
}

// Milliseconds on the clock Qt stamps input with when the platform gives no time of its own.
inline qint64 inputTime()
{
    return platformInput().clock->elapsed();
}

// How many of the platform's pixels one of Qt's is on a screen: 1.5 at a scale of 150%.
//
// Not QScreen::devicePixelRatio(), which also counts what the platform scales by itself, as
// Wayland does. Asked for a point far away, because Qt answers in whole pixels.
inline qreal platformPixels(const QScreen *screen)
{
    constexpr int distance = 1 << 20;
    if (!screen)
        return 1;
    const QPoint origin = screen->geometry().topLeft();
    const QPoint native = platformInput().toNative(origin + QPoint(distance, 0), screen->handle());
    return qreal(native.x() - origin.x()) / distance;
}

// Where in a window, and where on the screen, something happened, as the platform tells Qt: in the
// platform's own pixels, which Qt turns into its own.
//
// They are the same at a scale of 100%, and for as long as nothing here ran at another one, Qt's
// own were handed over. At 125% every click then landed a fifth of the way back to the corner of
// its window, on whatever was there, and reported success.
struct PlatformPosition
{
    QPointF local;
    QPointF global;

    PlatformPosition(const QWindow *window, const QPointF &inWindow, const QPointF &onScreen)
    {
        const QScreen *screen = window->screen();
        local = inWindow * platformPixels(screen);
        // Qt goes by the screen a position is on, which for a window that reaches into the next
        // screen is not always the window's.
        if (!screen || !screen->geometry().contains(onScreen.toPoint())) {
            if (const QScreen *under = QGuiApplication::screenAt(onScreen.toPoint()))
                screen = under;
        }
        const QPointF origin = screen ? screen->geometry().topLeft() : QPoint();
        global = (onScreen - origin) * platformPixels(screen) + origin;
    }
};

// `timestamp` is when the event happened, by inputTime(). It is what Qt tells a double click from
// two clicks by, so it is the caller's to give. Positions are Qt's own, here and below.
inline void postMouse(QWindow *window, ulong timestamp, const QPointF &local,
                      const QPointF &global, Qt::MouseButtons buttons, Qt::MouseButton button,
                      QEvent::Type type, Qt::KeyboardModifiers mods)
{
    const PlatformPosition at(window, local, global);
    platformInput().mouse(window, timestamp, at.local, at.global, buttons, button, type, mods,
                          Qt::MouseEventNotSynthesized);
}

inline void postKey(QWindow *window, QEvent::Type type, int key, Qt::KeyboardModifiers mods,
                    const QString &text)
{
    platformInput().key(window, type, key, mods, text, false, 1);
}

// The pointer crossing into a window, which the platform reports as its own event rather than
// deriving it from a move. Some widgets refuse input until they have seen one: QMenu guards its
// whole mousePressEvent behind `hasReceievedEnter`, so an injected click on a menu that was
// never entered is silently discarded -- in both delivery modes, since neither generates it.
inline void postEnter(QWindow *window, const QPointF &local, const QPointF &global)
{
    const PlatformPosition at(window, local, global);
    platformInput().enter(window, at.local, at.global);
}

inline void postWheel(QWindow *window, const QPointF &local, const QPointF &global,
                      QPoint pixelDelta, QPoint angleDelta, Qt::KeyboardModifiers mods)
{
    const PlatformPosition at(window, local, global);
    platformInput().wheel(window, at.local, at.global, pixelDelta, angleDelta, mods,
                          Qt::NoScrollPhase, Qt::MouseEventNotSynthesized);
}

// What the platform reports when the user brings a window to the front. It is the only way an
// injected click can leave the application genuinely active rather than merely poked.
inline void postWindowActivated(QWindow *window)
{
    platformInput().activated(window, Qt::ActiveWindowFocusReason);
}

} // namespace liberaqt::compat
