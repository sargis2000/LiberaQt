// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QList>
#include <QString>
#include <QVariantMap>

class QImage;
class QKeyEvent;
class QObject;
class QWindow;

namespace liberaqt {

class ObjectRegistry;

// Qt Quick support. Compiled only when Qt Quick was found at build time, so an agent built for a
// widgets-only deployment stays small and has no QML dependency.
class QuickBackend
{
public:
    // The QML type name as written in the .qml file ("Button"), not the mangled C++ class
    // ("Button_QMLTYPE_42"). Test authors think in QML type names.
    static QString qmlTypeName(const QObject *object);

    // The `id` an item was declared with, resolved through its QQmlContext.
    static QString qmlId(const QObject *object);

    // Splices QQuickItem::childItems() into the QObject child list, so widget and Quick trees are
    // traversed as one tree by the selector engine.
    static void appendVisualChildren(QObject *parent, QList<QObject *> &out);

    // Whether the object is a QQuickItem, asked from code that cannot include Quick
    // headers itself because it also has to compile without them.
    static bool isItem(const QObject *object);

    // Where keys aimed at a Qt Quick item or window go, with focus arranged as a user's click
    // would leave it. `window` is where native keys are posted; it hands them to its active
    // focus item. `item` is what a synthetic key is delivered to (see sendKey). False for
    // anything that is neither; throws for a Quick target that cannot take keys.
    static bool prepareKeys(QObject *object, QWindow **window, QObject **item);

    // Delivers a key to an item from prepareKeys, then to each of its parents until one accepts
    // it: the route a QQuickWindow gives a key, without the activation it needs first.
    static void sendKey(QObject *item, QKeyEvent *event);

    // A Qt Quick window's picture, or the part of its window an item covers, at the device pixel
    // ratio. A null image for anything that is neither; throws for one that cannot be grabbed.
    static QImage grab(QObject *object);

    static QVariantMap describe(QObject *object, ObjectRegistry &registry);
    static QVariantMap evaluate(ObjectRegistry &registry, const QVariantMap &params);

    // Forces a virtualised delegate to be created before returning it. Without this, asking for
    // "row 500" of a ListView returns not_found even though the data is there -- the single most
    // confusing QML testing failure.
    static QVariantMap listViewItem(ObjectRegistry &registry, const QVariantMap &params);
};

} // namespace liberaqt
