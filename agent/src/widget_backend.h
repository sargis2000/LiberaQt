// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QList>
#include <QRect>
#include <QVariantList>
#include <QVariantMap>

class QAbstractItemView;
class QAction;
class QComboBox;
class QMenuBar;
class QModelIndex;
class QObject;
class QWidget;
class QPoint;

namespace liberaqt {

class ObjectRegistry;

// QWidget-specific introspection: window enumeration, geometry mapping, actionability, item views.
class WidgetBackend
{
public:
    static QVariantList listWindows(ObjectRegistry &registry);
    static QVariantMap describe(QObject *object, ObjectRegistry &registry);
    // `handle` is the one `root` came from: beneath a row there are only the widgets in it.
    static QVariantMap dumpTree(QObject *root, const QString &handle, ObjectRegistry &registry,
                                int depth, bool visualOnly);

    // The accessibility tree beneath an object: what a screen reader would see.
    //
    // The one general way into a widget that paints its own contents. Qt's accessibility
    // framework exists so such a widget can describe what it drew -- names, roles, and a rect
    // per element -- without exposing any QObjects, which is exactly the situation on a
    // schematic canvas or a chart. Coordinates come back in *screen* space, as QAccessible
    // reports them.
    //
    // Only as good as the widget's own implementation: a widget that implements nothing reports
    // itself and no children, and that is a real answer rather than a failure.
    static QVariantMap accessibleTree(QObject *object, int depth);

    // Empty string means "actionable". Otherwise a human-readable reason, which becomes the
    // NotActionableError message on the Python side. With `nativeInput` the check also demands
    // the object be *reachable* -- not behind a modal dialog, not covered by another widget,
    // not parked outside its window -- naming what is in the way, because that is usually the
    // actual bug the test found. Synthetic delivery skips those, deliberately: bypassing them
    // is what it is for. `handle` is the one the object came from, since for a row or a cell the
    // point to reach is on the item.
    static QString actionabilityProblem(QObject *object, const QString &handle,
                                        const ObjectRegistry &registry, bool nativeInput = false);

    // Centre of the object in window coordinates, adjusted if the centre is obscured.
    static bool interactionPoint(QObject *object, QPoint *out);

    // Read a model-backed view's contents: {"rows": [{header: value, ...}, ...]}. Given a row's
    // handle -- the call was chained off a row -- the rows are that row's children.
    static QVariantMap modelData(QObject *object, const QString &handle,
                                 const ObjectRegistry &registry, int maxRows = -1);

    // Synthetic invoke targets, named with a "__" prefix by convention.
    //
    // Some operations tests need are plain public functions rather than slots, so moc never sees
    // them and object.invoke cannot reach them however they are spelled. Rather than widen the
    // command surface for each one, they are exposed as named operations here.
    static QVariant synthetic(QObject *object, const QString &name, const QVariantList &args);

    // ---------------------------------------------------------------- item views
    //
    // Rows and cells are not QObjects, so they are named by handles that ObjectRegistry resolves
    // to their view (see ItemHandles). Every command takes one: clicking it clicks the item,
    // describing it describes the item, and one whose item has gone is `stale`.
    static QVariantMap itemRect(QObject *object, const QVariantMap &params,
                                ObjectRegistry &registry);
    static QVariantMap selectItem(QObject *object, const QVariantMap &params,
                                  const ObjectRegistry &registry);
    // Scrolls an item into view and gives the middle of what then shows of it, in the coordinates
    // of the view's viewport. False when nothing does. For a view that has no handle: a combo
    // box's popup.
    static bool itemPoint(QAbstractItemView *view, const QModelIndex &index, QPoint *out);
    static QVariantMap tabSelect(QObject *object, const QVariantMap &params);

    // What a combo box offers (kind "options") or a tab bar's tabs (kind "tabs"), read rather
    // than clicked: both hold their entries while closed. In index order, so entry i is what
    // select_option(index=i) / select_tab(index=i) chooses: {"entries": [{text, enabled,
    // current, ...}]}.
    static QVariantMap entries(QObject *object, const QString &kind);

    // The hyperlinks in a rich-text view (QTextEdit, QTextBrowser), in document order, each with
    // the point a user would click to follow it, in the view's own coordinates:
    // {"links": [{href, text, x, y, visible}]}. A link has no widget of its own, so this is the
    // only way to aim at one. With `reveal` >= 0, link `reveal` is first scrolled into view, as
    // a user would scroll to it; the coordinates returned are the ones after scrolling.
    static QVariantMap links(QObject *object, int reveal);

    // Where input meant for a handle goes, in its object's coordinates: the middle of it, or the
    // point `pos` when the caller names one. A row or a cell is scrolled into view, and is itself
    // what both are measured in -- never the view, where the same point is on another row.
    // Throws `not_actionable` when the item does not show there.
    static bool interactionPointFor(QObject *object, const QString &handle,
                                    const ObjectRegistry &registry, const QVariant &pos,
                                    QPoint *out);

    // The middle of a handle's object, row or cell as the view stands: false when it does not show
    // there. For the second of two items that have to be in view together.
    static bool pointWithoutScrolling(QObject *object, const QString &handle,
                                      const ObjectRegistry &registry, QPoint *out);

    // The part of its view's viewport that a row or a cell takes up, once scrolled into view: a
    // row is every cell of it, not only the one it was found by. Throws `not_actionable` when it
    // has no place there.
    static QRect shownItem(QObject *object, const QString &handle,
                           const ObjectRegistry &registry);

    // The widgets a view shows inside a row, or in the rows beneath it: what setCellWidget(),
    // setItemWidget() or an open editor put there. A search chained off a row looks in these.
    static QList<QObject *> itemWidgets(QObject *object, const QString &handle,
                                        const ObjectRegistry &registry);

    // Where to draw a highlight for a handle: the window to parent the overlay to, and the part
    // of the object that shows, in that window's coordinates. For a row or a cell that is the
    // item rather than the whole view.
    //
    // Throws `not_actionable`, saying why, when no part of the object shows: it is hidden, behind
    // another dock's tab, scrolled out of view, or in a minimized window. A box drawn all the same
    // lands outside the window or around whatever else is in that place. Being disabled, or
    // covered by another widget, is no obstacle: the overlay goes on top of both.
    static QRect highlightTarget(QObject *object, const QString &handle,
                                 const ObjectRegistry &registry, QWidget **topLevel);

    // Describes the row or the cell a handle names, rather than the view it lives in.
    static QVariantMap describeItem(QObject *object, const QString &handle,
                                    ObjectRegistry &registry);

    // ---------------------------------------------------------------- menus
    //
    // The window's menu bar, or a throw when it has none.
    static QMenuBar *menuBarOf(QObject *window);

    // Resolves a "File > Export > PDF..." path from the window's menu bar into the chain of
    // actions it names, one per level -- all of it *before* any menu opens, which is what the
    // probe and the synthetic queued trigger need. The native path deliberately does not use
    // this: menu_walker resolves each level after clicking its menu open, so entries created in
    // aboutToShow are addressable there and only there.
    static QList<QAction *> menuPath(QObject *window, const QVariantMap &params,
                                     QMenuBar **barOut);

    // The row a combo-box selection names, by "text" or "index"/"row", with the available
    // entries in the error when it names none.
    static int comboEntry(QComboBox *combo, const QVariantMap &params);

    // A named clickable sub-part of a widget -- a spin box's "spin_up" / "spin_down" arrows,
    // located through QStyle so the point is right for whatever style the application uses.
    // False when the widget has no such part.
    static bool partPoint(QWidget *widget, const QString &part, QPoint *out);

    // Every Q_PROPERTY the class exposes, so a test can discover what an unfamiliar widget offers.
    static QVariantList listProperties(QObject *object);
};

} // namespace liberaqt
