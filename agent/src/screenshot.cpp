// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "screenshot.h"

#include "dispatcher.h"
#include "object_registry.h"

#include <QApplication>
#include <QBuffer>
#include <QPixmap>
#include <QWidget>
#include <QWindow>

namespace liberaqt {

namespace {

QString className(const QObject *object)
{
    return QString::fromUtf8(object->metaObject()->className());
}

// What is missing when Qt Quick is the reason, so a refusal is not read as the caller's mistake.
QString quickNote(const QObject *object)
{
    if (object->inherits("QQuickWindow"))
        return QStringLiteral(", and grabbing a Qt Quick window is not supported yet");
    if (object->inherits("QQuickItem"))
        return QStringLiteral(", and grabbing a Qt Quick item is not supported yet");
    return QString();
}

} // namespace

QVariantMap Screenshot::grab(ObjectRegistry &registry, const QVariantMap &params)
{
    // Only "no handle" means the active window. resolveOrNull answered nullptr for a handle that
    // had died as well, so a Window reused after its dialog closed came back with the main
    // window's picture -- measured on Qt Linguist, byte for byte -- and no error.
    QObject *object = registry.resolveRoot(params.value(QStringLiteral("handle")).toString());

    QPixmap pixmap;
    if (!object) {
        QWidget *active = QApplication::activeWindow();
        if (!active) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("nothing to grab: no window of the application is "
                                              "active; grab a particular window instead"));
        }
        pixmap = active->grab();
    } else if (auto *widget = qobject_cast<QWidget *>(object)) {
        pixmap = widget->grab();
    } else if (auto *window = qobject_cast<QWindow *>(object)) {
        // TODO(m2): QQuickWindow::grabWindow() for Quick scenes -- grab() on the QWindow base
        // class does not capture the scene graph.
        QWidget *backing = QWidget::find(window->winId());
        if (!backing) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("nothing to grab: %1 is not a widget's window%2")
                                   .arg(className(object), quickNote(object)));
        }
        pixmap = backing->grab();
    } else {
        // Never another window's picture in its place: falling through to the active window
        // returned the widget shell's image for a QQuickText, byte for byte.
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 is neither a widget nor a window%2")
                               .arg(className(object), quickNote(object)));
    }

    if (pixmap.isNull()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: the image came back empty"));
    }

    QByteArray bytes;
    QBuffer buffer(&bytes);
    buffer.open(QIODevice::WriteOnly);
    pixmap.save(&buffer, "PNG");

    QVariantMap out;
    out.insert(QStringLiteral("png"), QString::fromLatin1(bytes.toBase64()));
    out.insert(QStringLiteral("size"), QVariantList{pixmap.width(), pixmap.height()});
    return out;
}

} // namespace liberaqt
