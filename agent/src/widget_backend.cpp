// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "widget_backend.h"

#include "dispatcher.h"
#include "input_synth.h"
#include "item_handles.h"
#include "object_registry.h"
#include "selector_engine.h"

#include <QAccessible>
#include <QAccessibleInterface>
#ifdef LIBERAQT_HAVE_QUICK
#  include "quick_backend.h"
#endif
#include "value_codec.h"

#include <QAbstractItemModel>
#include <QAbstractItemView>
#include <QAbstractScrollArea>
#include <QAbstractSpinBox>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDockWidget>
#include <QGroupBox>
#include <QHeaderView>
#include <QMainWindow>
#include <QRadioButton>
#include <QStyleOptionButton>
#include <QItemSelectionModel>
#include <QMenu>
#include <QMenuBar>
#include <QMetaObject>
#include <QMetaProperty>
#include <QScrollArea>
#include <QStyle>
#include <QStyleOptionComboBox>
#include <QStyleOptionGroupBox>
#include <QStyleOptionSpinBox>
#include <QStyleOptionViewItem>
#include <QTabBar>
#include <QTableView>
#include <QTabWidget>
#include <QTreeView>
#include <QGuiApplication>
#include <QRect>
#include <QPoint>
#include <QSet>
#include <QWidget>
#include <QVector>
#include <QTextEdit>
#include <QTextDocument>
#include <QTextCursor>
#include <QTextBlock>
#include <QScrollBar>
#include <QWindow>

#include <algorithm>
#include <optional>

namespace liberaqt {

QVariantList WidgetBackend::listWindows(ObjectRegistry &registry)
{
    QVariantList out;
    const auto widgets = QApplication::topLevelWidgets();
    for (QWidget *widget : widgets) {
        if (!widget->isVisible())
            continue;
        QVariantMap entry;
        entry.insert(QStringLiteral("handle"), registry.handleFor(widget));
        entry.insert(QStringLiteral("title"), widget->windowTitle());
        entry.insert(QStringLiteral("window_type"), QStringLiteral("widget"));
        entry.insert(QStringLiteral("active"), widget->isActiveWindow());
        const QRect g = widget->geometry();
        entry.insert(QStringLiteral("geometry"),
                     QVariantList{g.x(), g.y(), g.width(), g.height()});
        out.append(entry);
    }

    // Quick-only applications have no top-level widgets at all.
    const auto windows = QGuiApplication::topLevelWindows();
    for (QWindow *window : windows) {
        if (!window->isVisible())
            continue;
        if (QWidget::find(window->winId()))
            continue; // backing window of a QWidget, already reported above
        QVariantMap entry;
        entry.insert(QStringLiteral("handle"), registry.handleFor(window));
        entry.insert(QStringLiteral("title"), window->title());
        entry.insert(QStringLiteral("window_type"), QStringLiteral("quick"));
        entry.insert(QStringLiteral("active"), window->isActive());
        const QRect g = window->geometry();
        entry.insert(QStringLiteral("geometry"),
                     QVariantList{g.x(), g.y(), g.width(), g.height()});
        out.append(entry);
    }
    return out;
}

QVariant WidgetBackend::synthetic(QObject *object, const QString &name, const QString &handle,
                                  const ObjectRegistry &registry)
{
    QVariantMap out;
    out.insert(QStringLiteral("value"), QVariant());

    if (name == QLatin1String("__activate")) {
        // QWidget::activateWindow and QWindow::requestActivate ask the window manager to focus
        // the window; raise() reorders it locally. Tests generally want both.
        if (auto *widget = qobject_cast<QWidget *>(object)) {
            widget->raise();
            widget->activateWindow();
            return out;
        }
        if (auto *window = qobject_cast<QWindow *>(object)) {
            window->raise();
            window->requestActivate();
            return out;
        }
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is not a window, so it cannot be activated")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }

    if (name == QLatin1String("__scroll_into_view")) {
        auto *widget = qobject_cast<QWidget *>(object);
        if (!widget) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("%1 is not a widget, so it cannot be scrolled to")
                                   .arg(QString::fromUtf8(object->metaObject()->className())));
        }
        // A row or a cell is scrolled to within its view first, and from there on it is that part
        // of the view which has to show.
        bool scrolled = false;
        QRect part;
        if (ItemHandles::isItem(handle)) {
            part = shownItem(object, handle, registry);
            part.moveTopLeft(qobject_cast<QAbstractItemView *>(object)->viewport()->mapTo(
                widget, part.topLeft()));
            scrolled = true;
        }
        // Every scroll area on the way up gets asked, innermost first, because the target can be
        // nested -- a field inside a form inside a scrolled page.
        bool sawForeignArea = false;
        for (QWidget *parent = widget->parentWidget(); parent;
             parent = parent->parentWidget()) {
            if (auto *area = qobject_cast<QScrollArea *>(parent)) {
                if (part.isEmpty()) {
                    area->ensureWidgetVisible(widget);
                } else {
                    const QPoint middle = widget->mapTo(area->widget(), part.center());
                    area->ensureVisible(middle.x(), middle.y(), part.width() / 2,
                                        part.height() / 2);
                }
                scrolled = true;
            } else if (qobject_cast<QAbstractScrollArea *>(parent)) {
                sawForeignArea = true;
            }
        }
        if (!scrolled && sawForeignArea) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("the ancestor scroll area is not a QScrollArea; "
                                              "scroll it with wheel(), or address items through "
                                              "row()/cell(), which scroll their own view"));
        }
        out.insert(QStringLiteral("scrolled"), scrolled);
        return out;
    }

    throw CommandError(ErrorCode::Unsupported,
                       QStringLiteral("unknown synthetic method '%1'").arg(name));
}

namespace {

// Whether a parameter was given. The client sends the ones it leaves out as null.
bool given(const QVariant &param)
{
    return param.isValid() && !param.isNull();
}

QAbstractItemView *asView(QObject *object)
{
    auto *view = qobject_cast<QAbstractItemView *>(object);
    if (!view) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is not an item view")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }
    if (!view->model())
        throw CommandError(ErrorCode::Unsupported, QStringLiteral("the view has no model"));
    return view;
}

// What a command looks beneath: a row, when the call was chained off one -- the children of
// `view.item("Arithmetic")` are what its to_records() reads -- or else what the view shows, which
// need not be all of its model (see ItemHandles).
QModelIndex scopeOf(const QAbstractItemView *view, const QString &handle,
                    const ObjectRegistry &registry)
{
    // Children hang off column 0, whichever cell of the row the handle names.
    return ItemHandles::isItem(handle) ? registry.item(handle).siblingAtColumn(0)
                                       : view->rootIndex();
}

// What the columns of a view are called: by their captions, or by their zero-based numbers where
// they have none. Each name stands for one column. Where several have the same caption the first
// keeps it, and each later one gets its number too, as in "Name [2]": under one name, a record
// had only the last of them.
QStringList columnNames(const QAbstractItemView *view)
{
    const QAbstractItemModel *model = view->model();
    const int columns = model->columnCount(view->rootIndex());
    QStringList names;
    names.reserve(columns);
    QSet<QString> taken;
    for (int c = 0; c < columns; ++c) {
        const QVariant raw = model->headerData(c, Qt::Horizontal, Qt::DisplayRole);
        QString name = raw.toString();
        // QAbstractItemModel's *default* headerData returns the 1-based section number as an
        // int, so a model that sets no headers -- most QListViews, any bare QStandardItemModel
        // -- yields "1", "2", ... That is never what a caller means by a column key, it is
        // never empty so the fallback below could not fire, and it disagreed with cell(row,
        // column), which is 0-based. The int type is what distinguishes Qt's default from a
        // model that genuinely captions a column "1".
        const bool qtDefault = raw.userType() == QMetaType::Int && raw.toInt() == c + 1;
        if (name.isEmpty() || qtDefault)
            name = QString::number(c);
        while (taken.contains(name))
            name = QStringLiteral("%1 [%2]").arg(name, QString::number(c));
        taken.insert(name);
        names.append(name);
    }
    return names;
}

} // namespace

QVariantMap WidgetBackend::modelData(QObject *object, const QString &handle,
                                     const ObjectRegistry &registry, int maxRows)
{
    const QAbstractItemView *view = asView(object);
    QAbstractItemModel *model = view->model();
    const QStringList headers = columnNames(view);
    const QModelIndex parent = scopeOf(view, handle, registry);
    // The view has seen to the rows it shows, but not to those beneath a row it has not opened.
    if (ItemHandles::isItem(handle) && model->canFetchMore(parent))
        model->fetchMore(parent);
    int rowCount = model->rowCount(parent);
    if (maxRows >= 0 && maxRows < rowCount)
        rowCount = maxRows;

    QVariantList rows;
    for (int r = 0; r < rowCount; ++r) {
        QVariantMap row;
        for (int c = 0; c < headers.size(); ++c) {
            // Beneath a row there can be fewer columns than the view has.
            const QVariant value = model->hasIndex(r, c, parent)
                                       ? model->index(r, c, parent).data(Qt::DisplayRole)
                                       : QVariant();
            row.insert(headers.at(c), ValueCodec::encode(value));
        }
        rows.append(row);
    }

    QVariantMap out;
    out.insert(QStringLiteral("rows"), rows);
    out.insert(QStringLiteral("headers"), QVariant(headers));
    return out;
}

namespace {

void insertCheckState(QVariantMap &info, Qt::CheckState state)
{
    info.insert(QStringLiteral("checked"), state == Qt::Checked);
    if (state == Qt::PartiallyChecked)
        info.insert(QStringLiteral("partially_checked"), true);
}

} // namespace

QVariantMap WidgetBackend::describe(QObject *object, ObjectRegistry &registry)
{
    QVariantMap info;
    info.insert(QStringLiteral("handle"), registry.handleFor(object));
    info.insert(QStringLiteral("class"), QString::fromUtf8(object->metaObject()->className()));
    info.insert(QStringLiteral("objectName"), object->objectName());
    info.insert(QStringLiteral("text"), SelectorEngine::displayText(object));

    // window_type was only ever sent by window.list, but Window.kind reads object.info -- so it
    // fell back to its default and reported every window as a widget, including a QQuickView.
    if (object->isWindowType() || (qobject_cast<QWidget *>(object)
                                   && qobject_cast<QWidget *>(object)->isWindow())) {
        info.insert(QStringLiteral("window_type"),
                    qobject_cast<QWidget *>(object) ? QStringLiteral("widget")
                                                    : QStringLiteral("quick"));
    }

    if (auto *widget = qobject_cast<QWidget *>(object)) {
        const QRect g = widget->geometry();
        info.insert(QStringLiteral("geometry"),
                    QVariantList{g.x(), g.y(), g.width(), g.height()});
        info.insert(QStringLiteral("visible"), widget->isVisible());
        info.insert(QStringLiteral("enabled"), widget->isEnabled());
        info.insert(QStringLiteral("focused"), widget->hasFocus());
        info.insert(QStringLiteral("title"), widget->windowTitle());
        info.insert(QStringLiteral("active"), widget->isActiveWindow());
    } else if (auto *window = qobject_cast<QWindow *>(object)) {
        const QRect g = window->geometry();
        info.insert(QStringLiteral("geometry"),
                    QVariantList{g.x(), g.y(), g.width(), g.height()});
        info.insert(QStringLiteral("visible"), window->isVisible());
        info.insert(QStringLiteral("enabled"), true);
        info.insert(QStringLiteral("title"), window->title());
        info.insert(QStringLiteral("active"), window->isActive());
    } else {
        info.insert(QStringLiteral("visible"), object->property("visible"));
        info.insert(QStringLiteral("enabled"), object->property("enabled"));
    }

    if (const auto state = SelectorEngine::checkState(object))
        insertCheckState(info, *state);
    const QVariant value = object->property("value");
    if (value.isValid())
        info.insert(QStringLiteral("value"), value);

    return info;
}

namespace {

QString describeCulprit(const QWidget *culprit)
{
    const QString name = culprit->objectName();
    const QString cls = QString::fromUtf8(culprit->metaObject()->className());
    return name.isEmpty() ? cls : QStringLiteral("%1 '%2'").arg(cls, name);
}

// For a widget that answers isVisible() and lies outside its window all the same. Qt parks a
// tabified dock's inactive pages at negative coordinates; no user can see or click them, and the
// tab that brings one back carries the dock's title, so that is what to name.
QString outsideWindowProblem(QWidget *widget)
{
    for (QWidget *at = widget; at && !at->isWindow(); at = at->parentWidget()) {
        auto *dock = qobject_cast<QDockWidget *>(at);
        auto *main = dock ? qobject_cast<QMainWindow *>(dock->parentWidget()) : nullptr;
        if (main && !main->rect().intersects(dock->geometry())
            && !main->tabifiedDockWidgets(dock).isEmpty()) {
            return QStringLiteral("the widget lies outside its window's on-screen area: it is in "
                                  "the dock '%1', whose tab is not current")
                .arg(dock->windowTitle());
        }
    }
    return QStringLiteral("the widget lies outside its window's on-screen area "
                          "(is it in a dock whose tab is not current?)");
}

// The part of `rect`, given in the coordinates of `widget`, that is left once everything it is
// drawn inside has cut it down, in the window's coordinates. Empty when nothing is left, and
// `cutBy` is then the ancestor that took the last of it.
QRect shownPart(QWidget *widget, QRect rect, QWidget **cutBy)
{
    QWidget *at = widget;
    rect &= at->rect();
    while (!rect.isEmpty() && !at->isWindow() && at->parentWidget()) {
        rect.translate(at->pos());
        at = at->parentWidget();
        rect &= at->rect();
    }
    *cutBy = at;
    return rect;
}

// Why nothing of a widget that answers isVisible() shows, given what shownPart() found.
QString nothingShowsProblem(QWidget *widget, QWidget *cutBy)
{
    if (cutBy->isWindow())
        return outsideWindowProblem(widget);
    auto *area = qobject_cast<QAbstractScrollArea *>(cutBy->parentWidget());
    if (area && area->viewport() == cutBy) {
        const QString hint = qobject_cast<QScrollArea *>(area)
                                 ? QStringLiteral("; scroll_into_view() brings it back")
                                 : QString();
        return QStringLiteral("the widget is scrolled out of view in %1%2")
            .arg(describeCulprit(area), hint);
    }
    return QStringLiteral("the widget lies outside %1, which it is drawn in")
        .arg(describeCulprit(cutBy));
}

// The modal dialog that keeps input from a widget, or nothing.
//
// A modal dialog disables input to every other window, and Qt drops native events aimed past it.
// Reporting which dialog beats reporting nothing while the click quietly vanishes: an unexpected
// modal is Libero's favourite failure mode.
//
// ...unless the target is inside the active popup. Qt routes input to a popup ahead of everything
// else, which is exactly how a combo box list or a completer dropdown stays usable while a modal
// dialog is up. Found on Libero: the Import Files dialog is modal and its completer dropdown is a
// separate top-level popup, so the test below called a dropdown entry unreachable when a user can
// plainly click it.
QString modalProblem(const QWidget *widget)
{
    const QWidget *popup = QApplication::activePopupWidget();
    if (popup && (popup == widget || popup == widget->window() || popup->isAncestorOf(widget)))
        return {};
    const QWidget *modal = QApplication::activeModalWidget();
    if (!modal || !WidgetBackend::isBehindModal(widget->window()->windowHandle()))
        return {};
    const QString title = modal->windowTitle();
    return QStringLiteral("input is blocked by the modal dialog %1 (%2)")
        .arg(title.isEmpty() ? QStringLiteral("<untitled>") : QStringLiteral("'%1'").arg(title),
             describeCulprit(modal));
}

} // namespace

bool WidgetBackend::isBehindModal(const QWindow *window)
{
    const QWindow *modal = QGuiApplication::modalWindow();
    return modal && window && modal != window
           && !modal->isAncestorOf(window, QWindow::IncludeTransients);
}

namespace {

// The widget that would receive a click at a point of another one instead of it, or none.
const QWidget *coverOf(const QWidget *widget, const QPoint &point)
{
    // Same-window only, which is the deliberate limit: childAt() is pure widget-tree arithmetic,
    // whereas asking the window system drags every OTHER application's windows into the answer --
    // and an application under test is routinely covered by a terminal without being any less
    // drivable.
    const QWidget *top = widget->window();
    const QWidget *hit = top->childAt(widget->mapTo(top, point));
    if (!hit || hit == widget || widget->isAncestorOf(hit) || hit->isAncestorOf(widget))
        return nullptr;
    return hit;
}

} // namespace

QString WidgetBackend::reachProblem(QWidget *widget, const QPoint &point)
{
    if (!widget->rect().contains(point)) {
        return QStringLiteral("the point (%1, %2) is outside the widget, which is %3 x %4")
            .arg(point.x()).arg(point.y()).arg(widget->width()).arg(widget->height());
    }
    QWidget *cutBy = nullptr;
    if (shownPart(widget, QRect(point, QSize(1, 1)), &cutBy).isEmpty())
        return nothingShowsProblem(widget, cutBy);
    const QWidget *cover = coverOf(widget, point);
    return cover ? QStringLiteral("the widget's interaction point is covered by %1")
                       .arg(describeCulprit(cover))
                 : QString();
}

QString WidgetBackend::dropProblem(QWidget *widget, const QPoint &point, const QWidget *dragged)
{
    if (!widget->isVisible())
        return QStringLiteral("it is hidden");
    const QString blocked = modalProblem(widget);
    if (!blocked.isEmpty())
        return blocked;
    const QWidget *cover = widget->rect().contains(point) ? coverOf(widget, point) : nullptr;
    if (cover && (cover == dragged || dragged->isAncestorOf(cover)))
        return {};
    return reachProblem(widget, point);
}

QString WidgetBackend::clickProblem(QWidget *widget, const QPoint &point)
{
    if (!widget->isVisible())
        return QStringLiteral("it is hidden");
    if (!widget->isEnabled())
        return QStringLiteral("it is disabled");
    const QString blocked = modalProblem(widget);
    return blocked.isEmpty() ? reachProblem(widget, point) : blocked;
}

QString WidgetBackend::actionabilityProblem(QObject *object, const QVariantMap &params,
                                            const ObjectRegistry &registry, bool nativeInput)
{
    auto *widget = qobject_cast<QWidget *>(object);
    if (!widget) {
        const QVariant visible = object->property("visible");
        if (visible.isValid() && !visible.toBool())
            return QStringLiteral("object is not visible");
        const QVariant enabled = object->property("enabled");
        if (enabled.isValid() && !enabled.toBool())
            return QStringLiteral("object is not enabled");
        return {};
    }

    if (!widget->isVisible())
        return QStringLiteral("widget is hidden");
    if (!widget->isEnabled())
        return QStringLiteral("widget is disabled");
    if (widget->size().isEmpty())
        return QStringLiteral("widget has zero size");

    // Reachability, which only real input cares about -- synthetic delivery exists precisely to
    // bypass what follows, so checking it there would break the escape hatch.
    if (!nativeInput)
        return {};

    // The dialog first: working out where an item is scrolls its view, which a user could not do.
    const QString blocked = modalProblem(widget);
    return blocked.isEmpty() ? reachProblem(widget, inputPoint(widget, params, registry))
                             : blocked;
}

bool WidgetBackend::interactionPoint(QObject *object, QPoint *out)
{
    // A checkbox or radio button only reacts over its indicator and label; a layout routinely
    // stretches the widget far wider than that, leaving the geometric centre in a dead zone a
    // user's click would miss too. Aim where the style says the clickable region is. Found by
    // Designer's startup checkbox: 529px wide, ~200px of it clickable.
    if (auto *check = qobject_cast<QCheckBox *>(object)) {
        QStyleOptionButton option;
        option.initFrom(check);
        option.text = check->text();
        *out = check->style()->subElementRect(QStyle::SE_CheckBoxClickRect, &option, check)
                   .center();
        return true;
    }
    if (auto *radio = qobject_cast<QRadioButton *>(object)) {
        QStyleOptionButton option;
        option.initFrom(radio);
        option.text = radio->text();
        *out = radio->style()->subElementRect(QStyle::SE_RadioButtonClickRect, &option, radio)
                   .center();
        return true;
    }
    // A group box that can be ticked reacts only over its title, and its middle is whatever the
    // group holds. So check() clicked there, ticked nothing and reported success. Found on
    // Libero's oscillator configurator, whose three oscillators are each such a group.
    if (auto *group = qobject_cast<QGroupBox *>(object); group && group->isCheckable()) {
        QStyleOptionGroupBox option;
        option.initFrom(group);
        option.text = group->title();
        option.textAlignment = Qt::Alignment(group->alignment());
        option.lineWidth = 1;
        option.subControls = QStyle::SC_GroupBoxFrame | QStyle::SC_GroupBoxCheckBox;
        if (!group->title().isEmpty())
            option.subControls |= QStyle::SC_GroupBoxLabel;
        if (group->isFlat())
            option.features |= QStyleOptionFrame::Flat;
        *out = group->style()->subControlRect(QStyle::CC_GroupBox, &option,
                                              QStyle::SC_GroupBoxCheckBox, group)
                   .center();
        return true;
    }
    if (auto *widget = qobject_cast<QWidget *>(object)) {
        *out = widget->rect().center();
        return true;
    }
    if (auto *window = qobject_cast<QWindow *>(object)) {
        *out = QPoint(window->width() / 2, window->height() / 2);
        return true;
    }
    // TODO(m2): QQuickItem -> mapToScene(boundingRect().center())
    return false;
}

namespace {

// What counts as "visual" for a tree dump: something a user could actually see.
bool isVisualObject(QObject *object)
{
    if (qobject_cast<QWidget *>(object) || qobject_cast<QWindow *>(object))
        return true;
#ifdef LIBERAQT_HAVE_QUICK
    if (QuickBackend::isItem(object))
        return true;
#endif
    return false;
}

// Whether an object's text is a value the user enters or picks rather than a caption. Such a
// text changes the moment a test types into the widget or picks another entry, so a selector
// built from it cannot find the widget again. Asked by inheritance, so an application's own
// subclass of a line edit (Libero's are namespaced) counts as one.
bool isInput(const QObject *object)
{
    for (const char *type : {"QLineEdit", "QAbstractSpinBox", "QTextEdit", "QPlainTextEdit",
                             "QComboBox", "QKeySequenceEdit"}) {
        if (object->inherits(type))
            return true;
    }
    return false;
}

// What a tree dump says about one object: everything a selector is built from, and what
// `liberaqt inspect` needs to rank them. The optional fields are sent only when they say
// something, which keeps the dump of a large application small.
void describeNode(QObject *object, ObjectRegistry &registry, QVariantMap &node)
{
    node.insert(QStringLiteral("handle"), registry.handleFor(object));
    node.insert(QStringLiteral("class"), QString::fromUtf8(object->metaObject()->className()));
    node.insert(QStringLiteral("objectName"), object->objectName());
    node.insert(QStringLiteral("text"), SelectorEngine::displayText(object));
    // What can tell an object apart when its name and caption do not. Read by name, exactly as
    // the engine reads `[toolTip='...']`, so a selector built from what is reported matches.
    for (const char *key : {"placeholderText", "accessibleName", "toolTip"}) {
        const QVariant value = object->property(key);
        if (value.isValid() && value.canConvert<QString>()) {
            const QString text = value.toString();
            if (!text.isEmpty())
                node.insert(QString::fromLatin1(key), text);
        }
    }
    if (isInput(object))
        node.insert(QStringLiteral("input"), true);
    // A closed menu, a page or tab not shown, a dock that is closed: there, and resolvable, but
    // not something a user could click until it is shown.
    const QVariant visible = object->property("visible");
    if (visible.isValid() && !visible.toBool())
        node.insert(QStringLiteral("visible"), false);
}

// The subtrees of `kids`, into `children` while `depth` allows. With `children` null the walk is
// past the depth limit: it reports nothing, but what it reaches still counts as seen.
//
// `kids` come from the same enumeration object.find uses, which is the whole fix for QML: this
// walked raw children() and so never stepped from a QQuickWindow into its contentItem, while
// find() -- going through visualChildren() -- always did. That is why `liberaqt inspect` reported
// "no objects found" for a Quick window that object.find could see 40 objects inside.
void dumpChildren(const QList<QObject *> &kids, ObjectRegistry &registry, int depth,
                  bool visualOnly, QSet<QObject *> &seen, QVariantList *children)
{
    for (QObject *child : kids) {
        // dumpTree does not go through matchesStep, so it repeats the exclusion itself.
        if (child->property(LIBERAQT_INTERNAL_PROPERTY).toBool())
            continue;
        // A QQuickItem is neither a QWidget nor a QWindow, so the old test dropped every one of
        // them even once the walk reached them.
        if (visualOnly && !isVisualObject(child))
            continue;
        // Listed once, where the walk first reaches it, as object.find collects it: a Qt Quick
        // item whose visual parent is not its QObject parent is a child of both, and Qt's
        // Layouts example dumped 417 nodes for 123 objects.
        if (seen.contains(child))
            continue;
        seen.insert(child);
        const auto grandKids = SelectorEngine::visualChildren(child);
        if (!children) {
            dumpChildren(grandKids, registry, -1, visualOnly, seen, nullptr);
            continue;
        }
        QVariantMap node;
        describeNode(child, registry, node);
        const int below = depth > 0 ? depth - 1 : -1;
        if (below == 0) {
            dumpChildren(grandKids, registry, -1, visualOnly, seen, nullptr);
        } else {
            QVariantList grandChildren;
            dumpChildren(grandKids, registry, below, visualOnly, seen, &grandChildren);
            node.insert(QStringLiteral("children"), grandChildren);
        }
        children->append(node);
    }
}

} // namespace

QVariantMap WidgetBackend::dumpTree(QObject *root, const QString &handle,
                                    ObjectRegistry &registry, int depth, bool visualOnly)
{
    QVariantMap node;
    if (!root)
        return node;
    describeNode(root, registry, node);
    const bool item = ItemHandles::isItem(handle);
    if (item) {
        node.insert(QStringLiteral("handle"), handle);
        node.insert(QStringLiteral("text"), registry.item(handle).data().toString());
    }
    if (depth == 0)
        return node;

    // Past the depth limit the walk carries on, reporting nothing, so that each object is placed
    // where the whole tree places it. Stopping there would leave an object first reached past
    // the limit unseen, to be listed on a later, shallower path the whole tree does not put it
    // on, and a limited dump would no longer be the top of the full one.
    QSet<QObject *> seen{root};
    QVariantList children;
    dumpChildren(item ? itemWidgets(root, handle, registry)
                      : SelectorEngine::visualChildren(root),
                 registry, depth, visualOnly, seen, &children);
    node.insert(QStringLiteral("children"), children);
    return node;
}

// ---------------------------------------------------------------- item views

namespace {

// Resolves a column given either a number or a header caption, which is how tests usually think
// of one ("the Part Number column", not "column 17"). A caption that is a number, as a year is,
// has to come as a string and is never taken for a position.
int columnFor(const QAbstractItemView *view, const QVariant &column)
{
    if (!given(column))
        return 0;
    if (column.userType() == QMetaType::QString) {
        const QStringList names = columnNames(view);
        const int named = names.indexOf(column.toString());
        if (named < 0) {
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("no column headed '%1'; there is: %2")
                                   .arg(column.toString(), names.join(QStringLiteral(", "))));
        }
        return named;
    }
    // Unchecked, model->index(r, 99) is simply invalid and data() on it is empty, so
    // cell(0, 99).text answered "" forever -- a test that keeps passing after the column
    // it names has gone. The row path already reports this properly; mirror it.
    const int index = column.toInt();
    const int columns = view->model()->columnCount(view->rootIndex());
    if (index < 0 || index >= columns) {
        throw CommandError(ErrorCode::NotFound,
                           QStringLiteral("column %1 is out of range; the view has %2")
                               .arg(index).arg(columns));
    }
    return index;
}

// Whether a command that only reads an item is to scroll to it, which opens the branch it is in
// as well. Looking a row up did, so reading a tree changed it. A client older than this parameter
// counts on it.
bool revealed(const QVariantMap &params)
{
    return params.value(QStringLiteral("reveal"), true).toBool();
}

// row(has_text=) means containing; item(text) and select_item(text=) mean exactly.
bool wantsContaining(const QVariantMap &params)
{
    return params.value(QStringLiteral("match")).toString() == QLatin1String("contains");
}

QModelIndex findIndex(QAbstractItemView *view, const QVariantMap &params,
                      const ObjectRegistry &registry)
{
    const QString handle = params.value(QStringLiteral("handle")).toString();
    const QVariant text = params.value(QStringLiteral("text"));
    const QVariant row = params.value(QStringLiteral("row"));
    const int column = columnFor(view, params.value(QStringLiteral("column")));
    const bool inRow = ItemHandles::isItem(handle);
    const QString within = inRow ? QStringLiteral("that row") : QStringLiteral("the view");

    if (given(text)) {
        QString why;
        const QModelIndex found = registry.items().search(view, handle, text.toString(),
                                                          wantsContaining(params), within, &why);
        if (!found.isValid())
            throw CommandError(ErrorCode::NotFound, why);
        return found;
    }
    if (given(row)) {
        QAbstractItemModel *model = view->model();
        const QModelIndex parent = scopeOf(view, handle, registry);
        ItemSearch::loadUpTo(model, parent, row.toInt());
        if (!model->hasIndex(row.toInt(), column, parent)) {
            throw CommandError(
                ErrorCode::NotFound,
                ItemHandles::outOfRange(model, row.toInt(), column, parent, within));
        }
        return model->index(row.toInt(), column, parent);
    }
    const bool columnAlone = given(params.value(QStringLiteral("column")));
    if (inRow && columnAlone)
        return registry.item(ItemHandles::cellOf(handle, column));

    throw CommandError(ErrorCode::InvalidParams,
                       columnAlone
                           ? QStringLiteral("a column alone is a cell of one row, so ask a row for "
                                            "it, or give the row as well")
                           : QStringLiteral("give either 'text' or 'row' to identify an item"));
}

// Where an item is drawn, in the coordinates of its view's viewport.
struct ItemPlace
{
    // All of it: one cell, or for a row, every cell of the row that shows.
    QRect whole;
    // What input is aimed at: the cell, or for a row, the cell it is reached through. That one's
    // column may be hidden -- tables often hide the column of ids they start with -- and then it
    // is the first cell of the row that does show.
    QRect cell;
};

// Scrolls an item into view. A tree that scrolls by rows knows which ones it shows by counting
// them, and it counts at its end how many there is room for. Where the last rows are lower than
// the others, it takes one below its edge for one that shows, and stays where it is. Libero's
// Catalog did that, and a click on a core had nothing to aim at. Asked for the bottom, it measures.
void scrollIntoView(QAbstractItemView *view, const QModelIndex &index)
{
    view->scrollTo(index, QAbstractItemView::EnsureVisible);
    const QRect rect = view->visualRect(index);
    const int height = view->viewport()->height();
    if (rect.bottom() >= height && rect.height() <= height)
        view->scrollTo(index, QAbstractItemView::PositionAtBottom);
}

// What shows of an item. Its middle is where to click, since the middle of an item that is wider
// than its view lies outside the view.
QRect shownOf(const QAbstractItemView *view, const QRect &item)
{
    return item & view->viewport()->rect();
}

// Scrolls an item into view, unless told not to, and says where it is. Both rects are empty when
// it has no place: its row or its column is hidden.
ItemPlace placeOf(QAbstractItemView *view, const QModelIndex &index, bool wholeRow,
                  bool scroll = true)
{
    // Scrolling first is not optional for input: an off-screen row has no point in the viewport to
    // click, and one in a closed branch has no rect at all until scrolling opens the branch.
    const auto reveal = [view, scroll](const QModelIndex &cell) {
        if (scroll)
            scrollIntoView(view, cell);
        return view->visualRect(cell);
    };
    ItemPlace place;
    place.cell = reveal(index);
    if (!wholeRow) {
        place.whole = place.cell;
        return place;
    }
    const int columns = index.model()->columnCount(index.parent());
    for (int c = 0; place.cell.isEmpty() && c < columns; ++c)
        place.cell = reveal(index.siblingAtColumn(c));
    for (int c = 0; c < columns; ++c) {
        const QRect cell = view->visualRect(index.siblingAtColumn(c));
        if (!cell.isEmpty())
            place.whole |= cell;
    }
    return place;
}

// Where the tick box of an item is, in the coordinates of its view's viewport; empty when it has
// none, or no place. The style is asked with the same question the item's delegate asks when a
// click arrives, because only a click inside this rect ticks: anywhere else in the item, it
// selects the row.
QRect tickBoxOf(const QAbstractItemView *view, const QModelIndex &index)
{
    const QRect cell = view->visualRect(index);
    if (cell.isEmpty() || !index.data(Qt::CheckStateRole).isValid())
        return {};
    QStyleOptionViewItem option;
    option.initFrom(view);
    option.widget = view;
    option.index = index;
    option.rect = cell;
    option.features = QStyleOptionViewItem::HasCheckIndicator;
    return view->style()->subElementRect(QStyle::SE_ItemViewItemCheckIndicator, &option, view);
}

CommandError noPlaceError()
{
    return CommandError(ErrorCode::NotActionable,
                        QStringLiteral("the item has no place in its view "
                                       "(is its row or column hidden?)"));
}

// The point of an item to click when none is named, in the coordinates of its view's viewport.
QPoint pointToClick(const QAbstractItemView *view, const ItemPlace &place)
{
    if (place.whole.isEmpty())
        throw noPlaceError();
    const QRect shown = shownOf(view, place.cell);
    if (shown.isEmpty()) {
        const QSize size = view->viewport()->size();
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("nothing of the item shows: it is at (%1, %2), and its "
                                          "view shows %3 x %4")
                               .arg(place.cell.x()).arg(place.cell.y())
                               .arg(size.width()).arg(size.height()));
    }
    return shown.center();
}

} // namespace

QRect WidgetBackend::revealItem(QAbstractItemView *view, const QModelIndex &index)
{
    scrollIntoView(view, index);
    return shownOf(view, view->visualRect(index));
}

QVariantMap WidgetBackend::itemRect(QObject *object, const QVariantMap &params,
                                    ObjectRegistry &registry)
{
    QAbstractItemView *view = asView(object);
    const QModelIndex index = findIndex(view, params, registry);

    // The handle keeps what was asked for, because that is what it goes on meaning: a row found
    // by its text, a row at a position, or -- given a column -- one cell.
    const QString scope = params.value(QStringLiteral("handle")).toString();
    const QVariant text = params.value(QStringLiteral("text"));
    const QVariant row = params.value(QStringLiteral("row"));
    const bool wholeRow = !given(params.value(QStringLiteral("column")));
    QString handle;
    if (given(text))
        handle = registry.items().withText(scope, text.toString(), wantsContaining(params), index);
    else if (given(row))
        handle = ItemHandles::at(scope, index.row(), wholeRow ? -1 : index.column());
    else
        handle = ItemHandles::cellOf(scope, index.column());
    const QRect rect = placeOf(view, index, ItemHandles::isRow(handle), revealed(params)).whole;

    QVariantMap out;
    out.insert(QStringLiteral("handle"), handle);
    out.insert(QStringLiteral("row"), index.row());
    out.insert(QStringLiteral("column"), index.column());
    out.insert(QStringLiteral("text"), index.data(Qt::DisplayRole).toString());
    out.insert(QStringLiteral("rect"),
               QVariantList{rect.x(), rect.y(), rect.width(), rect.height()});
    return out;
}

QPoint WidgetBackend::inputPoint(QWidget *widget, const QVariantMap &params,
                                 const ObjectRegistry &registry)
{
    const QVariant pos = params.value(QStringLiteral("pos"));
    const QString part = params.value(QStringLiteral("part")).toString();
    QPoint point;
    if (!part.isEmpty() && !given(pos)) {
        if (!partPoint(widget, part, &point)) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("%1 has no clickable part '%2'")
                                   .arg(QString::fromUtf8(widget->metaObject()->className()),
                                        part));
        }
    } else if (!interactionPointFor(widget, params.value(QStringLiteral("handle")).toString(),
                                    registry, pos, &point)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("cannot compute an interaction point"));
    }
    return point;
}

bool WidgetBackend::interactionPointFor(QObject *object, const QString &handle,
                                        const ObjectRegistry &registry, const QVariant &pos,
                                        QPoint *out)
{
    const bool named = given(pos);
    const QVariantList xy = pos.toList();
    const QPoint offset(xy.value(0).toInt(), xy.value(1).toInt());

    const QModelIndex index = registry.item(handle);
    if (!index.isValid()) {
        if (!named)
            return interactionPoint(object, out);
        *out = offset;
        return true;
    }

    // Never the view's own centre, or a point counted from the view's corner: what is there is
    // another row, and the click used to select it.
    QAbstractItemView *view = asView(object);
    const ItemPlace place = placeOf(view, index, ItemHandles::isRow(handle));
    if (place.whole.isEmpty())
        throw noPlaceError();
    const QPoint point =
        named ? place.whole.topLeft() + offset : pointToClick(view, place);
    if (!shownOf(view, place.whole).contains(point)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the item does not show at (%1, %2) from its corner; it "
                                          "is %3 x %4")
                               .arg(point.x() - place.whole.x())
                               .arg(point.y() - place.whole.y())
                               .arg(place.whole.width())
                               .arg(place.whole.height()));
    }
    // Mapped out of the viewport, because the view is the widget the point is given to.
    *out = view->viewport()->mapTo(view, point);
    return true;
}

bool WidgetBackend::pointWithoutScrolling(QObject *object, const QString &handle,
                                          const ObjectRegistry &registry, QPoint *out)
{
    const QModelIndex index = registry.item(handle);
    if (!index.isValid())
        return interactionPoint(object, out);
    QAbstractItemView *view = asView(object);
    const ItemPlace place = placeOf(view, index, ItemHandles::isRow(handle), false);
    const QRect shown = shownOf(view, place.cell);
    *out = view->viewport()->mapTo(view, shown.center());
    return !shown.isEmpty();
}

QRect WidgetBackend::shownItem(QObject *object, const QString &handle,
                               const ObjectRegistry &registry)
{
    QAbstractItemView *view = asView(object);
    const QRect shown =
        shownOf(view, placeOf(view, registry.item(handle), ItemHandles::isRow(handle)).whole);
    if (shown.isEmpty())
        throw noPlaceError();
    return shown;
}

QList<QObject *> WidgetBackend::itemWidgets(QObject *object, const QString &handle,
                                            const ObjectRegistry &registry)
{
    QAbstractItemView *view = asView(object);
    const QModelIndex item = registry.item(handle);
    // Nearly every view has none, and walking a model to find that out would not be free.
    const QObjectList inView = view->viewport()->children();
    auto left = std::count_if(inView.cbegin(), inView.cend(),
                              [](const QObject *child) { return child->isWidgetType(); });

    QList<QObject *> widgets;
    const auto collect = [&](const QModelIndex &cell) {
        if (QWidget *widget = view->indexWidget(cell)) {
            widgets.append(widget);
            --left;
        }
    };
    if (!ItemHandles::isRow(handle)) {
        collect(item);
        return widgets;
    }
    // The row, then the rows beneath it: chaining off a row is the way down a tree.
    QList<QModelIndex> rows{item.siblingAtColumn(0)};
    while (!rows.isEmpty() && left > 0) {
        const QModelIndex row = rows.takeFirst();
        const QAbstractItemModel *model = row.model();
        for (int c = 0; c < model->columnCount(row.parent()); ++c)
            collect(row.siblingAtColumn(c));
        for (int r = model->rowCount(row) - 1; r >= 0; --r)
            rows.prepend(model->index(r, 0, row));
    }
    return widgets;
}

namespace {

QVariantMap accessibleNode(QAccessibleInterface *iface, int depth)
{
    QVariantMap node;
    if (!iface || !iface->isValid())
        return node;

    node.insert(QStringLiteral("name"), iface->text(QAccessible::Name));
    node.insert(QStringLiteral("description"), iface->text(QAccessible::Description));
    node.insert(QStringLiteral("value"), iface->text(QAccessible::Value));
    node.insert(QStringLiteral("role"), static_cast<int>(iface->role()));
    node.insert(QStringLiteral("child_count"), iface->childCount());

    // Screen coordinates, which is what QAccessible deals in -- the point of the whole exercise
    // when the elements have no QObject to ask for a geometry.
    const QRect r = iface->rect();
    node.insert(QStringLiteral("rect"), QVariantList{r.x(), r.y(), r.width(), r.height()});

    if (QAccessibleActionInterface *actions = iface->actionInterface()) {
        QVariantList names;
        for (const QString &name : actions->actionNames())
            names.append(name);
        node.insert(QStringLiteral("actions"), names);
    }

    if (depth == 0)
        return node;

    QVariantList children;
    for (int i = 0; i < iface->childCount(); ++i) {
        if (QAccessibleInterface *kid = iface->child(i))
            children.append(accessibleNode(kid, depth > 0 ? depth - 1 : -1));
    }
    node.insert(QStringLiteral("children"), children);
    return node;
}

} // namespace

QVariantMap WidgetBackend::accessibleTree(QObject *object, int depth)
{
    QVariantMap out;
    // Reported so a caller can tell "the widget exposes nothing" from "accessibility is off in
    // this process", which look identical from the outside and mean quite different things.
    out.insert(QStringLiteral("accessibility_active"), QAccessible::isActive());

    QAccessibleInterface *iface = QAccessible::queryAccessibleInterface(object);
    if (!iface || !iface->isValid()) {
        out.insert(QStringLiteral("supported"), false);
        return out;
    }
    out.insert(QStringLiteral("supported"), true);
    out.insert(QStringLiteral("root"), accessibleNode(iface, depth));
    return out;
}

QRect WidgetBackend::highlightTarget(QObject *object, const QString &handle,
                                     const ObjectRegistry &registry, QWidget **topLevel)
{
    auto *widget = qobject_cast<QWidget *>(object);
    if (!widget) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("cannot highlight %1: not a widget (Quick items "
                                          "are not supported yet)")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }

    const auto unseen = [](const QString &why) {
        return CommandError(ErrorCode::NotActionable, why);
    };
    if (!widget->isVisible())
        throw unseen(QStringLiteral("widget is hidden"));
    *topLevel = widget->window();
    if ((*topLevel)->isMinimized())
        throw unseen(QStringLiteral("the widget's window is minimized"));

    // The handle of a row or a cell marks that item and never the view instead: a box around the
    // view for a row that is gone would say the row is there.
    QWidget *drawnIn = widget;
    QRect rect = widget->rect();
    const QModelIndex index = registry.item(handle);
    if (index.isValid()) {
        QAbstractItemView *view = asView(object);
        drawnIn = view->viewport();
        rect = placeOf(view, index, ItemHandles::isRow(handle)).whole;
        if (rect.isEmpty())
            throw noPlaceError();
    }
    if (rect.isEmpty())
        throw unseen(QStringLiteral("widget has zero size"));

    QWidget *cutBy = nullptr;
    const QRect shown = shownPart(drawnIn, rect, &cutBy);
    if (shown.isEmpty())
        throw unseen(nothingShowsProblem(widget, cutBy));
    return shown;
}

QVariantMap WidgetBackend::describeItem(QObject *object, const QVariantMap &params,
                                        ObjectRegistry &registry)
{
    const QString handle = params.value(QStringLiteral("handle")).toString();
    const QModelIndex index = registry.item(handle);
    if (!index.isValid())
        return describe(object, registry);

    QAbstractItemView *view = asView(object);
    const QRect rect = placeOf(view, index, ItemHandles::isRow(handle), revealed(params)).whole;

    QVariantMap info;
    info.insert(QStringLiteral("handle"), handle);
    info.insert(QStringLiteral("class"), QString::fromUtf8(view->metaObject()->className()));
    info.insert(QStringLiteral("objectName"), view->objectName());
    info.insert(QStringLiteral("text"), index.data(Qt::DisplayRole).toString());
    info.insert(QStringLiteral("row"), index.row());
    info.insert(QStringLiteral("column"), index.column());
    info.insert(QStringLiteral("geometry"),
                QVariantList{rect.x(), rect.y(), rect.width(), rect.height()});
    // Hidden, its column hidden, or in a closed branch, it has no place in the view. One that is
    // only scrolled away has, and is as visible as a widget that is.
    info.insert(QStringLiteral("visible"), view->isVisible() && !rect.isEmpty());
    info.insert(QStringLiteral("enabled"),
                view->isEnabled() && index.flags().testFlag(Qt::ItemIsEnabled));
    const QVariant check = index.data(Qt::CheckStateRole);
    if (check.isValid())
        insertCheckState(info, static_cast<Qt::CheckState>(check.toInt()));
    // From the item's own corner, which is where a click's position is counted from.
    const QRect box = tickBoxOf(view, index);
    if (!box.isEmpty()) {
        const QPoint middle = box.center() - rect.topLeft();
        info.insert(QStringLiteral("check_point"), QVariantList{middle.x(), middle.y()});
    }
    return info;
}

int WidgetBackend::comboEntry(QComboBox *combo, const QVariantMap &params)
{
    // Clicked, a disabled entry leaves the popup open and the combo box as it was.
    const auto enabled = [combo](int entry) {
        const QModelIndex index =
            combo->model()->index(entry, combo->modelColumn(), combo->rootModelIndex());
        if (!index.flags().testFlag(Qt::ItemIsEnabled)) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("the entry '%1' is disabled")
                                   .arg(combo->itemText(entry)));
        }
        return entry;
    };
    const QVariant text = params.value(QStringLiteral("text"));
    if (given(text)) {
        const int target = combo->findText(text.toString());
        if (target < 0) {
            QStringList available;
            for (int i = 0; i < combo->count(); ++i)
                available.append(combo->itemText(i));
            const QString there =
                available.isEmpty()
                    ? QStringLiteral("the combo box is empty")
                    : QStringLiteral("there is: ") + available.join(QStringLiteral(", "));
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("no entry '%1'; %2").arg(text.toString(), there));
        }
        return enabled(target);
    }
    const QVariant index = params.value(QStringLiteral("index"));
    const int target = given(index) ? index.toInt()
                                    : params.value(QStringLiteral("row"), -1).toInt();
    if (target < 0 || target >= combo->count()) {
        throw CommandError(ErrorCode::NotFound,
                           QStringLiteral("entry %1 is out of range; there are %2")
                               .arg(target).arg(combo->count()));
    }
    return enabled(target);
}

void WidgetBackend::requireEnabledItem(const QModelIndex &item)
{
    if (item.isValid() && !item.flags().testFlag(Qt::ItemIsEnabled)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the item at row %1 is disabled").arg(item.row()));
    }
}

QVariantMap WidgetBackend::selectItem(QObject *object, const QVariantMap &params,
                                      const ObjectRegistry &registry)
{
    // Combo boxes never reach this: the dispatcher routes them to the popup-clicking walker,
    // because their view only exists while the popup is open.
    QAbstractItemView *view = asView(object);
    const QModelIndex index = findIndex(view, params, registry);
    requireEnabledItem(index);

    const ItemPlace place = placeOf(view, index, !given(params.value(QStringLiteral("column"))));
    if (InputSynth::modeOf(params) == InputSynth::Mode::Native) {
        // Selecting is what happens when a user clicks the item, so that is what this does --
        // which selection the click produces (row, cell, toggle) is the view's own policy,
        // exactly as it would be for the user.
        InputSynth::clickNative(view->viewport(), pointToClick(view, place));
    } else {
        view->setCurrentIndex(index);
        if (QItemSelectionModel *selection = view->selectionModel()) {
            selection->select(index,
                             QItemSelectionModel::ClearAndSelect | QItemSelectionModel::Rows);
        }
    }

    QVariantMap out;
    out.insert(QStringLiteral("row"), index.row());
    out.insert(QStringLiteral("column"), index.column());
    out.insert(QStringLiteral("text"), index.data(Qt::DisplayRole).toString());
    return out;
}

namespace {

// Scrolls a view sideways until one of its columns shows, or as much of it as there is room for.
void scrollToColumn(const QAbstractItemView *view, const QHeaderView *header, int column)
{
    QScrollBar *bar = view->horizontalScrollBar();
    const bool byPixel = view->horizontalScrollMode() == QAbstractItemView::ScrollPerPixel;
    // A bar that counts columns takes one step for each; one that counts pixels takes one in all.
    for (int step = 0; step <= header->count(); ++step) {
        const int left = header->sectionPosition(column) - header->offset();
        const int beyond = left + header->sectionSize(column) - header->viewport()->width();
        const int off = left < 0 ? left : qMin(left, qMax(0, beyond));
        if (!off)
            return;
        bar->setValue(bar->value() + (byPixel ? off : off < 0 ? -1 : 1));
    }
}

} // namespace

QVariantMap WidgetBackend::headerRect(QObject *object, const QVariantMap &params,
                                      ObjectRegistry &registry)
{
    const QAbstractItemView *view = asView(object);
    const auto *table = qobject_cast<const QTableView *>(view);
    const auto *tree = qobject_cast<const QTreeView *>(view);
    QHeaderView *header = table ? table->horizontalHeader() : tree ? tree->header() : nullptr;
    if (!header) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 has no column headers")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }
    const int column = columnFor(view, params.value(QStringLiteral("column")));
    const QString name = columnNames(view).at(column);
    if (!header->isVisible()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the view does not show its column headers"));
    }
    if (header->isSectionHidden(column)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the column '%1' is hidden").arg(name));
    }
    scrollToColumn(view, header, column);
    const QWidget *viewport = header->viewport();
    const QRect rect = QRect(header->sectionViewportPosition(column), 0,
                             header->sectionSize(column), viewport->height())
                       & viewport->rect();
    const QPoint corner = viewport->mapTo(header, rect.topLeft());

    QVariantMap out;
    out.insert(QStringLiteral("handle"), registry.handleFor(header));
    out.insert(QStringLiteral("column"), column);
    out.insert(QStringLiteral("text"), name);
    out.insert(QStringLiteral("rect"),
               QVariantList{corner.x(), corner.y(), rect.width(), rect.height()});
    return out;
}

QVariantMap WidgetBackend::links(QObject *object, int reveal)
{
    auto *edit = qobject_cast<QTextEdit *>(object);
    if (!edit) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is not a rich-text view (QTextEdit, QTextBrowser), "
                                          "so it has no links to list")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }

    // One entry per run of text carrying the same href: a link styled in two places -- bold in
    // the middle, say -- is two fragments of the document, but one link to a reader.
    struct Anchor
    {
        QString href;
        QString text;
        int start;
        int end;
    };
    QVector<Anchor> anchors;
    QTextDocument *document = edit->document();
    for (QTextBlock block = document->begin(); block.isValid(); block = block.next()) {
        for (QTextBlock::iterator it = block.begin(); !it.atEnd(); ++it) {
            const QTextFragment fragment = it.fragment();
            if (!fragment.isValid())
                continue;
            const QTextCharFormat format = fragment.charFormat();
            const QString href = format.isAnchor() ? format.anchorHref() : QString();
            if (href.isEmpty())
                continue;
            const int start = fragment.position();
            if (!anchors.isEmpty() && anchors.last().href == href && anchors.last().end == start) {
                anchors.last().text += fragment.text();
                anchors.last().end = start + fragment.length();
            } else {
                anchors.append({href, fragment.text(), start, start + fragment.length()});
            }
        }
    }

    // The middle of a link's middle character, in the viewport: between the caret positions on
    // either side of it, so the point is on the link rather than on the boundary with the text
    // before it -- which a one-letter link's own caret position would be.
    QWidget *viewport = edit->viewport();
    const auto pointOf = [&](const Anchor &anchor) {
        QTextCursor cursor(document);
        cursor.setPosition(anchor.start + (anchor.end - anchor.start - 1) / 2);
        const QRect before = edit->cursorRect(cursor);
        cursor.movePosition(QTextCursor::NextCharacter);
        const QRect after = edit->cursorRect(cursor);
        const int x = after.top() == before.top() ? (before.left() + after.left()) / 2
                                                  : before.left() + 2;
        return QPoint(x, before.center().y());
    };

    if (reveal >= 0) {
        if (reveal >= anchors.size()) {
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("there is no link %1; the view has %2")
                                   .arg(reveal).arg(anchors.size()));
        }
        const QPoint point = pointOf(anchors.at(reveal));
        if (!viewport->rect().contains(point)) {
            QScrollBar *vertical = edit->verticalScrollBar();
            QScrollBar *horizontal = edit->horizontalScrollBar();
            if (point.y() < 0 || point.y() >= viewport->height())
                vertical->setValue(vertical->value() + point.y() - viewport->height() / 2);
            if (point.x() < 0 || point.x() >= viewport->width())
                horizontal->setValue(horizontal->value() + point.x() - viewport->width() / 2);
        }
    }

    QVariantList out;
    for (const Anchor &anchor : anchors) {
        const QPoint inViewport = pointOf(anchor);
        const QPoint inView = viewport->mapTo(edit, inViewport);
        QVariantMap link;
        link.insert(QStringLiteral("href"), anchor.href);
        link.insert(QStringLiteral("text"), anchor.text.simplified());
        link.insert(QStringLiteral("x"), inView.x());
        link.insert(QStringLiteral("y"), inView.y());
        link.insert(QStringLiteral("visible"), viewport->rect().contains(inViewport));
        out.append(link);
    }
    QVariantMap result;
    result.insert(QStringLiteral("links"), out);
    return result;
}

namespace {

// The bar that has the tabs of a widget. Either half of the pair is accepted: tests say "the tab
// widget", and which one a selector lands on is an implementation detail of the application.
QTabBar *tabBarOf(QObject *object)
{
    const auto *tabs = qobject_cast<QTabWidget *>(object);
    QTabBar *bar = tabs ? tabs->tabBar() : qobject_cast<QTabBar *>(object);
    if (!bar) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("%1 is neither a QTabWidget nor a QTabBar, so it has no "
                                          "tabs")
                               .arg(QString::fromUtf8(object->metaObject()->className())));
    }
    return bar;
}

// What a user reads on a tab: its caption, without the '&' of an accelerator.
QString tabCaption(const QTabBar *bar, int index)
{
    return bar->tabText(index).remove(QLatin1Char('&'));
}

} // namespace

QVariantMap WidgetBackend::entries(QObject *object, const QString &kind)
{
    QVariantList entries;
    if (kind == QLatin1String("options")) {
        auto *combo = qobject_cast<QComboBox *>(object);
        if (!combo) {
            throw CommandError(ErrorCode::Unsupported,
                               QStringLiteral("%1 is not a QComboBox, so it has no options")
                                   .arg(QString::fromUtf8(object->metaObject()->className())));
        }
        for (int i = 0; i < combo->count(); ++i) {
            const QModelIndex index =
                combo->model()->index(i, combo->modelColumn(), combo->rootModelIndex());
            QVariantMap entry;
            entry.insert(QStringLiteral("text"), combo->itemText(i));
            entry.insert(QStringLiteral("enabled"), index.flags().testFlag(Qt::ItemIsEnabled));
            entry.insert(QStringLiteral("current"), i == combo->currentIndex());
            entries.append(entry);
        }
    } else if (kind == QLatin1String("tabs")) {
        const QTabBar *bar = tabBarOf(object);
        for (int i = 0; i < bar->count(); ++i) {
            QVariantMap entry;
            entry.insert(QStringLiteral("text"), tabCaption(bar, i));
            entry.insert(QStringLiteral("enabled"), bar->isTabEnabled(i));
            entry.insert(QStringLiteral("visible"), bar->isTabVisible(i));
            entry.insert(QStringLiteral("current"), i == bar->currentIndex());
            entries.append(entry);
        }
    } else {
        throw CommandError(ErrorCode::InvalidParams,
                           QStringLiteral("'kind' must be 'options' or 'tabs'"));
    }
    QVariantMap out;
    out.insert(QStringLiteral("entries"), entries);
    return out;
}

namespace {

// Where to click a tab: its middle, or else the largest part of it that its bar shows and nothing
// lies on. Null when there is no such part.
//
// A bar with more tabs than width has two arrows at its end, over the tabs there, and a tab may have
// a close button of its own. A click in the middle of such a tab pressed the arrow instead, and
// reported success.
std::optional<QPoint> tabPoint(const QTabBar *bar, int index)
{
    const QRect tab = bar->tabRect(index);
    QRegion free(tab & bar->rect());
    const auto parts = bar->findChildren<QWidget *>(QString(), Qt::FindDirectChildrenOnly);
    for (const QWidget *part : parts) {
        if (part->isVisible())
            free -= part->geometry();
    }
    if (free.contains(tab.center()))
        return tab.center();
    QRect largest;
    for (const QRect &part : free) {
        if (part.width() * part.height() > largest.width() * largest.height())
            largest = part;
    }
    // A sliver is not worth aiming at: a position may be rounded on a scaled screen.
    if (largest.width() < 4 || largest.height() < 4)
        return std::nullopt;
    return largest.center();
}

} // namespace

QVariantMap WidgetBackend::tabSelect(QObject *object, const QVariantMap &params)
{
    QTabBar *bar = tabBarOf(object);
    const int count = bar->count();

    const QVariant text = params.value(QStringLiteral("text"));
    int target = -1;
    if (given(text)) {
        const QString wanted = text.toString();
        QStringList available;
        for (int i = 0; i < count; ++i)
            available.append(tabCaption(bar, i));
        target = int(available.indexOf(wanted));
        if (target < 0) {
            // Listing what is there turns a failed lookup into a usable diagnosis, the same way
            // the menu walker does.
            const QString there =
                available.isEmpty()
                    ? QStringLiteral("there are no tabs")
                    : QStringLiteral("there is: ") + available.join(QStringLiteral(", "));
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("no tab labelled '%1'; %2").arg(wanted, there));
        }
    } else {
        target = params.value(QStringLiteral("index"), -1).toInt();
        if (target < 0 || target >= count) {
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("tab %1 is out of range; there are %2")
                                   .arg(target).arg(count));
        }
    }

    if (!bar->isTabEnabled(target)) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the tab '%1' is disabled").arg(tabCaption(bar, target)));
    }

    if (InputSynth::modeOf(params) == InputSynth::Mode::Native) {
        // A bar with more tabs than width scrolls, and a tab beyond the scrolled region has a
        // geometry the user cannot click. Saying so beats quietly switching behind their back.
        const std::optional<QPoint> point = tabPoint(bar, target);
        const QString why = point ? clickProblem(bar, *point)
                                  : QStringLiteral("the bar does not show it where it is scrolled "
                                                   "to now");
        if (!why.isEmpty()) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("the tab '%1' cannot be clicked: %2; "
                                              "select_tab(mode='synthetic') reaches it anyway")
                                   .arg(tabCaption(bar, target), why));
        }
        InputSynth::clickNative(bar, *point);
    } else {
        bar->setCurrentIndex(target);
    }

    QVariantMap out;
    out.insert(QStringLiteral("index"), target);
    return out;
}

// ---------------------------------------------------------------- menus

QMenuBar *WidgetBackend::menuBarOf(QObject *window)
{
    auto *widget = qobject_cast<QWidget *>(window);
    if (!widget) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("menus are addressed from a widget window"));
    }
    QMenuBar *bar = widget->findChild<QMenuBar *>();
    if (!bar)
        throw CommandError(ErrorCode::NotFound, QStringLiteral("the window has no menu bar"));
    return bar;
}

QList<QAction *> WidgetBackend::menuPath(QObject *window, const QVariantMap &params,
                                         QMenuBar **barOut)
{
    QMenuBar *bar = menuBarOf(window);
    *barOut = bar;

    const QStringList path = params.value(QStringLiteral("path")).toString()
                                 .split(QLatin1Char('>'), Qt::SkipEmptyParts);
    if (path.isEmpty())
        throw CommandError(ErrorCode::InvalidParams, QStringLiteral("'path' is required"));

    QList<QAction *> chain;
    QList<QAction *> actions = bar->actions();
    QStringList walked;

    for (int depth = 0; depth < path.size(); ++depth) {
        const QString wanted = path.at(depth).trimmed();
        QAction *found = nullptr;
        for (QAction *action : actions) {
            QString label = action->text();
            if (label.remove(QLatin1Char('&')) == wanted) {
                found = action;
                break;
            }
        }
        if (!found) {
            // Listing the alternatives turns "not found" into something the reader can act on.
            QStringList available;
            for (QAction *action : actions) {
                QString label = action->text();
                label.remove(QLatin1Char('&'));
                if (!label.isEmpty())
                    available.append(label);
            }
            const QString there =
                available.isEmpty()
                    ? QStringLiteral("it is empty")
                    : QStringLiteral("there is: ") + available.join(QStringLiteral(", "));
            throw CommandError(ErrorCode::NotFound,
                               QStringLiteral("no menu entry '%1' under %2; %3")
                                   .arg(wanted,
                                        walked.isEmpty() ? QStringLiteral("the menu bar")
                                                         : walked.join(QStringLiteral(" > ")),
                                        there));
        }
        walked.append(wanted);
        chain.append(found);
        if (depth + 1 < path.size()) {
            QMenu *submenu = found->menu();
            if (!submenu) {
                throw CommandError(ErrorCode::Unsupported,
                                   QStringLiteral("'%1' is an entry, not a submenu, so there is "
                                                  "no '%2' beneath it")
                                       .arg(walked.join(QStringLiteral(" > ")),
                                            path.at(depth + 1).trimmed()));
            }
            actions = submenu->actions();
        }
    }
    return chain;
}

bool WidgetBackend::partPoint(QWidget *widget, const QString &part, QPoint *out)
{
    if (auto *spin = qobject_cast<QAbstractSpinBox *>(widget)) {
        QStyle::SubControl control = QStyle::SC_None;
        if (part == QLatin1String("spin_up"))
            control = QStyle::SC_SpinBoxUp;
        else if (part == QLatin1String("spin_down"))
            control = QStyle::SC_SpinBoxDown;
        if (control == QStyle::SC_None)
            return false;
        // The style decides where the arrows are, so the style is asked -- a hardcoded "right
        // edge, upper half" is wrong the moment a style stacks or mirrors them.
        QStyleOptionSpinBox option;
        option.initFrom(spin);
        option.subControls = QStyle::SC_All;
        const QRect rect = spin->style()->subControlRect(QStyle::CC_SpinBox, &option,
                                                         control, spin);
        if (rect.isEmpty())
            return false;
        *out = rect.center();
        return true;
    }
    if (auto *combo = qobject_cast<QComboBox *>(widget)) {
        if (part != QLatin1String("combo_arrow"))
            return false;
        QStyleOptionComboBox option;
        option.initFrom(combo);
        option.editable = combo->isEditable();
        option.frame = combo->hasFrame();
        option.subControls = QStyle::SC_All;
        const QRect rect = combo->style()->subControlRect(QStyle::CC_ComboBox, &option,
                                                          QStyle::SC_ComboBoxArrow, combo);
        if (rect.isEmpty())
            return false;
        *out = rect.center();
        return true;
    }
    return false;
}

QVariantList WidgetBackend::listProperties(QObject *object)
{
    const QMetaObject *meta = object->metaObject();
    QVariantList out;
    for (int i = 0; i < meta->propertyCount(); ++i) {
        const QMetaProperty property = meta->property(i);
        QVariantMap entry;
        entry.insert(QStringLiteral("name"), QString::fromUtf8(property.name()));
        entry.insert(QStringLiteral("type"), QString::fromUtf8(property.typeName()));
        entry.insert(QStringLiteral("writable"), property.isWritable());
        entry.insert(QStringLiteral("readable"), property.isReadable());
        // Which class introduced it, so a custom widget's own handful of properties can be told
        // apart from the sixty it inherits from QWidget.
        const QMetaObject *owner = meta;
        while (owner->superClass() && i < owner->propertyOffset())
            owner = owner->superClass();
        entry.insert(QStringLiteral("declared_in"), QString::fromUtf8(owner->className()));
        if (property.isReadable())
            entry.insert(QStringLiteral("value"), ValueCodec::encode(property.read(object)));
        out.append(entry);
    }
    return out;
}

} // namespace liberaqt
