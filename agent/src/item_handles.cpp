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

// Whether an item is in the branch that a view shows. One that a view showed goes on being in its
// model when the view is given another branch, as a file dialog does for each folder it goes to.
bool isBeneath(QModelIndex index, const QModelIndex &root)
{
    while (index.isValid()) {
        index = index.parent();
        if (index == root)
            return true;
    }
    return false;
}

} // namespace

QString ItemHandles::outOfRange(const QAbstractItemModel *model, int row, int column,
                                const QModelIndex &parent, const QString &rowsOf)
{
    const int rows = model->rowCount(parent);
    if (row < 0 || row >= rows) {
        return QStringLiteral("row %1 is out of range; %2 has %3")
            .arg(QString::number(row), rowsOf, QString::number(rows));
    }
    return QStringLiteral("column %1 is out of range; %2 has %3")
        .arg(QString::number(column), rowsOf, QString::number(model->columnCount(parent)));
}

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

QString ItemHandles::cellOf(const QString &handle, int column)
{
    return handle.section(PartSeparator, 0, 1) + PartSeparator + QString::number(column);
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
        const bool found = step.startsWith(LookupMark);
        if (found) {
            index = findLookup(view, step.mid(1).toInt(), why);
            if (!index.isValid())
                return {};
        }
        // Children hang off column 0; only the last step uses the column that was asked for.
        const bool columnGiven = depth + 1 == path.size() && !isRow(handle);
        if (found && !columnGiven)
            continue;
        const QModelIndex parent = found   ? index.parent()
                                   : depth ? index.siblingAtColumn(0)
                                           : view->rootIndex();
        const int row = found ? index.row() : position(step);
        const int column = columnGiven ? position(handle.section(PartSeparator, 2, 2)) : 0;
        // A lazy model that was reset has not loaded these children again yet.
        ItemSearch::loadUpTo(model, parent, row);
        // Asked first, because a model's index() may assume that the position exists.
        if (!model->hasIndex(row, column, parent)) {
            *why = outOfRange(model, row, column, parent,
                              depth ? QStringLiteral("the row it is beneath")
                                    : QStringLiteral("the view"));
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
        && isBeneath(followed, view->rootIndex())
        && ItemSearch::Wanted{lookup.text, lookup.contains}.readBy(followed)) {
        return followed;
    }

    // It was removed, filtered out or written over, or its model was reset, which drops every row
    // even when the same ones come straight back. So it is looked for again, just as it was
    // found, and a list that refreshes itself or a filter that is cleared gives it back.
    const QModelIndex found = search(view, lookup.scope, lookup.text, lookup.contains,
                                     QStringLiteral("it"), why);
    if (found.isValid())
        m_lookups[id].index = found;
    return found;
}

QModelIndex ItemHandles::search(QAbstractItemView *view, const QString &scope,
                                const QString &text, bool contains, const QString &within,
                                QString *why)
{
    QModelIndex parent = view->rootIndex();
    if (isItem(scope)) {
        parent = find(view, scope, why).siblingAtColumn(0);
        if (!parent.isValid())
            return {};
    }
    QString stopped;
    const QModelIndex found = m_search.find(view, parent, scope, {text, contains}, &stopped);
    if (!found.isValid()) {
        *why = (contains ? QStringLiteral("no item in %1 contains '%2'")
                         : QStringLiteral("no item in %1 reads '%2'"))
                   .arg(within, text);
        if (!stopped.isEmpty())
            *why += QStringLiteral("; ") + stopped;
    }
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

} // namespace liberaqt
