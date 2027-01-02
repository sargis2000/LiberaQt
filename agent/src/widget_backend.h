// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QByteArray>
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
class QWindow;
class QPoint;

namespace liberaqt {

class ObjectRegistry;

// QWidget-specific introspection: window enumeration, geometry mapping, actionability, item views.
class WidgetBackend
{
public:
    // Every window of the application, in the order in which they first came to be shown: the
    // widget for one that a widget stands in, and the QWindow itself for any other, such as a Qt
    // Quick window. After these come the widgets that never had a window.
    static QList<QObject *> topLevels();

    // The windows on screen, in that order.
    static QVariantList listWindows(ObjectRegistry &registry);

    // Whether an object is shown, as far as its own window can tell: not hidden, and not cut down
    // to nothing by what it is drawn in, as a dock behind another one's tab, a pane that is folded
    // away and a widget without a size are. Qt's isVisible() is true for all of these. One that is
    // only scrolled out of view is shown: it is where a user would look for it.
    static bool isShown(const QObject *object);

    // Whether an object shows something else in place of what is typed into it, as a password
    // field does. What is in it must not get into a log.
    static bool isSecret(const QObject *object);
    // Whether reading one of its properties gives that away.
    static bool isSecret(const QObject *object, const QByteArray &property);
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
    // not scrolled away or parked outside its window -- naming what is in the way, because that
    // is usually the actual bug the test found. Synthetic delivery skips those, deliberately:
    // bypassing them is what it is for. `params` are those of inputPoint(), because the point to
    // reach is the one the input goes to.
    static QString actionabilityProblem(QObject *object, const QVariantMap &params,
                                        const ObjectRegistry &registry, bool nativeInput = false);

    // Why a user could not click a widget at a point, given in its own coordinates; empty when
    // they could.
    static QString clickProblem(QWidget *widget, const QPoint &point);
    // Of that, only whether the point shows, and is not covered by another widget.
    static QString reachProblem(QWidget *widget, const QPoint &point);
    // Why a user could not drop something there. A disabled widget is no obstacle, and neither is
    // the widget that is dragged.
    static QString dropProblem(QWidget *widget, const QPoint &point, const QWidget *dragged);

    // Whether a modal window keeps input away from this one. A window that was opened from the
    // modal one is not behind it.
    static bool isBehindModal(const QWindow *window);
    // Says which one does, or nothing. Qt drops input past it without a word.
    static QString modalProblem(const QWindow *window);
    // The same for a widget, which gets its input all the same while it is in an open popup.
    static QString modalProblem(const QWidget *widget);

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
    // command surface for each one, they are exposed as named operations here. `handle` is the
    // one the object came from, which may be that of a row or a cell in it.
    static QVariant synthetic(QObject *object, const QString &name, const QString &handle,
                              const ObjectRegistry &registry);

    // ---------------------------------------------------------------- item views
    //
    // Rows and cells are not QObjects, so they are named by handles that ObjectRegistry resolves
    // to their view (see ItemHandles). Every command takes one: clicking it clicks the item,
    // describing it describes the item, and one whose item has gone is `stale`.
    //
    // A text that several rows read is `ambiguous`, unless `nth` says which of them is meant,
    // counted from 0 in the order the view shows them in, or from the end if it is negative. With
    // `all`, itemRect() gives what it says of one item for each of them, up to `limit`, and their
    // `total`, which may be 0.
    //
    // Input scrolls its item into view first, which opens the branches it is in. Looking an item
    // up and describing it do only if `reveal` says so.
    static QVariantMap itemRect(QObject *object, const QVariantMap &params,
                                ObjectRegistry &registry);
    // Throws `not_actionable` for an item that is disabled. A click on one does nothing.
    static void requireEnabledItem(const QModelIndex &item);
    static QVariantMap selectItem(QObject *object, const QVariantMap &params,
                                  const ObjectRegistry &registry);
    // Scrolls an item into view and gives what then shows of it, in the coordinates of the view's
    // viewport. Empty when nothing does. For a view that has no handle: a combo box's popup.
    static QRect revealItem(QAbstractItemView *view, const QModelIndex &index);
    // Where the header of a column is, once the view has been scrolled sideways to it: the handle
    // of the widget that shows it, and the part it takes up there, in that widget's coordinates.
    static QVariantMap headerRect(QObject *object, const QVariantMap &params,
                                  ObjectRegistry &registry);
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

    // Where the input that a command's parameters describe goes, in the widget's coordinates: a
    // `part` that partPoint() knows, or what interactionPointFor() makes of `handle` and `pos`.
    static QPoint inputPoint(QWidget *widget, const QVariantMap &params,
                             const ObjectRegistry &registry);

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

    // The widget inside a row or a cell that its window gives the keys to: the editor that is open
    // there, as a rule. Null when none of them has the focus.
    static QWidget *itemEditor(QObject *object, const QString &handle,
                               const ObjectRegistry &registry);

    // The widget that keys meant for a row or a cell go to: its editor, or its view, which gives
    // them to its current row or cell. So this throws `not_actionable` for one that is not that.
    static QWidget *itemKeyWidget(QObject *object, const QString &handle,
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

    // Describes the row or the cell that `handle` names, rather than the view it lives in.
    static QVariantMap describeItem(QObject *object, const QVariantMap &params,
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
    // entries in the error when it names none. A disabled one is refused, and so is a text that
    // several entries read.
    static int comboEntry(QComboBox *combo, const QVariantMap &params);

    // Why a click on such a part would do nothing, or nothing: a spin box at the end of its range
    // has the arrow that leads on switched off.
    static QString partProblem(QWidget *widget, const QString &part);

    // A named clickable sub-part of a widget -- a spin box's "spin_up" / "spin_down" arrows, a
    // combo box's "combo_arrow" -- located through QStyle so the point is right for whatever
    // style the application uses. False when the widget has no such part.
    static bool partPoint(QWidget *widget, const QString &part, QPoint *out);

    // Every Q_PROPERTY the class exposes, so a test can discover what an unfamiliar widget offers.
    static QVariantList listProperties(QObject *object);
};

} // namespace liberaqt
