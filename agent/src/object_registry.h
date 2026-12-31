// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include "item_handles.h"

#include <QHash>
#include <QModelIndex>
#include <QObject>
#include <QPointer>
#include <QString>

namespace liberaqt {

// Maps QObject* <-> opaque string handles ("o17"). Handles are stable for the lifetime of the
// object and are invalidated automatically when it is destroyed, so a stale handle produces a
// clean `stale` protocol error instead of a use-after-free.
//
// The handle of a row or a cell (see ItemHandles) resolves to the view it is in, so every command
// takes one. It is as good as dead once the row has gone, even though the view is still there.
class ObjectRegistry : public QObject
{
    Q_OBJECT
public:
    ObjectRegistry();

    QString handleFor(QObject *object);
    QObject *resolve(const QString &handle) const;      // throws CommandError on miss
    QObject *resolveOrNull(const QString &handle) const; // empty handle -> nullptr
    QObject *resolveRoot(const QString &handle) const;   // empty -> nullptr, dead -> throws

    // The cell that the handle of a row or a cell names now; for a row, the one it is reached
    // through. An invalid index for the handle of an object. Throws `stale` when it has gone.
    QModelIndex item(const QString &handle) const;
    ItemHandles &items() const { return m_items; }

    void forget(QObject *object);
    int size() const { return m_byHandle.size(); }

signals:
    void objectDestroyed(const QString &handle);

private:
    // What a handle names: the object, and with a row or a cell in it, `item`. Null when either
    // has gone, and `why` then says which.
    QObject *lookUp(const QString &handle, QModelIndex *item, QString *why) const;

    QHash<QString, QPointer<QObject>> m_byHandle;
    QHash<const QObject *, QString> m_byObject;
    quint64 m_nextId = 1;
    // Mutable because looking a row up is also what keeps track of where it is.
    mutable ItemHandles m_items;
};

} // namespace liberaqt
