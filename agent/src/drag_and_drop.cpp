// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "drag_and_drop.h"

#include "compat.h"
#include "input_synth.h"
#include "widget_backend.h"

#include <QApplication>
#include <QDragEnterEvent>
#include <QDragLeaveEvent>
#include <QDragMoveEvent>
#include <QDropEvent>
#include <QEventLoop>
#include <QKeyEvent>
#include <QMouseEvent>
#include <QPoint>
#include <QPointer>
#include <QWidget>
#include <QWindow>

#include <algorithm>
#include <utility>

#if QT_CONFIG(draganddrop)

#include <QDrag>
// Where Qt keeps the platform's part of a drag, which is private.
#include <private/qdnd_p.h>
#include <private/qguiapplication_p.h>
#include <qpa/qplatformdrag.h>
#include <qpa/qplatformintegration.h>

#ifdef Q_OS_WIN
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#endif

namespace liberaqt::drag_and_drop {

namespace {

// QDragManager::m_platformDrag, which is private too. An explicit instantiation may name it.
template <QPlatformDrag *QDragManager::*Field>
struct PlatformDragField
{
    friend QPlatformDrag *&platformDragOf(QDragManager *manager) { return manager->*Field; }
};
template struct PlatformDragField<&QDragManager::m_platformDrag>;
QPlatformDrag *&platformDragOf(QDragManager *manager);

// The next two are looked up by name on Linux, for the reason given at compat::PlatformInput.
QDragManager *dragManager()
{
#if defined(Q_OS_LINUX)
    static const auto self = reinterpret_cast<QDragManager *(*)()>(
        compat::privateGuiSymbol("_ZN12QDragManager4selfEv"));
    return self ? self() : nullptr;
#else
    return QDragManager::self();
#endif
}

QPlatformDrag *dragOfPlatform()
{
#if defined(Q_OS_LINUX)
    static const auto found = reinterpret_cast<QPlatformIntegration **>(
        compat::privateGuiSymbol("_ZN22QGuiApplicationPrivate20platform_integrationE"));
    QPlatformIntegration *platform = found ? *found : nullptr;
#else
    QPlatformIntegration *platform = QGuiApplicationPrivate::platformIntegration();
#endif
    return platform ? platform->drag() : nullptr;
}

// Whether somebody is holding down a button of the real mouse.
bool realButtonIsDown()
{
#ifdef Q_OS_WIN
    // Asked of the system: for Qt a button of the agent's is down until its release has arrived.
    for (const int button : {VK_LBUTTON, VK_RBUTTON, VK_MBUTTON}) {
        if (GetAsyncKeyState(button) < 0)
            return true;
    }
    return false;
#else
    return QGuiApplication::mouseButtons() != Qt::NoButton;
#endif
}

QWindow *topLevelOf(QObject *object)
{
    if (auto *widget = qobject_cast<QWidget *>(object))
        return widget->window()->windowHandle();
    auto *window = qobject_cast<QWindow *>(object);
    while (window && window->parent())
        window = window->parent();
    return window;
}

// What QDragManager calls of a QPlatformDrag, declared in the order QPlatformDrag declares it,
// which is the same from Qt 5.15 on: an object of this class takes the place of the platform's. It
// is not derived from it because that would link private functions of QtGui, and an agent linked
// with those does not load into every distribution's Qt (compat::PlatformInput).
class PlatformDrag
{
public:
    virtual ~PlatformDrag() = default;
    virtual Qt::DropAction drag(QDrag *drag) = 0;
    virtual void cancelDrag() = 0;
    virtual Qt::DropAction defaultAction(Qt::DropActions possible,
                                         Qt::KeyboardModifiers modifiers) const = 0;
    virtual bool ownsDragObject() const = 0;
};

class AgentDrag final : public PlatformDrag, public QObject
{
public:
    // Put in the place of the platform's only where that one is found, which says that this Qt
    // has the field where the headers have it.
    void takeOver()
    {
        QDragManager *manager = dragManager();
        if (!manager || !platformDragOf(manager) || platformDragOf(manager) != dragOfPlatform())
            return;
        m_platform = platformDragOf(manager);
        platformDragOf(manager) = asPlatformDrag();
    }

    void giveBack()
    {
        QDragManager *manager = dragManager();
        if (manager && platformDragOf(manager) == asPlatformDrag())
            platformDragOf(manager) = m_platform;
    }

    void aimAt(QWindow *window, const QPoint &point)
    {
        m_aim = window;
        m_aimedAt = point;
    }

    void cancelDrag() override
    {
        if (m_moving)
            stopMoving()->quit();
    }

    // Returns when the drag is over, as the platform's does. Everything goes on meanwhile, the
    // agent included, because the event loop does.
    Qt::DropAction drag(QDrag *drag) override
    {
        m_byPlatform = !InputSynth::isPressing();
        if (m_byPlatform)       // with no button down there is no drag, and Windows would wait for one
            return realButtonIsDown() ? m_platform->drag(drag) : Qt::IgnoreAction;

        QEventLoop loop;
        QObject::connect(drag, &QObject::destroyed, &loop, &QEventLoop::quit);
        m_drag = drag;
        m_buttons = Qt::NoButton;
        m_modifiers = Qt::NoModifier;
        m_action = Qt::IgnoreAction;
        m_dropped = Qt::IgnoreAction;
        m_moving = &loop;
        qApp->installEventFilter(this);
        loop.exec();
        stopMoving();
        leave();
        m_drag.clear();
        return m_dropped;
    }

    Qt::DropAction defaultAction(Qt::DropActions possible,
                                 Qt::KeyboardModifiers modifiers) const override
    {
        return m_platform->defaultAction(possible, modifiers);
    }

    bool ownsDragObject() const override { return m_byPlatform && m_platform->ownsDragObject(); }

    // All that the mouse and the keyboard do while something is dragged is part of the drag.
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        switch (event->type()) {
        case QEvent::ShortcutOverride:
            event->accept();                    // or the key would be a shortcut's
            return true;
        case QEvent::KeyPress:
        case QEvent::KeyRelease: {
            const auto *key = static_cast<QKeyEvent *>(event);
            if (event->type() == QEvent::KeyPress && key->key() == Qt::Key_Escape) {
                cancelDrag();
            } else if (key->modifiers() != m_modifiers) {
                m_modifiers = key->modifiers(); // Ctrl copies what would be moved without it
                if (m_over)
                    moveTo(m_at, m_over);
            }
            return true;
        }
        case QEvent::MouseMove: {
            const auto *mouse = static_cast<QMouseEvent *>(event);
            // Without a button it is the real mouse, which may cross the window meanwhile.
            if (mouse->buttons() != Qt::NoButton) {
                m_buttons = mouse->buttons();
                m_modifiers = mouse->modifiers();
                moveTo(compat::globalPosition(mouse), topLevelOf(watched));
            }
            return true;
        }
        case QEvent::MouseButtonRelease: {
            const auto *mouse = static_cast<QMouseEvent *>(event);
            const QPointer<QObject> receiver(watched);
            // First, because what is dropped may be asked about in a dialog, which needs the mouse.
            QEventLoop *loop = stopMoving();
            m_modifiers = mouse->modifiers();
            moveTo(compat::globalPosition(mouse), topLevelOf(watched));
            drop();
            loop->quit();
            // What was pressed hears of the release when it is done with the drag.
            if (receiver)
                QCoreApplication::postEvent(receiver, compat::copyOf(mouse));
            return true;
        }
        case QEvent::MouseButtonPress:
        case QEvent::MouseButtonDblClick:
        case QEvent::Wheel:
            return true;
        default:
            return false;
        }
    }

private:
    QPlatformDrag *asPlatformDrag()
    {
        return reinterpret_cast<QPlatformDrag *>(static_cast<PlatformDrag *>(this));
    }

    QEventLoop *stopMoving()
    {
        qApp->removeEventFilter(this);
        return std::exchange(m_moving, nullptr);
    }

    // The window that something dragged is over there: the one it is meant for, or the one that the
    // mouse was sent to, or else the one opened last. The window system would name the one in
    // front, which may be another program's, and where a real pointer is says nothing here.
    QWindow *windowAt(const QPoint &point, QWindow *sentTo) const
    {
        const auto takes = [&point](const QWindow *window) {
            return window && window->isVisible() && window->handle()
                   && window->type() != Qt::ToolTip
                   && !window->flags().testFlag(Qt::WindowTransparentForInput)
                   && window->geometry().contains(point) && !WidgetBackend::isBehindModal(window);
        };
        if (point == m_aimedAt && takes(m_aim))
            return m_aim;
        if (takes(sentTo))
            return sentTo;
        const QWindowList windows = QGuiApplication::topLevelWindows();
        const auto last = std::find_if(windows.crbegin(), windows.crend(), takes);
        return last == windows.crend() ? nullptr : *last;
    }

    // Tells the window at a point that something is dragged over it, and hears what it would do
    // with it. The events are those of QGuiApplicationPrivate::processDrag(), in its order.
    void moveTo(const QPoint &point, QWindow *sentTo)
    {
        QWindow *window = windowAt(point, sentTo);
        if (window != m_over)
            leave();
        m_at = point;
        if (!window || !m_drag)
            return;
        const QPoint at = window->mapFromGlobal(point);
        const Qt::DropActions possible = m_drag->supportedActions();
        Qt::DropAction action = m_action;
        if (!m_over) {
            m_over = window;
            QDragEnterEvent enter(at, possible, m_drag->mimeData(), m_buttons, m_modifiers);
            QCoreApplication::sendEvent(window, &enter);
            action = enter.isAccepted() ? enter.dropAction() : Qt::IgnoreAction;
            if (!m_drag || !m_over)
                return;
        }
        QDragMoveEvent move(at, possible, m_drag->mimeData(), m_buttons, m_modifiers);
        if (possible & action) {                // accepting it as it came in is enough
            move.setDropAction(action);
            move.accept();
        }
        QCoreApplication::sendEvent(window, &move);
        propose(move.isAccepted() ? move.dropAction() : Qt::IgnoreAction);
    }

    void leave()
    {
        if (m_over) {
            QDragLeaveEvent left;
            QCoreApplication::sendEvent(std::exchange(m_over, nullptr), &left);
        }
        propose(Qt::IgnoreAction);
    }

    void propose(Qt::DropAction action)
    {
        if (action == m_action)
            return;
        m_action = action;
        if (m_drag)
            emit m_drag->actionChanged(action);
    }

    void drop()
    {
        if (!m_drag || !m_over || m_action == Qt::IgnoreAction)
            return;
        QWindow *window = std::exchange(m_over, nullptr);
        QDropEvent event(window->mapFromGlobal(m_at), m_drag->supportedActions(),
                         m_drag->mimeData(), m_buttons, m_modifiers);
        QCoreApplication::sendEvent(window, &event);
        if (event.isAccepted())
            m_dropped = event.dropAction();
    }

    QPlatformDrag *m_platform = nullptr;
    bool m_byPlatform = false;
    QPointer<QWindow> m_aim;
    QPoint m_aimedAt;

    QPointer<QDrag> m_drag;
    QEventLoop *m_moving = nullptr;             // that of drag(), until the button is let go of
    QPointer<QWindow> m_over;
    QPoint m_at;
    Qt::MouseButtons m_buttons = Qt::NoButton;
    Qt::KeyboardModifiers m_modifiers = Qt::NoModifier;
    Qt::DropAction m_action = Qt::IgnoreAction;     // what a drop here would do
    Qt::DropAction m_dropped = Qt::IgnoreAction;    // what the drop has done
};

// Never destroyed: QDragManager may keep a pointer to it until the application ends.
AgentDrag &agentDrag()
{
    static auto *drag = new AgentDrag;
    return *drag;
}

} // namespace

void enable()
{
    agentDrag().takeOver();
}

void disable()
{
    agentDrag().cancelDrag();
    agentDrag().giveBack();
}

void aimAt(QWindow *window, const QPoint &point)
{
    agentDrag().aimAt(window, point);
}

void abandon()
{
    agentDrag().cancelDrag();
    agentDrag().aimAt(nullptr, {});
}

} // namespace liberaqt::drag_and_drop

#else

namespace liberaqt::drag_and_drop {

void enable() {}
void disable() {}
void aimAt(QWindow *, const QPoint &) {}
void abandon() {}

} // namespace liberaqt::drag_and_drop

#endif
