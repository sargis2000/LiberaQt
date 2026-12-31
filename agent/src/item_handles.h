// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include "item_search.h"

#include <QHash>
#include <QPersistentModelIndex>
#include <QString>

class QAbstractItemModel;
class QAbstractItemView;

namespace liberaqt {

// Rows and cells of item views. They are not QObjects, so they cannot hold handles of their own:
// theirs is the view's, followed by what was asked for in it.
//
//     o17~4        the row at position 4
//     o17~0/4~2    column 2 of the row at position 4 beneath the row at position 0
//     o17~t3       the row that text lookup 3 found
//     o17~t3~2     column 2 of that row
//     o17~t3/0~2   column 2 of the first row beneath it
//
// The row part is a path because a tree keeps its children under their parent: "row 4" means
// nothing without knowing whose row 4 it is. It starts at what the view shows, which need not be
// the top of its model: Linguist's list of strings shows one context of them, and Qt's own file
// dialog one folder of the disk. Counted from the top, row 0 of that dialog was the disk "C:".
//
// What such a handle names is worked out each time it is used, and it is what was asked for: the
// row at that position now, or the row that was found, wherever it has moved to, while it reads
// what it was found by. Both used to be bare positions, so a row found by its text became another
// row as soon as the list was filtered or sorted, and one past the end of the list was taken for
// the view itself, whose centre then got the click. Measured on Qt Assistant's index: a click on
// "QTabBar" selected "QTabBar::RoundedWest" and reported success.
class ItemHandles
{
public:
    // Whether a handle names a row or a cell, rather than an object.
    static bool isItem(const QString &handle);
    // Whether it names a whole row, rather than one cell of it.
    static bool isRow(const QString &handle);
    // The handle of the view an item is in. The handle of an object is returned as it is.
    static QString viewPart(const QString &handle);

    // The row at a position beneath `scope` -- the view, or a row in it -- or, given a column,
    // one cell of that row.
    static QString at(const QString &scope, int row, int column = -1);
    // One cell of the row that the handle of a row, or of another cell of it, names.
    static QString cellOf(const QString &handle, int column);
    // The row that was `found` beneath `scope` by what it says.
    QString withText(const QString &scope, const QString &text, bool contains,
                     const QModelIndex &found);

    // The cell a handle names now; for a whole row, the cell it is reached through. An invalid
    // index when the view has it no more, and `why` then says what is missing.
    QModelIndex find(QAbstractItemView *view, const QString &handle, QString *why);

    // Drops what is remembered about a view's rows, once the view itself has gone.
    void forgetView(const QString &viewHandle);

    // The first cell that reads `text` in the view, or in the row that `scope` names. An invalid
    // index when there is none, and `why` then says so of `within`, which is what the message
    // calls the place that was searched.
    QModelIndex search(QAbstractItemView *view, const QString &scope, const QString &text,
                       bool contains, const QString &within, QString *why);

    // What to say of a position that is not there. `rowsOf` is what the message calls `parent`.
    static QString outOfRange(const QAbstractItemModel *model, int row, int column,
                              const QModelIndex &parent, const QString &rowsOf);

private:
    struct Lookup
    {
        QString scope;
        QString text;
        bool contains = false;
        // Follows the row while rows are inserted, removed and sorted around it.
        QPersistentModelIndex index;
    };

    QModelIndex findLookup(QAbstractItemView *view, int id, QString *why);

    QHash<int, Lookup> m_lookups;
    int m_nextId = 1;
    ItemSearch m_search;
};

} // namespace liberaqt
