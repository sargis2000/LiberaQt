// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "screenshot.h"

#include "dispatcher.h"
#include "item_handles.h"
#include "object_registry.h"
#include "widget_backend.h"

#ifdef LIBERAQT_HAVE_QUICK
#  include "quick_backend.h"
#endif

#include <QAbstractItemView>
#include <QApplication>
#include <QBuffer>
#include <QGuiApplication>
#include <QImage>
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
// An agent built with Qt Quick grabs Quick windows and items before it gets this far.
QString quickNote(const QObject *object)
{
#ifndef LIBERAQT_HAVE_QUICK
    if (object->inherits("QQuickWindow") || object->inherits("QQuickItem"))
        return QStringLiteral(", and this agent was built without Qt Quick support");
#else
    Q_UNUSED(object);
#endif
    return QString();
}

QImage grabImage(QObject *object)
{
    if (auto *widget = qobject_cast<QWidget *>(object))
        return widget->grab().toImage();
#ifdef LIBERAQT_HAVE_QUICK
    // A scene graph is not a widget: its window renders it and reads it back, and an item is cut
    // out of that picture.
    const QImage quick = QuickBackend::grab(object);
    if (!quick.isNull())
        return quick;
#endif
    if (auto *window = qobject_cast<QWindow *>(object)) {
        QWidget *backing = window->handle() ? QWidget::find(window->winId()) : nullptr;
        if (!backing) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("nothing to grab: %1 is not a widget's window%2")
                                   .arg(className(object), quickNote(object)));
        }
        return backing->grab().toImage();
    }
    // Never another window's picture in its place: falling through to the active window
    // returned the widget shell's image for a QQuickText, byte for byte.
    throw CommandError(ErrorCode::Unsupported,
                       QStringLiteral("nothing to grab: %1 is neither a widget nor a window%2")
                           .arg(className(object), quickNote(object)));
}

// A row or a cell is cut out of its view: the same part of it that highlight() marks. Its handle
// resolves to the view, so grabbing what it resolved to gave a picture of the whole list.
QImage grabItem(QObject *view, const QString &handle, const ObjectRegistry &registry)
{
    const QRect shown = WidgetBackend::shownItem(view, handle, registry);
    return qobject_cast<QAbstractItemView *>(view)->viewport()->grab(shown).toImage();
}

} // namespace

QVariantMap Screenshot::grab(ObjectRegistry &registry, const QVariantMap &params)
{
    // Only "no handle" means the active window. resolveOrNull answered nullptr for a handle that
    // had died as well, so a Window reused after its dialog closed came back with the main
    // window's picture -- measured on Qt Linguist, byte for byte -- and no error.
    const QString handle = params.value(QStringLiteral("handle")).toString();
    QObject *object = registry.resolveRoot(handle);
    if (!object) {
        // QApplication knows only widget windows, so a Qt Quick window in front is the focus
        // window instead: with qmleasing's Quick window active, this said no window was.
        object = QApplication::activeWindow();
        if (!object)
            object = QGuiApplication::focusWindow();
        if (!object) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("nothing to grab: no window of the application is "
                                              "active; grab a particular window instead"));
        }
    }

    const QImage image = ItemHandles::isItem(handle) ? grabItem(object, handle, registry)
                                                     : grabImage(object);
    if (image.isNull()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: the image came back empty"));
    }

    QByteArray bytes;
    QBuffer buffer(&bytes);
    buffer.open(QIODevice::WriteOnly);
    image.save(&buffer, "PNG");

    QVariantMap out;
    out.insert(QStringLiteral("png"), QString::fromLatin1(bytes.toBase64()));
    out.insert(QStringLiteral("size"), QVariantList{image.width(), image.height()});
    return out;
}

} // namespace liberaqt
