// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "wayland_popups.h"

#include <QApplication>
#include <QEvent>
#include <QWidget>
#include <QWindow>
#include <qpa/qplatformwindow.h>

#include <utility>

namespace liberaqt {

namespace {

// The window to open `popup` over, for one that was given none.
QWindow *openerOf(const QWindow *popup)
{
    const QWidget *open = QApplication::activePopupWidget();
    QList<QWindow *> windows{open ? open->window()->windowHandle() : nullptr,
                             QGuiApplication::focusWindow(), QGuiApplication::modalWindow()};
    // A synthetic click leaves the focus where it is, and that can be another program.
    windows += QGuiApplication::topLevelWindows();
    for (QWindow *window : std::as_const(windows)) {
        if (window && window != popup && window->isVisible() && window->type() != Qt::ToolTip)
            return window;
    }
    return nullptr;
}

} // namespace

void WaylandPopups::install(QObject *parent)
{
    if (QGuiApplication::platformName().startsWith(QLatin1String("wayland")))
        qGuiApp->installEventFilter(new WaylandPopups(parent));
}

bool WaylandPopups::eventFilter(QObject *watched, QEvent *event)
{
    // A window gets this right before Qt has the platform show it, which creates the surface.
    if (event->type() != QEvent::Show || !watched->isWindowType())
        return false;
    auto *popup = static_cast<QWindow *>(watched);
    if (popup->type() != Qt::Popup && popup->type() != Qt::ToolTip)
        return false;
    if (popup->parent() || !popup->handle())
        return false;

    const Qt::WindowFlags flags = popup->flags();
    const bool hasOpener = popup->transientParent();
    if (!hasOpener)
        popup->setTransientParent(openerOf(popup));
    popup->setFlags((flags & ~Qt::WindowType_Mask) | Qt::ToolTip);
    // Qt calls this too in a moment, and nothing comes of it for a window that is shown already.
    popup->handle()->setVisible(true);
    popup->setFlags(flags);
    if (!hasOpener)
        popup->setTransientParent(nullptr);
    return false;
}

} // namespace liberaqt
