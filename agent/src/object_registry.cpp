// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "object_registry.h"

#include "dispatcher.h"

#include <QAbstractItemView>

namespace liberaqt {

ObjectRegistry::ObjectRegistry() = default;

QString ObjectRegistry::handleFor(QObject *object)
{
    if (!object)
        return {};

    const auto existing = m_byObject.constFind(object);
    if (existing != m_byObject.constEnd())
        return *existing;

    const QString handle = QStringLiteral("o%1").arg(m_nextId++);
    m_byHandle.insert(handle, QPointer<QObject>(object));
    m_byObject.insert(object, handle);

    connect(object, &QObject::destroyed, this, [this, handle](QObject *dead) {
        m_byHandle.remove(handle);
        m_byObject.remove(dead);
        m_items.forgetView(handle);
        emit objectDestroyed(handle);
    });

    return handle;
}

QObject *ObjectRegistry::lookUp(const QString &handle, QModelIndex *item, QString *why) const
{
    QObject *object = m_byHandle.value(ItemHandles::viewPart(handle));
    if (!object) {
        *why = QStringLiteral("handle '%1' no longer refers to a live object").arg(handle);
        return nullptr;
    }
    if (!ItemHandles::isItem(handle))
        return object;

    // A row lives and dies apart from its view. Resolving to the view whether or not the row was
    // still there is what let a click on a row that had been filtered away land on another one.
    QString missing = QStringLiteral("it has no items");
    if (auto *view = qobject_cast<QAbstractItemView *>(object))
        *item = m_items.find(view, handle, &missing);
    if (!item->isValid()) {
        *why = QStringLiteral("the item is no longer in the view (%1)").arg(missing);
        return nullptr;
    }
    return object;
}

QObject *ObjectRegistry::resolveOrNull(const QString &handle) const
{
    if (handle.isEmpty())
        return nullptr;
    QModelIndex item;
    QString why;
    return lookUp(handle, &item, &why);
}

QObject *ObjectRegistry::resolveRoot(const QString &handle) const
{
    // Wherever a handle is optional, "no handle" and "a handle that died" must not be conflated.
    // Both come back as nullptr from resolveOrNull, and nullptr means "the whole application" --
    // so a stale search root silently widened the search to every window instead of failing,
    // and could resolve, and very nearly act on, an object in a different window. A screenshot
    // and a key target had the same fallback: the active window's picture, and its focus.
    if (handle.isEmpty())
        return nullptr;
    return resolve(handle);
}

QObject *ObjectRegistry::resolve(const QString &handle) const
{
    QModelIndex item;
    QString why;
    QObject *object = lookUp(handle, &item, &why);
    if (!object)
        throw CommandError(ErrorCode::Stale, why);
    return object;
}

QModelIndex ObjectRegistry::item(const QString &handle) const
{
    if (!ItemHandles::isItem(handle))
        return {};
    QModelIndex item;
    QString why;
    if (!lookUp(handle, &item, &why))
        throw CommandError(ErrorCode::Stale, why);
    return item;
}

void ObjectRegistry::forget(QObject *object)
{
    const QString handle = m_byObject.take(object);
    if (!handle.isEmpty())
        m_byHandle.remove(handle);
}

} // namespace liberaqt
