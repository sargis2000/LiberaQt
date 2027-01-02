// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QElapsedTimer>
#include <QHash>
#include <QList>
#include <QModelIndex>
#include <QString>

class QAbstractItemModel;
class QAbstractItemView;

namespace liberaqt {

// Looks through an item view for the rows that read a text.
//
// A view shows one branch of its model, and of that only what it can open: a list and a table show
// no row's children, and Qt's own file dialog is a tree that opens none. Only there is it worth
// looking. What the view has open comes first, top to bottom, as a user would look, and only when
// that has none, what is in its closed branches.
//
// A lazy model loads rows only once something asks for them, and real applications are full of
// such models: an SQL table, a file tree, a design hierarchy. So where nothing was found, the view
// loads the rest of the rows that it shows, and after them its closed branches, the nearest first,
// but no more than MaxBranches of these for one lookup. Beneath a file tree is all of the disk:
// looking there for a file that did not exist used to load every folder, so that the application
// grew from 70 to 416 MB and answered nothing else meanwhile. What is loaded that way is gone
// through only until there is one.
class ItemSearch
{
public:
    // How many closed branches one lookup may load, over all the times that a client which waits
    // for the item repeats it. Loading them is not the end of it: Qt's file model sorts all it has
    // again whenever more arrives, and after 500 folders that took it 11 s.
    static constexpr int MaxBranches = 100;
    // How many times it may load more of the rows that the view shows, which costs much less: an
    // SQL model has 255 at a time.
    static constexpr int MaxParts = 500;
    // How long one look may take in what the view does not have open, and how far down it goes
    // there: a model may make up its rows as it is asked for them, and never come to an end.
    static constexpr int MaxLookMs = 3000;
    static constexpr int MaxDepth = 64;

    struct Wanted
    {
        QString text;
        bool contains = false;  // a cell that contains the text will do

        bool readBy(const QModelIndex &cell) const;
    };

    // The rows beneath `parent` -- the view's root, or a row in it -- that read what is wanted: the
    // first cell of each that does. No more than `enough` of them, unless that is 0. `scope` is the
    // handle that `parent` was given by: together with what is wanted, it tells a lookup that is
    // repeated from a new one. When there was more to look at, `stopped` says how far the search
    // went, and what to do about it.
    QList<QModelIndex> find(QAbstractItemView *view, const QModelIndex &parent,
                            const QString &scope, const Wanted &wanted, int enough,
                            QString *stopped);

    // Loads the rows beneath `parent` until there is one at `row`, or no more to load.
    static void loadUpTo(QAbstractItemModel *model, const QModelIndex &parent, int row);

private:
    struct Lookup
    {
        int branches = 0;
        int parts = 0;
        QElapsedTimer sinceLast;
    };

    QHash<QString, Lookup> m_lookups;
};

} // namespace liberaqt
