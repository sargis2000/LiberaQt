// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "item_handles.h"

#include <QAbstractItemModel>
#include <QAbstractItemView>
#include <QStringList>

namespace liberaqt {

namespace {

// Between the view, the path of rows and the column.
const QLatin1Char PartSeparator('~');
const QLatin1Char StepSeparator('/');
// Marks a step that is a row found by its text, not a position.
const QLatin1Char LookupMark('t');

// The number in a part of a handle, or -1, a position no model has, for anything else.
int position(const QString &part)
{
    bool number = false;
    const int value = part.toInt(&number);
    return number ? value : -1;
}

bool reads(const QModelIndex &cell, const QString &text, bool contains)
{
    const QString shown = cell.data(Qt::DisplayRole).toString();
    return contains ? shown.contains(text) : shown == text;
}

QString outOfRange(const QAbstractItemModel *model, int row, int column, const QModelIndex &parent)
{
    const QString within =
        parent.isValid() ? QStringLiteral("the row it is beneath") : QStringLiteral("the view");
    const int rows = model->rowCount(parent);
    if (row < 0 || row >= rows) {
        return QStringLiteral("row %1 is out of range; %2 has %3")
            .arg(QString::number(row), within, QString::number(rows));
    }
    return QStringLiteral("column %1 is out of range; %2 has %3")
        .arg(QString::number(column), within, QString::number(model->columnCount(parent)));
}

} // namespace

bool ItemHandles::isItem(const QString &handle)
{
    return handle.contains(PartSeparator);
}

bool ItemHandles::isRow(const QString &handle)
{
    return handle.count(PartSeparator) == 1;
}

QString ItemHandles::viewPart(const QString &handle)
{
    return handle.section(PartSeparator, 0, 0);
}

QString ItemHandles::at(const QString &scope, int row, int column)
{
    // Beneath a cell means beneath its row: children hang off column 0, whichever cell it is.
    const QString path = isItem(scope) ? scope.section(PartSeparator, 1, 1) + StepSeparator
                                       : QString();
    QString handle = viewPart(scope) + PartSeparator + path + QString::number(row);
    if (column >= 0)
        handle += PartSeparator + QString::number(column);
    return handle;
}

QString ItemHandles::withText(const QString &scope, const QString &text, bool contains,
                              const QModelIndex &found)
{
    int id = 0;
    for (auto it = m_lookups.constBegin(); it != m_lookups.constEnd() && !id; ++it) {
        // A test that polls makes the same lookup over and over, and one entry serves them all.
        // Not when the earlier one is still following a row of its own, though.
        if (it->scope == scope && it->text == text && it->contains == contains
            && (!it->index.isValid() || it->index == found)) {
            id = it.key();
        }
    }
    if (!id)
        id = m_nextId++;
    m_lookups.insert(id, Lookup{scope, text, contains, QPersistentModelIndex(found)});
    return viewPart(scope) + PartSeparator + LookupMark + QString::number(id);
}

QModelIndex ItemHandles::find(QAbstractItemView *view, const QString &handle, QString *why)
{
    QAbstractItemModel *model = view->model();
    if (!model) {
        *why = QStringLiteral("the view has no model");
        return {};
    }
    const QStringList path = handle.section(PartSeparator, 1, 1).split(StepSeparator);
    QModelIndex index;
    for (int depth = 0; depth < path.size(); ++depth) {
        const QString &step = path.at(depth);
        if (step.startsWith(LookupMark)) {
            index = findLookup(view, step.mid(1).toInt(), why);
            if (!index.isValid())
                return {};
            continue;
        }
        // Children hang off column 0; only the last step uses the column that was asked for.
        const QModelIndex parent = index.siblingAtColumn(0);
        const int row = position(step);
        const int column = depth + 1 == path.size() && !isRow(handle)
                               ? position(handle.section(PartSeparator, 2, 2))
                               : 0;
        // A lazy model that was reset has not loaded these children again yet.
        if (parent.isValid() && row >= model->rowCount(parent) && model->canFetchMore(parent))
            model->fetchMore(parent);
        // Asked first, because a model's index() may assume that the position exists.
        if (!model->hasIndex(row, column, parent)) {
            *why = outOfRange(model, row, column, parent);
            return {};
        }
        index = model->index(row, column, parent);
    }
    return index;
}

QModelIndex ItemHandles::findLookup(QAbstractItemView *view, int id, QString *why)
{
    if (!m_lookups.contains(id)) {
        *why = QStringLiteral("nothing was looked up in it under this handle");
        return {};
    }
    const Lookup lookup = m_lookups.value(id);
    QAbstractItemModel *model = view->model();

    // The same row wherever it moves, for as long as it reads what was asked for: a table that is
    // filled again often gets new text in the rows it has, and the index then stays valid on what
    // has become another row. Its place is checked against the model first, because one that
    // changes without saying so leaves the index behind, pointing at a row that is not there.
    const QModelIndex followed = lookup.index;
    if (followed.isValid() && followed.model() == model
        && model->hasIndex(followed.row(), followed.column(), followed.parent())
        && reads(followed, lookup.text, lookup.contains)) {
        return followed;
    }

    // It was removed, filtered out or written over, or its model was reset, which drops every row
    // even when the same ones come straight back. So it is looked for again, just as it was
    // found, and a list that refreshes itself or a filter that is cleared gives it back.
    QModelIndex parent;
    if (isItem(lookup.scope)) {
        parent = find(view, lookup.scope, why).siblingAtColumn(0);
        if (!parent.isValid())
            return {};
        if (model->canFetchMore(parent))
            model->fetchMore(parent);
    }
    const QModelIndex found = search(model, parent, lookup.text, lookup.contains);
    if (!found.isValid()) {
        *why = (lookup.contains ? QStringLiteral("no item in it contains '%1'")
                                : QStringLiteral("no item in it reads '%1'"))
                   .arg(lookup.text);
        return {};
    }
    m_lookups[id].index = found;
    return found;
}

void ItemHandles::forgetView(const QString &viewHandle)
{
    for (auto it = m_lookups.begin(); it != m_lookups.end();) {
        if (viewPart(it->scope) == viewHandle)
            it = m_lookups.erase(it);
        else
            ++it;
    }
}

// Recursive because a tree keeps its children under their parent index rather than in the root's
// row count, so a flat scan sees only the top level -- which is almost never where the interesting
// rows are. Every column is searched too: callers name a cell by what they can see, and which
// column it happens to live in is a detail they should not have to know.
QModelIndex ItemHandles::search(QAbstractItemModel *model, const QModelIndex &parent,
                                const QString &text, bool contains)
{
    const int rows = model->rowCount(parent);
    const int columns = model->columnCount(parent);
    for (int r = 0; r < rows; ++r) {
        for (int c = 0; c < columns; ++c) {
            const QModelIndex index = model->index(r, c, parent);
            if (reads(index, text, contains))
                return index;
        }
        // Children hang off column 0, whatever the matching column turns out to be.
        const QModelIndex first = model->index(r, 0, parent);
        // Lazy models only create their children once something asks for them, so a node that has
        // never been expanded reports zero rows. Real applications are full of these -- a file
        // tree, a design hierarchy -- and without this the search silently sees only the top
        // level and reports the item as missing.
        if (model->canFetchMore(first))
            model->fetchMore(first);
        if (model->hasChildren(first)) {
            const QModelIndex found = search(model, first, text, contains);
            if (found.isValid())
                return found;
        }
    }
    return {};
}

} // namespace liberaqt
