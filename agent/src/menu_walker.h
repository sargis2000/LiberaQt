// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include "dispatcher.h"

#include <QList>
#include <QPoint>
#include <QStringList>
#include <QVariantList>

class QAction;
class QComboBox;
class QMenuBar;
class QWidget;

namespace liberaqt {

// Drives menus and combo boxes the way a user does: a real click opens each popup, and the next
// click lands inside it. Because native input is queued, every stage has to wait for the popup
// the previous click opened to actually be on screen before it can aim -- so these run as
// asynchronous commands, stepping from the event loop and resolving when the final click arrives
// in its popup. Not sooner, because a click on its way may still go astray, and is repeated then.
// Nor once it has been handled, because a menu entry that opens a modal dialog would strand the
// reply.
namespace menu_walker {

// Click a "File > Export > PDF..." path open, resolving each level only AFTER the click has
// genuinely opened its menu. That ordering is the point: menus routinely create their entries
// in aboutToShow -- "Recent Files" lists -- so an entry can be unresolvable until its menu is
// on screen. Resolves with the activated entry's {text, enabled, checked, clicked}.
void walkMenu(QMenuBar *bar, const QStringList &path,
              Dispatcher::Resolver resolve, Dispatcher::Rejecter reject);

// Click the combo open, then click row `index` in its popup view.
void selectComboEntry(QComboBox *combo, int index,
                      Dispatcher::Resolver resolve, Dispatcher::Rejecter reject);

// Right-click `point` inside `target`, wait for the context menu, and walk `path` inside it by
// clicking -- opening the menu and activating an entry in one move. Native-only by nature: a
// context menu is *built* inside contextMenuEvent, so there is no QAction to trigger without
// genuinely opening it. A wrong entry name fails listing what the menu really offers, which
// doubles as the way to discover an unfamiliar application's context menus.
void walkContextMenu(QWidget *target, const QPoint &point, const QStringList &path,
                     Dispatcher::Resolver resolve, Dispatcher::Rejecter reject);

// What a menu offers as a user sees it: every visible entry that is not a separator, as
// {text, enabled, checkable, checked, submenu}, accelerators removed.
QVariantList entriesOf(const QList<QAction *> &actions);

// The entry of a menu that reads `wanted`. Of several that do, "terms.qph [2]" is the one at place 2
// among entriesOf(), counted from 0, and the caption alone is `ambiguous`: a list of recent files
// has one of the same name from every folder. An error names `context`, the menu it is in, and
// says what is there.
QAction *findEntry(const QList<QAction *> &actions, const QString &wanted, const QString &context);

// Open `path` the way walkMenu does -- a real click per level -- then read the menu the last
// click opened, close everything, and resolve with {"entries": [...]}. Listing is opening: a menu
// that builds its entries in aboutToShow has nothing to read until it is on screen. Every level
// must be a submenu, and is checked *before* it is clicked, because clicking an ordinary entry
// would activate it. An empty path lists the menu bar itself, which needs no click at all.
void listMenu(QMenuBar *bar, const QStringList &path,
              Dispatcher::Resolver resolve, Dispatcher::Rejecter reject);

// Right-click `point` inside `target`, click down into `path` (empty: the menu itself), read the
// menu, and close it all without choosing anything; resolves with {"entries": [...]}.
void listContextMenu(QWidget *target, const QPoint &point, const QStringList &path,
                     Dispatcher::Resolver resolve, Dispatcher::Rejecter reject);

} // namespace menu_walker

} // namespace liberaqt
