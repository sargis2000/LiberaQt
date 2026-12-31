// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "item_search.h"

#include <QAbstractItemModel>
#include <QAbstractItemView>
#include <QList>
#include <QListView>
#include <QMap>
#include <QPersistentModelIndex>
#include <QTableView>
#include <QTreeView>
#include <QVector>

#include <utility>

namespace liberaqt {

namespace {

//: A lookup not repeated for this long is over, and the same one after that is a new one. A client
//: that waits for an item repeats it many times a second, but one look can take a while.
constexpr int LookupOverMs = 10000;

// Whether a user can make the view show what is beneath a closed row. A view of a kind that is not
// known here may well have a way, as QColumnView has.
bool opensRows(const QAbstractItemView *view)
{
    if (const auto *tree = qobject_cast<const QTreeView *>(view))
        return tree->itemsExpandable();
    return !qobject_cast<const QListView *>(view) && !qobject_cast<const QTableView *>(view);
}

int depthOf(QModelIndex row)
{
    int depth = 0;
    for (; row.isValid(); row = row.parent())
        ++depth;
    return depth;
}

// One look through a view.
class Look
{
public:
    // `branches` and `parts` count what the lookup has loaded, and go on from what they hold.
    Look(const QAbstractItemView *view, const ItemSearch::Wanted &wanted, int *branches, int *parts)
        : m_tree(qobject_cast<const QTreeView *>(view)), m_opensRows(opensRows(view)),
          m_model(view->model()), m_wanted(wanted), m_branches(branches), m_parts(parts)
    {
    }

    QModelIndex find(const QModelIndex &parent)
    {
        QModelIndex found = inOpenRows(parent);
        m_sinceOpen.start();
        if (!found.isValid())
            found = inClosedRows();
        if (!found.isValid())
            found = inRowsToCome(parent);
        if (!found.isValid())
            found = inUnloadedRows();
        return found;
    }

    bool outOfBranches() const { return m_outOfBranches; }
    bool outOfParts() const { return m_outOfParts; }
    bool outOfTime() const { return m_outOfTime; }

private:
    // Where a walk is: at `row` of the `rows` beneath `parent`. It keeps a list of these instead of
    // calling itself, because a model can go down further than the stack does.
    struct Level
    {
        QModelIndex parent;
        int row;
        int rows;
        int columns;
    };

    Level beneath(const QModelIndex &parent, int firstRow = 0) const
    {
        return {parent, firstRow, m_model->rowCount(parent), m_model->columnCount(parent)};
    }

    // The cell of a row that is wanted. Every column is searched: callers name a cell by what they
    // can see, and which column it is in is a detail they should not have to know.
    QModelIndex inRow(const Level &level, int row) const
    {
        for (int c = 0; c < level.columns; ++c) {
            const QModelIndex cell = m_model->index(row, c, level.parent);
            if (m_wanted.readBy(cell))
                return cell;
        }
        return {};
    }

    // Goes through the rows of a level, and through what is beneath each row that `enter` says yes
    // to, in the order that a tree shows them in. Children hang off column 0, whichever cell of
    // their parent matches.
    template <typename Enter>
    QModelIndex walk(const Level &top, const Enter &enter) const
    {
        QVector<Level> levels{top};
        while (!levels.isEmpty()) {
            Level &at = levels.last();
            if (at.row >= at.rows) {
                levels.removeLast();
                continue;
            }
            const int row = at.row++;
            const QModelIndex found = inRow(at, row);
            if (found.isValid())
                return found;
            if (!m_tree && !m_opensRows)
                continue;  // a list or a table shows nothing beneath a row
            const QModelIndex first = m_model->index(row, 0, at.parent);
            if (m_model->hasChildren(first) && enter(first))
                levels.append(beneath(first));
        }
        return {};
    }

    QModelIndex inOpenRows(const QModelIndex &parent)
    {
        return walk(beneath(parent), [this](const QModelIndex &row) {
            if (m_tree && m_tree->isExpanded(row)) {
                if (m_model->canFetchMore(row))
                    m_unfinished.append(QPersistentModelIndex(row));
                return true;
            }
            if (m_opensRows)
                m_closed.append(row);
            return false;
        });
    }

    // The rows that the view loads as a user scrolls towards the end of those it has.
    QModelIndex inRowsToCome(const QModelIndex &parent)
    {
        QModelIndex found = inPartsOf(parent);
        for (int i = 0; i < m_unfinished.size() && !found.isValid(); ++i) {
            if (m_unfinished.at(i).isValid())  // not removed while another one was loaded
                found = inPartsOf(m_unfinished.at(i));
        }
        return found;
    }

    QModelIndex inPartsOf(const QPersistentModelIndex &branch)
    {
        while (!m_outOfTime && m_model->canFetchMore(branch)) {
            if (*m_parts >= ItemSearch::MaxParts || m_sinceOpen.elapsed() > ItemSearch::MaxLookMs) {
                m_outOfParts = true;
                break;
            }
            const int before = m_model->rowCount(branch);
            ++*m_parts;
            m_model->fetchMore(branch);
            // A model that loads on another thread has nothing new yet: the client looks again.
            if (m_model->rowCount(branch) <= before)
                break;
            const QModelIndex found = walkClosed(beneath(branch, before));
            if (found.isValid())
                return found;
        }
        return {};
    }

    // Goes into a closed row as far as it is loaded, and remembers it when there is more to load.
    bool enterClosed(const QModelIndex &row)
    {
        if (!m_opensRows)
            return false;
        if (m_model->canFetchMore(row))
            loadLater(row);
        if (m_sinceOpen.elapsed() > ItemSearch::MaxLookMs)
            m_outOfTime = true;
        return !m_outOfTime && depthOf(row) <= ItemSearch::MaxDepth;
    }

    QModelIndex walkClosed(const Level &top)
    {
        return walk(top, [this](const QModelIndex &row) { return enterClosed(row); });
    }

    QModelIndex inClosedRows()
    {
        for (const QModelIndex &row : std::as_const(m_closed)) {
            if (!enterClosed(row))
                continue;
            const QModelIndex found = walkClosed(beneath(row));
            if (found.isValid())
                return found;
        }
        return {};
    }

    void loadLater(const QModelIndex &row)
    {
        QList<QPersistentModelIndex> &level = m_unloaded[depthOf(row)];
        if (level.size() < ItemSearch::MaxBranches)
            level.append(QPersistentModelIndex(row));  // loading one branch may move the others
        else
            m_outOfBranches = true;
    }

    QModelIndex inUnloadedRows()
    {
        while (!m_unloaded.isEmpty()) {
            QList<QPersistentModelIndex> &nearest = m_unloaded.first();
            if (nearest.isEmpty()) {
                m_unloaded.erase(m_unloaded.begin());
                continue;
            }
            m_outOfBranches = m_outOfBranches || *m_branches >= ItemSearch::MaxBranches;
            m_outOfTime = m_outOfTime || m_sinceOpen.elapsed() > ItemSearch::MaxLookMs;
            if (*m_branches >= ItemSearch::MaxBranches || m_outOfTime)
                break;
            const QPersistentModelIndex branch = nearest.takeFirst();
            if (!branch.isValid())
                continue;  // removed while another one was loaded
            const int before = m_model->rowCount(branch);
            ++*m_branches;
            m_model->fetchMore(branch);
            // A model that loads on another thread has nothing new yet: the client looks again.
            if (m_model->rowCount(branch) <= before)
                continue;
            const QModelIndex found = walkClosed(beneath(branch, before));
            if (found.isValid())
                return found;
            if (m_model->canFetchMore(branch))
                loadLater(branch);
        }
        return {};
    }

    const QTreeView *m_tree;    // the view, when it is one
    const bool m_opensRows;
    QAbstractItemModel *m_model;
    const ItemSearch::Wanted &m_wanted;
    int *m_branches;
    int *m_parts;
    QList<QModelIndex> m_closed;                            // in the order the view shows them
    QList<QPersistentModelIndex> m_unfinished;              // open rows with more to load
    QMap<int, QList<QPersistentModelIndex>> m_unloaded;     // closed ones, by how far down
    QElapsedTimer m_sinceOpen;
    bool m_outOfBranches = false;
    bool m_outOfParts = false;
    bool m_outOfTime = false;
};

} // namespace

bool ItemSearch::Wanted::readBy(const QModelIndex &cell) const
{
    const QString shown = cell.data(Qt::DisplayRole).toString();
    return contains ? shown.contains(text) : shown == text;
}

QModelIndex ItemSearch::find(QAbstractItemView *view, const QModelIndex &parent,
                             const QString &scope, const Wanted &wanted, QString *stopped)
{
    for (auto it = m_lookups.begin(); it != m_lookups.end();) {
        if (it->sinceLast.elapsed() > LookupOverMs)
            it = m_lookups.erase(it);
        else
            ++it;
    }
    const QString key = scope + QLatin1Char(wanted.contains ? '*' : '=') + wanted.text;
    Lookup lookup = m_lookups.take(key);

    const QPersistentModelIndex top = parent;  // what is loaded may move it
    Look look(view, wanted, &lookup.branches, &lookup.parts);
    const QModelIndex found = look.find(parent);
    if (found.isValid())
        return found;
    lookup.sinceLast.start();
    m_lookups.insert(key, lookup);

    if (look.outOfBranches() || look.outOfTime()) {
        *stopped = QStringLiteral("the search stopped after %1, so look first for the row that it "
                                  "is beneath, and in that one for it")
                       .arg(look.outOfBranches()
                                ? QStringLiteral("loading %1 closed branches").arg(MaxBranches)
                                : QStringLiteral("%1 s in closed branches").arg(MaxLookMs / 1000));
    } else if (look.outOfParts()) {
        *stopped = QStringLiteral("the search stopped after %1 rows, and there are more to load")
                       .arg(view->model()->rowCount(top));
    }
    return {};
}

void ItemSearch::loadUpTo(QAbstractItemModel *model, const QModelIndex &parent, int row)
{
    for (int i = 0; i < MaxParts && row >= model->rowCount(parent) && model->canFetchMore(parent);
         ++i) {
        model->fetchMore(parent);
    }
}

} // namespace liberaqt
