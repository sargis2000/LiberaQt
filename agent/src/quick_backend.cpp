// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "quick_backend.h"

#include "dispatcher.h"
#include "object_registry.h"

#include <QCoreApplication>
#include <QGuiApplication>
#include <QImage>
#include <QKeyEvent>
#include <QPixmap>
#include <QQmlContext>
#include <QQmlEngine>
#include <QQmlExpression>
#include <QQuickItem>
#include <QQuickRenderControl>
#include <QQuickWindow>
#include <QRectF>
#include <QScreen>

namespace liberaqt {

namespace {

QString className(const QObject *object)
{
    return QString::fromUtf8(object->metaObject()->className());
}

// Keys enter through a window on screen. A QQuickWidget renders its scene into a QQuickWindow
// that never is: its input arrives through the widget, so posting keys to that window -- or
// activating it, which takes focus from the real one -- is not what a user's typing does.
void requireShown(QQuickWindow *window, const QObject *target)
{
    if (QQuickRenderControl::renderWindowFor(window)) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is in a Qt Quick scene drawn inside a widget (a "
                                          "QQuickWidget), and keyboard input does not reach "
                                          "those yet")
                               .arg(className(target)));
    }
    if (!window->isVisible() || !window->handle()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("%1 is not on screen, so it cannot receive keys")
                               .arg(className(target)));
    }
}

// The item a window's active focus goes to once the window has focus: Qt starts at the root and
// follows each focus scope's focus item down, which is the chain this walks. The root itself
// when nothing in the window has focus.
QQuickItem *focusChainEnd(QQuickWindow *window)
{
    QQuickItem *item = window->contentItem();
    while (item && item->isFocusScope() && item->scopedFocusItem()
           && item->scopedFocusItem()->isEnabled())
        item = item->scopedFocusItem();
    return item;
}

} // namespace

QString QuickBackend::qmlTypeName(const QObject *object)
{
    QString name = QString::fromUtf8(object->metaObject()->className());
    // QML-declared types are mangled as Foo_QMLTYPE_17 or Foo_QMLBASE_3.
    const int marker = name.indexOf(QLatin1String("_QML"));
    if (marker > 0)
        name.truncate(marker);
    return name;
}

QString QuickBackend::qmlId(const QObject *object)
{
    QQmlContext *context = QQmlEngine::contextForObject(object);
    if (!context)
        return {};
    return context->nameForObject(const_cast<QObject *>(object));
}

bool QuickBackend::isItem(const QObject *object)
{
    return qobject_cast<const QQuickItem *>(object) != nullptr;
}

bool QuickBackend::prepareKeys(QObject *object, QWindow **window, QObject **item)
{
    if (auto *target = qobject_cast<QQuickItem *>(object)) {
        QQuickWindow *quick = target->window();
        if (!quick) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("%1 is not in a window, so it cannot receive keys")
                                   .arg(className(target)));
        }
        requireShown(quick, target);
        // A click gives the item focus before a user types; without it the keys go to whatever
        // the window last focused. Qt grants *active* focus only while the item's window has
        // focus, so in a window behind another one this sets the focus chain and no more --
        // and native input then activates the window, which follows that chain to the item.
        if (!target->hasActiveFocus())
            target->forceActiveFocus(Qt::MouseFocusReason);
        // Qt hands focus to the enclosing scope instead when an item will not take it. Keys sent
        // on would then land on another item and report success.
        if (!target->hasActiveFocus() && focusChainEnd(quick) != target) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("%1 did not take keyboard focus, so it would not "
                                              "receive this input")
                                   .arg(className(target)));
        }
        *window = quick;
        *item = target;
        return true;
    }

    auto *quick = qobject_cast<QQuickWindow *>(object);
    if (!quick)
        return false;
    requireShown(quick, quick);
    *window = quick;
    // Synthetic keys bring no activation with them, and a window that does not have focus has
    // no active focus item to hand them to, so they go where activation would send them.
    *item = quick->activeFocusItem() ? quick->activeFocusItem() : focusChainEnd(quick);
    return true;
}

void QuickBackend::sendKey(QObject *object, QKeyEvent *event)
{
    auto *item = qobject_cast<QQuickItem *>(object);
    if (!item) {
        QCoreApplication::sendEvent(object, event);
        return;
    }
    // What QQuickWindow does with a key: offer it to the focus item, then to each parent in turn
    // until one accepts it. A Keys handler or keyPressEvent override on an ancestor sees it that
    // way, as it would a user's.
    do {
        event->accept();
        QCoreApplication::sendEvent(item, event);
    } while (!event->isAccepted() && (item = item->parentItem()));
}

QImage QuickBackend::grab(QObject *object)
{
    auto *item = qobject_cast<QQuickItem *>(object);
    QQuickWindow *window = item ? item->window() : qobject_cast<QQuickWindow *>(object);
    if (!item && !window)
        return {};
    if (!window) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 is not in a window")
                               .arg(className(object)));
    }
    if (item && !item->isVisible()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 is not visible")
                               .arg(className(object)));
    }

    // A QQuickWidget draws its scene in a window that is never shown, which renders nothing on
    // its own: measured on Qt's quickwidget example, where this used to answer "rendered no
    // image; is it shown?". The widget is a QWidget, and grabbing it works.
    if (QQuickRenderControl::renderWindowFor(window)) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 is in a Qt Quick scene drawn "
                                          "inside a widget (a QQuickWidget), which cannot be "
                                          "grabbed on its own yet; take a screenshot of the "
                                          "QQuickWidget instead")
                               .arg(className(object)));
    }

    // Renders the scene and reads it back; it blocks until the render loop has done so, without
    // turning the event loop. QWindow itself has nothing to grab a scene graph with, and a
    // QQuickWindow is not a widget, so QWidget::grab() never applied.
    QImage image = window->grabWindow();
    // Qt 5's offscreen platform does not hand back what Qt Quick has drawn without OpenGL, which
    // is how it draws where there is no display. Its screen does: on that platform it gives this
    // window's own picture, never what lies in front of it.
    if (image.isNull() && window->screen()
        && QGuiApplication::platformName() == QLatin1String("offscreen")) {
        image = window->screen()->grabWindow(window->winId()).toImage();
    }
    if (image.isNull()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 rendered no image; is it shown?")
                               .arg(className(window)));
    }
    if (!item)
        return image;

    // The part of the window the item covers. Scene coordinates are logical pixels and the
    // image is in device pixels, so scale by the ratio between the two, which is measured from
    // the image itself rather than assumed. Anything drawn over the item is in the picture too,
    // as it is on the screen.
    const qreal ratio = window->width() > 0 ? qreal(image.width()) / window->width() : 1.0;
    const QRectF scene = item->mapRectToScene(QRectF(0, 0, item->width(), item->height()));
    const QRect pixels = QRectF(scene.x() * ratio, scene.y() * ratio, scene.width() * ratio,
                                scene.height() * ratio)
                             .toAlignedRect()
                         & image.rect();
    if (pixels.isEmpty()) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("nothing to grab: %1 covers no part of its window")
                               .arg(className(object)));
    }
    return image.copy(pixels);
}

void QuickBackend::appendVisualChildren(QObject *parent, QList<QObject *> &out)
{
    if (auto *item = qobject_cast<QQuickItem *>(parent)) {
        const auto items = item->childItems();
        for (QQuickItem *child : items) {
            if (!out.contains(child))
                out.append(child);
        }
        return;
    }
    if (auto *window = qobject_cast<QQuickWindow *>(parent)) {
        if (QQuickItem *content = window->contentItem()) {
            if (!out.contains(content))
                out.append(content);
        }
    }
}

QVariantMap QuickBackend::describe(QObject *object, ObjectRegistry &registry)
{
    QVariantMap info;
    info.insert(QStringLiteral("handle"), registry.handleFor(object));
    info.insert(QStringLiteral("class"), qmlTypeName(object));
    info.insert(QStringLiteral("qmlId"), qmlId(object));

    if (auto *item = qobject_cast<QQuickItem *>(object)) {
        const QPointF scenePos = item->mapToScene(QPointF(0, 0));
        info.insert(QStringLiteral("geometry"),
                    QVariantList{scenePos.x(), scenePos.y(), item->width(), item->height()});
        info.insert(QStringLiteral("visible"), item->isVisible());
        info.insert(QStringLiteral("enabled"), item->isEnabled());
        info.insert(QStringLiteral("focused"), item->hasActiveFocus());
    }
    return info;
}

QVariantMap QuickBackend::evaluate(ObjectRegistry &registry, const QVariantMap &params)
{
    QObject *object = registry.resolve(params.value(QStringLiteral("handle")).toString());
    QQmlContext *context = QQmlEngine::contextForObject(object);
    if (!context) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("object has no QML context"));
    }

    QQmlExpression expression(context, object,
                              params.value(QStringLiteral("expression")).toString());
    bool failed = false;
    const QVariant value = expression.evaluate(&failed);
    if (failed || expression.hasError()) {
        throw CommandError(ErrorCode::Internal,
                           expression.error().toString());
    }

    QVariantMap out;
    out.insert(QStringLiteral("value"), value);
    return out;
}

QVariantMap QuickBackend::listViewItem(ObjectRegistry &registry, const QVariantMap &params)
{
    Q_UNUSED(registry)
    Q_UNUSED(params)
    // TODO(m2): call positionViewAtIndex() on the view, spin the event loop until the delegate
    // exists, then return its handle. Virtualised views do not have delegates for off-screen rows.
    throw CommandError(ErrorCode::Unsupported,
                       QStringLiteral("quick.list_view_item lands in milestone 2"));
}

} // namespace liberaqt
