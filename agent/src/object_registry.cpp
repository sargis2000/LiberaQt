// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "object_registry.h"

#include "dispatcher.h"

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
        emit objectDestroyed(handle);
    });

    return handle;
}

QObject *ObjectRegistry::resolveOrNull(const QString &handle) const
{
    if (handle.isEmpty())
        return nullptr;
    // A cell inside an item view is not a QObject, so widget.item_rect hands out a composite
    // handle, "<view>~<row>~<column>". Everything resolves to the view; only the commands that
    // care about position look at the suffix, which keeps every other command working unchanged.
    const int separator = handle.indexOf(QLatin1Char('~'));
    const QString base = separator < 0 ? handle : handle.left(separator);
    const auto it = m_byHandle.constFind(base);
    return it == m_byHandle.constEnd() ? nullptr : it->data();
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
    QObject *object = resolveOrNull(handle);
    if (!object) {
        throw CommandError(ErrorCode::Stale,
                           QStringLiteral("handle '%1' no longer refers to a live object")
                               .arg(handle));
    }
    return object;
}

void ObjectRegistry::forget(QObject *object)
{
    const QString handle = m_byObject.take(object);
    if (!handle.isEmpty())
        m_byHandle.remove(handle);
}

} // namespace liberaqt
