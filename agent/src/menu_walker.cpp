// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "menu_walker.h"

#include "compat.h"
#include "input_synth.h"
#include "selector_engine.h"
#include "widget_backend.h"

#include <QAbstractItemView>
#include <QAction>
#include <QApplication>
#include <QComboBox>
#include <QElapsedTimer>
#include <QEnterEvent>
#include <QMenu>
#include <QMenuBar>
#include <QMouseEvent>
#include <QPointer>
#include <QRegularExpression>
#include <QTimer>
#include <QWindow>

#include <functional>
#include <optional>
#include <utility>

namespace liberaqt {

namespace {

//: How long a popup gets to appear after the click that opens it. Popups are effectively
//: immediate -- this is slack for platform fade animations, not a wait for work.
constexpr int StageTimeoutMs = 1500;
constexpr int PollMs = 16;

//: When a menu still hidden after the click that opens it is taken for an empty one, which Qt
//: does not show since 6.8. Must stay below StageTimeoutMs. What it holds is settled at once,
//: because aboutToShow has run by then; the rest is slack.
constexpr int EmptyMenuMs = 500;

//: How long a menu bar that cannot be clicked, because a dialog is in front of it, gets to become
//: free again. Must stay below StageTimeoutMs, whose message does not say what is in the way.
constexpr int BlockedMs = 1000;

//: How often a flow begins again after losing its popup, and how long it waits before that, for the
//: program that took the focus to have come to the front.
constexpr int MaxRestarts = 3;
constexpr int RestartMs = 100;

//: How many turns of the event loop it takes until a click and all that Qt makes of it have been
//: handled: two for the click, as at Dispatcher::registerInputCommand, and one for a press that Qt
//: repeats. On Windows it does that when a popup opens or closes under a press, once an earlier one
//: was closed by anything but a click in it.
//:
//: Only closing waits for that. The next click has no need to: ClickWatch tells what is left of the
//: one before by its place.
constexpr int ClickTurns = 3;

// Tells whether a click got to where it was aimed, and keeps every other pointer from it.
//
// It is queued, and the popup it is meant for may be gone or behind another one by the time it is
// delivered. Then it lands beside it, and nobody says so: a walk reported that an entry had been
// chosen as soon as its last click was queued. The events tell, because the window is given each of
// them first and passes it on to a widget.
//
// The other pointer is the real mouse, which somebody moves meanwhile or which lies where a menu
// opens, and a menu follows any. It opens a submenu 20 ms after the click, if the entry is still the
// current one: in Qt 5 it no longer was as soon as the mouse moved, anywhere on the screen, so no
// submenu opened for as long as somebody used it. With any Qt, a move over the menu bar opened the
// menu beside the one that was walked.
class ClickWatch : public QObject
{
public:
    // Watches the click at `at`, on the screen, which has arrived when `target` or a widget in it
    // gets the event `last`. `arrived` is called then, before that event is handled.
    void expect(QWidget *target, const QPoint &at, QEvent::Type last,
                std::function<void()> arrived)
    {
        m_target = target;
        m_at = at;
        m_last = last;
        m_arrived = std::move(arrived);
        m_state = State::Queued;
        m_passed = false;
        m_pressed = false;
        qApp->installEventFilter(this);
    }

    void forget()
    {
        qApp->removeEventFilter(this);
        m_state = State::Idle;
    }

    bool isPending() const { return m_state == State::Queued; }
    // The click is over, or has nowhere to go any more, and did not arrive.
    bool missed() const { return isPending() && (m_passed || !m_target); }
    // Its press did arrive, so whatever that does is done.
    bool pressed() const { return m_pressed; }

protected:
    bool eventFilter(QObject *receiver, QEvent *event) override
    {
        const QEvent::Type type = event->type();
        if (isAnotherPointer(receiver, event))
            return true;
        if (type != QEvent::MouseButtonPress && type != QEvent::MouseButtonRelease)
            return false;
        // The release of the click before may still be on its way, to what its press opened, and a
        // repeated press comes late as well. Both are where that click was (see pointApartFrom).
        if (!isHere(static_cast<QMouseEvent *>(event)))
            return false;
        if (receiver->isWindowType()) {
            m_passed = m_passed || type == QEvent::MouseButtonRelease;
            return false;
        }
        const auto *widget = qobject_cast<QWidget *>(receiver);
        if (!widget || !m_target || (widget != m_target && !m_target->isAncestorOf(widget)))
            return false;
        m_pressed = m_pressed || type == QEvent::MouseButtonPress;
        if (type == m_last && isPending()) {
            m_state = State::Arrived;
            if (m_arrived)
                m_arrived();
        }
        return false;
    }

private:
    enum class State { Idle, Queued, Arrived };

    // The slack is for positions rounded on a scaled screen.
    template <typename PointerEvent>
    bool isHere(const PointerEvent *event) const
    {
        return (compat::globalPosition(event) - m_at).manhattanLength() <= 4;
    }

    // Whether the window system reports a pointer that is not where the click is. A window is told
    // first, and what it makes of it is lost with that. The real mouse's clicks are not kept away:
    // whoever clicks means to.
    bool isAnotherPointer(const QObject *receiver, const QEvent *event) const
    {
        if (!receiver->isWindowType() || !event->spontaneous())
            return false;
        switch (event->type()) {
        case QEvent::Enter:
            return !isHere(static_cast<const QEnterEvent *>(event));
        case QEvent::MouseMove:
            return !isHere(static_cast<const QMouseEvent *>(event));
        case QEvent::Leave:
            return true;                // of which the agent reports none
        default:
            return false;
        }
    }

    QPointer<QWidget> m_target;
    QPoint m_at;
    QEvent::Type m_last = QEvent::None;
    std::function<void()> m_arrived;
    State m_state = State::Idle;
    bool m_passed = false;
    bool m_pressed = false;
};

// The point of `area` to click: its middle, unless that is where the last click was.
//
// What opens under the pointer does not take a second click there. A combo box list keeps ignoring
// it for as long as a double click may take, and since Qt 6.8 a menu closes without choosing
// anything. A user's mouse has moved by then. A style such as Fusion lays the list over its combo
// box, with the entry that is chosen already, or the first one, right under that click.
QPoint pointApartFrom(const QPoint &lastClick, const QRect &area)
{
    // Qt asks for more than 9 pixels at a list and more than this distance at a menu, both added up
    // over the two directions. The rest is for positions rounded on a scaled screen.
    const int apart = qMax(9, QApplication::startDragDistance()) + 3;
    QPoint at = area.center();
    // Sideways first, because an entry is wider than it is high.
    int missing = apart - (at - lastClick).manhattanLength();
    if (missing > 0) {
        at.setX(at.x() < lastClick.x() ? qMax(area.left() + 2, at.x() - missing)
                                       : qMin(area.right() - 2, at.x() + missing));
        missing = apart - (at - lastClick).manhattanLength();
    }
    if (missing > 0) {
        at.setY(at.y() < lastClick.y() ? qMax(area.top() + 2, at.y() - missing)
                                       : qMin(area.bottom() - 2, at.y() + missing));
    }
    return at;
}

// Runs a list of steps from the event loop. A step reports Wait -- poll again until the stage
// deadline -- or Lost: what it waits for will not come, because the popup that opens it has closed.
// Or Next, or Close: all is done, and what the flow opened is to be closed. Failures are thrown as
// CommandError and become the rejection. The object owns itself and dies when the flow ends either
// way.
//
// Qt closes every popup when the application loses the focus to another program, on Windows, X11
// and Wayland alike. The popup a step waits for is then gone for good, and the flow begins again
// with its first click, which is what a user does whose menu vanished. It does the same for a click
// that did not arrive, and for a step that reports Lost. Nothing is activated twice by that: only
// the last click of a flow activates anything, and that ends it, as soon as it arrives.
class ClickFlow : public QObject
{
public:
    enum class Step { Wait, Lost, Next, Close };
    using Fn = std::function<Step(ClickFlow &)>;

    ClickFlow(QList<Fn> steps, Dispatcher::Resolver resolve, Dispatcher::Rejecter reject,
              std::function<void()> cleanup, QString stageTimeoutMessage)
        : m_steps(std::move(steps)), m_resolve(std::move(resolve)), m_reject(std::move(reject)),
          m_cleanup(std::move(cleanup)), m_timeoutMessage(std::move(stageTimeoutMessage))
    {
        connect(qGuiApp, &QGuiApplication::applicationStateChanged, this,
                [this](Qt::ApplicationState state) {
                    if (state != Qt::ApplicationActive)
                        m_sinceLost.start();
                });
        m_deadline.start();
        QTimer::singleShot(0, this, [this] { tick(); });
    }

    // The click of a step, in `area` of `widget`, which has it when `last` arrives there: a press
    // that opens something leaves the release to what it opened.
    void click(QWidget *widget, const QRect &area, QEvent::Type last)
    {
        const QPoint point =
            m_lastClick ? pointApartFrom(widget->mapFromGlobal(*m_lastClick), area) : area.center();
        putInFront(widget->window());
        InputSynth::clickNative(widget, point);
        clicked(widget->mapToGlobal(point));
        const bool ends = m_index + 1 == m_steps.size();
        m_click.expect(widget, *m_lastClick, last,
                       ends ? [this] { finish(); } : std::function<void()>());
    }

    // The right-click that opens a context menu. Nobody watches it: the menu is the proof.
    void rightClick(QWidget *widget, const QPoint &point)
    {
        InputSynth::contextClickNative(widget, point);
        clicked(widget->mapToGlobal(point));
    }

private:
    void clicked(const QPoint &at)
    {
        m_lastClick = at;
        m_turns = 0;
    }

    // Makes the popup that is about to be clicked the one that gets the mouse.
    //
    // That is the last one opened, or since Qt 6.8 the last one the platform gave the focus to. X11
    // reports that of a first menu a moment after it opened, when a walk has its submenu open
    // already: the first menu came to the front again, the click in the submenu counted as one
    // beside it, and closed them both. No user is that quick. The same report, for the popup that
    // is in front, puts it right. Where popups get no focus, as on Windows, there is nothing to put
    // right, and the report would leave Qt with a closed popup for its focus window.
    static void putInFront(const QWidget *popup)
    {
        const QWindow *focus = QGuiApplication::focusWindow();
        if (popup->windowType() == Qt::Popup && QApplication::activePopupWidget() != popup
            && focus && focus->type() == Qt::Popup) {
            compat::postWindowActivated(popup->windowHandle());
        }
    }

    void beginAgain()
    {
        if (++m_restarts > MaxRestarts) {
            throw CommandError(ErrorCode::Timeout,
                               QStringLiteral("the menu was gone before it could be clicked, %1 "
                                              "times in a row; Qt closes every menu when another "
                                              "program comes to the front")
                                   .arg(m_restarts));
        }
        m_click.forget();
        closeUp([this] {
            m_lastClick.reset();
            m_index = 0;
            m_sinceLost.invalidate();
            m_deadline.restart();
            nextTick();
        });
    }

    // Closes what the flow opened, and then goes on with `then`.
    //
    // Not before the last click has been handled: a repeated press that found its menu closed
    // marked the entry in it, and the menu came up with its submenu the next time.
    void closeUp(const std::function<void()> &then)
    {
        if (m_turns < ClickTurns) {
            QTimer::singleShot(0, this, [this, then] {
                ++m_turns;
                closeUp(then);
            });
            return;
        }
        if (m_cleanup)
            m_cleanup();
        then();
    }

    // Looks again at every turn while a click is being handled, and now and then after that.
    void nextTick()
    {
        QTimer::singleShot(m_turns < ClickTurns ? 0 : PollMs, this, [this] {
            ++m_turns;
            tick();
        });
    }

    void tick()
    {
        if (m_finished)
            return;
        try {
            const bool lastIsOnItsWay = m_index == m_steps.size();
            if (m_click.missed()) {
                if (lastIsOnItsWay && m_click.pressed()) {
                    // Internal, because the client never sends an action again that ended so.
                    throw CommandError(ErrorCode::Internal,
                                       QStringLiteral("the menu closed while its entry was being "
                                                      "clicked, so whether it was chosen is not "
                                                      "known"));
                }
                beginAgain();
                return;
            }
            const Step step = lastIsOnItsWay ? Step::Wait : m_steps.at(m_index)(*this);
            if (step == Step::Close) {
                m_finished = true;
                closeUp([this] { finish(); });
                return;
            }
            if (step == Step::Lost && !m_sinceLost.isValid())
                m_sinceLost.start();
            if (step == Step::Next) {
                ++m_index;
                m_sinceLost.invalidate();
                m_deadline.restart();
            } else if (!lastIsOnItsWay && m_sinceLost.isValid()
                       && m_sinceLost.elapsed() >= RestartMs) {
                beginAgain();
                return;
            } else if (m_deadline.elapsed() > StageTimeoutMs) {
                throw CommandError(ErrorCode::Timeout, m_timeoutMessage.arg(m_index));
            }
            nextTick();
        } catch (const CommandError &err) {
            fail(err);
        } catch (const std::exception &err) {
            fail(CommandError(ErrorCode::Internal, QString::fromUtf8(err.what())));
        }
    }

    void finish()
    {
        m_finished = true;
        m_click.forget();
        deleteLater();
        m_resolve(QVariant());
    }

    void fail(const CommandError &err)
    {
        m_finished = true;
        m_click.forget();
        closeUp([this, err] {
            m_reject(err);
            deleteLater();
        });
    }

    QList<Fn> m_steps;
    Dispatcher::Resolver m_resolve;
    Dispatcher::Rejecter m_reject;
    std::function<void()> m_cleanup;
    QString m_timeoutMessage;
    ClickWatch m_click;                // the last step's, or none
    std::optional<QPoint> m_lastClick; // where on the screen that was
    QElapsedTimer m_deadline;
    QElapsedTimer m_sinceLost;         // valid from a loss of the focus or a menu to the next click
    int m_index = 0;
    int m_turns = ClickTurns;          // of the event loop since the last click, at least
    int m_restarts = 0;
    bool m_finished = false;
};

// Closes the popups that are open, down to the one `target` is in, if it is in one. Answers whether
// there was any to close.
//
// Drains the popup *stack* rather than hiding menus that are known. An application is free to show
// its context menu with QMenu::exec(), and hiding such a menu from inside its own nested event loop
// does not reliably dismiss it -- Assistant leaves it on screen. close() ends the loop. Bounded
// because a popup that refuses to close must not spin forever.
bool closePopups(const QWidget *target = nullptr)
{
    bool closed = false;
    for (int guard = 0; guard < 8; ++guard) {
        QWidget *popup = QApplication::activePopupWidget();
        if (!popup || (target && popup == target->window()))
            break;
        popup->close();
        if (QApplication::activePopupWidget() == popup)
            break;  // it is not going anywhere; leave it rather than spin
        closed = true;
    }
    return closed;
}

QString actionLabel(const QAction *action)
{
    return SelectorEngine::withoutMnemonics(action->text());
}

// What a user sees of a menu's actions: a separator or a hidden entry is not a choice.
QList<QAction *> shownEntries(const QList<QAction *> &actions)
{
    QList<QAction *> shown;
    for (QAction *action : actions) {
        if (!action->isSeparator() && action->isVisible() && !actionLabel(action).isEmpty())
            shown.append(action);
    }
    return shown;
}

// A walk down one menu path, shared between its stages, because each stage's target can only be
// resolved once the previous stage's click has opened its menu.
struct Walk
{
    QStringList path;               // the entries to click, one per level
    bool listing = false;           // the last one is opened and read, instead of activated
    QPointer<QAction> current;      // the entry the last stage clicked
    QElapsedTimer sinceClick;       // running since then
    QElapsedTimer sinceBlocked;     // running since the menu bar was found out of reach
    QList<QPointer<QMenu>> opened;  // every menu the walk opened, for cleanup on failure
    QVariantMap leaf;               // filled by the final stage, becomes the resolution

    Walk(const QStringList &wanted, bool list) : path(wanted), listing(list) {}

    QString upTo(int depth) const { return path.mid(0, depth + 1).join(QStringLiteral(" > ")); }
    bool activates(int depth) const { return !listing && depth + 1 == path.size(); }
};

// The menu that clicking the entry of level `depth` opened, or null while it is still on its way.
// Looking anything up only once it is open is the point: aboutToShow has run.
//
// An empty menu may never appear (see EmptyMenuMs). It is returned all the same, so that an
// entry looked for in it is reported missing and listing it gives nothing, as in a Qt that
// shows it.
QMenu *openedMenu(const std::shared_ptr<Walk> &walk, int depth)
{
    if (!walk->current)
        throw CommandError(ErrorCode::Stale, QStringLiteral("a menu entry disappeared"));
    QMenu *menu = walk->current->menu();
    if (!menu) {
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("'%1' is not a submenu any more").arg(walk->upTo(depth)));
    }
    if (!menu->isVisible()
        && (walk->sinceClick.elapsed() < EmptyMenuMs
            || !menu_walker::entriesOf(menu->actions()).isEmpty())) {
        return nullptr;
    }
    walk->opened.append(menu);
    return menu;
}

// What to report while the menu that the last click opens is not there yet. It never will be once
// the menu clicked in has closed: whoever uses the machine may have clicked beside it.
ClickFlow::Step awaitMenu(const Walk &walk)
{
    const bool lost =
        !walk.opened.isEmpty() && (!walk.opened.last() || !walk.opened.last()->isVisible());
    return lost ? ClickFlow::Step::Lost : ClickFlow::Step::Wait;
}

// The entry of level `depth`, which has to be among `actions`, once clicking it is known to be
// right.
//
// Only the last entry of a path to trigger may be activated. Every other one is there to be
// opened, and clicking one that is not a submenu would activate it as well: listing "File > Exit"
// would quit, and triggering "File > Exit > Foo" did. In a context menu, where a walk that failed
// is tried again, "Delete Bookmark > Foo" deleted one bookmark after another.
QAction *entryToClick(const Walk &walk, int depth, const QList<QAction *> &actions,
                      const QString &shownBy)
{
    const QString wanted = walk.path.at(depth);
    QAction *entry =
        menu_walker::findEntry(actions, wanted, depth ? walk.upTo(depth - 1) : shownBy);
    if (!walk.activates(depth) && !entry->menu()) {
        const QString rest =
            depth + 1 < walk.path.size()
                ? QStringLiteral("there is no '%1' beneath it").arg(walk.path.at(depth + 1))
                : QStringLiteral("it has no entries to list");
        throw CommandError(ErrorCode::Unsupported,
                           QStringLiteral("'%1' is an entry, not a submenu, so %2")
                               .arg(walk.upTo(depth), rest));
    }
    if (!entry->isEnabled()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the menu entry '%1' is disabled").arg(wanted),
                           {{QStringLiteral("disabled"), wanted}});
    }
    return entry;
}

// Clicks the entry of level `depth` where its menu or menu bar shows it.
void clickEntry(ClickFlow &flow, const std::shared_ptr<Walk> &walk, int depth, QWidget *shownBy,
                QAction *entry, const QRect &area)
{
    // Read just before the click: afterwards a checkable entry has already toggled.
    if (walk->activates(depth)) {
        walk->leaf.insert(QStringLiteral("text"), actionLabel(entry));
        walk->leaf.insert(QStringLiteral("enabled"), entry->isEnabled());
        walk->leaf.insert(QStringLiteral("checkable"), entry->isCheckable());
        walk->leaf.insert(QStringLiteral("checked"), entry->isChecked());
        walk->leaf.insert(QStringLiteral("clicked"), true);
    }
    walk->current = entry;
    walk->sinceClick.start();
    // A submenu opens on the press, and gets the release.
    flow.click(shownBy, area,
               entry->menu() ? QEvent::MouseButtonPress : QEvent::MouseButtonRelease);
}

// Where an entry is inside its menu, or a throw when the menu cannot show it. A QMenu that
// overflows the screen scrolls, and an entry outside the scrolled region has a geometry the user
// cannot click.
QRect entryRect(QMenu *menu, QAction *action)
{
    const QRect rect = menu->actionGeometry(action);
    if (rect.isEmpty() || !menu->rect().contains(rect.center())) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the entry '%1' is scrolled out of its menu; "
                                          "trigger it with mode='synthetic'")
                               .arg(actionLabel(action)));
    }
    return rect;
}

// Where an entry is on the menu bar, or a throw when the bar does not show it. A bar that is
// hidden still has its entries: applications hide it to make room, and a desktop with a menu bar
// of its own shows them there.
QRect barRect(QMenuBar *bar, QAction *action)
{
    if (!bar->isVisible()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the menu bar is hidden; mode='synthetic' triggers its "
                                          "entries all the same"));
    }
    const QRect rect = bar->actionGeometry(action);
    if (rect.isEmpty()) {
        throw CommandError(ErrorCode::NotActionable,
                           QStringLiteral("the menu bar does not show '%1' (is its window too "
                                          "narrow?)")
                               .arg(actionLabel(action)));
    }
    return rect;
}

// One stage below the first: wait for the menu that the last click opened, and click the entry of
// level `depth` in it.
ClickFlow::Fn levelStage(const std::shared_ptr<Walk> &walk, int depth)
{
    return [walk, depth](ClickFlow &flow) {
        QMenu *menu = openedMenu(walk, depth - 1);
        if (!menu)
            return awaitMenu(*walk);
        QAction *entry = entryToClick(*walk, depth, menu->actions(), QString());
        clickEntry(flow, walk, depth, menu, entry, entryRect(menu, entry));
        return ClickFlow::Step::Next;
    };
}

// Closes whatever a walk managed to open before it failed or begins again: a test that could not
// walk a menu should not leave one hanging over every later action, blocking input to everything
// behind it. closePopups() picks up the submenus the walk never got as far as recording.
std::function<void()> closeOpened(const std::shared_ptr<Walk> &walk)
{
    return [walk]() {
        for (const QPointer<QMenu> &menu : walk->opened) {
            if (menu && menu->isVisible())
                menu->close();
        }
        walk->opened.clear();
        closePopups();
    };
}

// A listing's end: read the menu, and have everything the walk opened closed. Listing leaves the
// screen as it found it; a menu left hanging would swallow the next click.
ClickFlow::Step readMenu(const std::shared_ptr<Walk> &walk, const QMenu *menu)
{
    walk->leaf.insert(QStringLiteral("entries"), menu_walker::entriesOf(menu->actions()));
    return ClickFlow::Step::Close;
}

// Runs a walk: `steps` click its first entry, and what every walk does from there on is added.
void startWalk(const std::shared_ptr<Walk> &walk, QList<ClickFlow::Fn> steps,
               const Dispatcher::Resolver &resolve, Dispatcher::Rejecter reject,
               const QString &stageTimeoutMessage)
{
    for (int depth = 1; depth < walk->path.size(); ++depth)
        steps.append(levelStage(walk, depth));
    if (walk->listing && !walk->path.isEmpty()) {
        steps.append([walk](ClickFlow &) {
            const QMenu *menu = openedMenu(walk, walk->path.size() - 1);
            return menu ? readMenu(walk, menu) : awaitMenu(*walk);
        });
    }
    new ClickFlow(steps, [walk, resolve](const QVariant &) { resolve(walk->leaf); },
                  std::move(reject), closeOpened(walk), stageTimeoutMessage);
}

// A walk that begins at the menu bar.
void walkFromBar(QMenuBar *bar, const std::shared_ptr<Walk> &walk,
                 const Dispatcher::Resolver &resolve, Dispatcher::Rejecter reject)
{
    // QMenuBar pops the menu up on the press; nothing here blocks, because popup() runs no
    // nested loop.
    const QPointer<QMenuBar> guard(bar);
    const ClickFlow::Fn first = [guard, walk](ClickFlow &flow) {
        if (!guard)
            throw CommandError(ErrorCode::Stale, QStringLiteral("the menu bar was destroyed"));
        // A menu left open would take the first click for one that is to close it.
        if (closePopups(guard))
            return ClickFlow::Step::Wait;
        QAction *entry =
            entryToClick(*walk, 0, guard->actions(), QStringLiteral("the menu bar"));
        const QRect area = barRect(guard, entry);
        // A click that a modal dialog swallows, say, used to end in "a menu did not appear".
        const QString why = WidgetBackend::clickProblem(guard, area.center());
        if (!why.isEmpty()) {
            if (!walk->sinceBlocked.isValid())
                walk->sinceBlocked.start();
            if (walk->sinceBlocked.elapsed() < BlockedMs)
                return ClickFlow::Step::Wait;
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("the menu bar cannot be clicked: %1").arg(why));
        }
        clickEntry(flow, walk, 0, guard, entry, area);
        return ClickFlow::Step::Next;
    };
    startWalk(walk, {first}, resolve, std::move(reject),
              QStringLiteral("a menu did not appear after being clicked (stage %1)"));
}

// A walk that begins with a right-click.
void walkFromContextMenu(QWidget *target, const QPoint &point, const std::shared_ptr<Walk> &walk,
                         const Dispatcher::Resolver &resolve, Dispatcher::Rejecter reject)
{
    const QPointer<QWidget> guard(target);
    const ClickFlow::Fn open = [guard, point](ClickFlow &flow) {
        if (!guard)
            throw CommandError(ErrorCode::Stale, QStringLiteral("the target was destroyed"));
        if (closePopups(guard))
            return ClickFlow::Step::Wait;
        flow.rightClick(guard, point);
        return ClickFlow::Step::Next;
    };
    // The menu the right-click opened is whatever popup now holds the grab -- a context menu is
    // application-built, so there is no widget relationship to follow to it.
    const ClickFlow::Fn first = [walk](ClickFlow &flow) {
        auto *menu = qobject_cast<QMenu *>(QApplication::activePopupWidget());
        if (!menu || !menu->isVisible())
            return ClickFlow::Step::Wait;
        walk->opened.append(menu);
        if (walk->path.isEmpty())
            return readMenu(walk, menu);
        QAction *entry =
            entryToClick(*walk, 0, menu->actions(), QStringLiteral("the context menu"));
        clickEntry(flow, walk, 0, menu, entry, entryRect(menu, entry));
        return ClickFlow::Step::Next;
    };
    startWalk(walk, {open, first}, resolve, std::move(reject),
              QStringLiteral("the context menu did not appear after the right-click (stage %1)"));
}

} // namespace

namespace menu_walker {

QAction *findEntry(const QList<QAction *> &actions, const QString &wanted, const QString &context)
{
    const QList<QAction *> shown = shownEntries(actions);
    QStringList available;
    QStringList numbered;
    QAction *found = nullptr;
    for (int i = 0; i < shown.size(); ++i) {
        available.append(actionLabel(shown.at(i)));
        if (available.last() != wanted)
            continue;
        numbered.append(QStringLiteral("'%1 [%2]'").arg(wanted, QString::number(i)));
        found = shown.at(i);
    }
    if (numbered.size() > 1) {
        throw CommandError(ErrorCode::Ambiguous,
                           QStringLiteral("%1 menu entries under %2 read '%3'; add the place of "
                                          "the one that is meant, counted from 0: %4")
                               .arg(QString::number(numbered.size()), context, wanted,
                                    numbered.join(QStringLiteral(", "))),
                           {{QStringLiteral("total"), int(numbered.size())}});
    }
    if (found)
        return found;

    static const QRegularExpression withPlace(QStringLiteral("^(.*) \\[(\\d+)\\]$"));
    const QRegularExpressionMatch match = withPlace.match(wanted);
    const int place = match.captured(2).toInt();
    if (match.hasMatch() && available.value(place) == match.captured(1))
        return shown.at(place);

    for (const QAction *action : actions) {
        if (!action->isSeparator() && !action->isVisible() && actionLabel(action) == wanted) {
            throw CommandError(ErrorCode::NotActionable,
                               QStringLiteral("the menu entry '%1' under %2 is hidden")
                                   .arg(wanted, context));
        }
    }
    // An empty menu used to end its message on "there is: " and nothing else, which reads as a
    // truncated error rather than as the answer.
    const QString there = available.isEmpty()
                              ? QStringLiteral("the menu is empty")
                              : QStringLiteral("there is: ") + available.join(QStringLiteral(", "));
    throw CommandError(ErrorCode::NotFound, QStringLiteral("no menu entry '%1' under %2; %3")
                                                .arg(wanted, context, there));
}

QVariantList entriesOf(const QList<QAction *> &actions)
{
    QVariantList entries;
    const QList<QAction *> shown = shownEntries(actions);
    for (const QAction *action : shown) {
        QVariantMap entry;
        entry.insert(QStringLiteral("text"), actionLabel(action));
        entry.insert(QStringLiteral("enabled"), action->isEnabled());
        entry.insert(QStringLiteral("checkable"), action->isCheckable());
        entry.insert(QStringLiteral("checked"), action->isChecked());
        entry.insert(QStringLiteral("submenu"), action->menu() != nullptr);
        entries.append(entry);
    }
    return entries;
}

void listMenu(QMenuBar *bar, const QStringList &path,
              Dispatcher::Resolver resolve, Dispatcher::Rejecter reject)
{
    if (path.isEmpty()) {
        QVariantMap out;
        out.insert(QStringLiteral("entries"), entriesOf(bar->actions()));
        resolve(out);
        return;
    }
    walkFromBar(bar, std::make_shared<Walk>(path, true), resolve, std::move(reject));
}

void listContextMenu(QWidget *target, const QPoint &point, const QStringList &path,
                     Dispatcher::Resolver resolve, Dispatcher::Rejecter reject)
{
    walkFromContextMenu(target, point, std::make_shared<Walk>(path, true), resolve,
                        std::move(reject));
}

void walkMenu(QMenuBar *bar, const QStringList &path,
              Dispatcher::Resolver resolve, Dispatcher::Rejecter reject)
{
    walkFromBar(bar, std::make_shared<Walk>(path, false), resolve, std::move(reject));
}

void walkContextMenu(QWidget *target, const QPoint &point, const QStringList &path,
                     Dispatcher::Resolver resolve, Dispatcher::Rejecter reject)
{
    walkFromContextMenu(target, point, std::make_shared<Walk>(path, false), resolve,
                        std::move(reject));
}

void selectComboEntry(QComboBox *combo, int index,
                      Dispatcher::Resolver resolve, Dispatcher::Rejecter reject)
{
    QList<ClickFlow::Fn> steps;
    const QPointer<QComboBox> guard(combo);

    // A click anywhere on a closed combo opens its popup, except on one whose text can be edited:
    // there the text takes the click, and only the arrow opens it.
    steps.append([guard](ClickFlow &flow) {
        if (!guard)
            throw CommandError(ErrorCode::Stale, QStringLiteral("the combo box was destroyed"));
        if (closePopups(guard))
            return ClickFlow::Step::Wait;
        QRect area = guard->rect();
        QPoint arrow;
        if (guard->isEditable()
            && WidgetBackend::partPoint(guard, QStringLiteral("combo_arrow"), &arrow)) {
            area = QRect(arrow, QSize(1, 1));
        }
        flow.click(guard, area, QEvent::MouseButtonPress);
        return ClickFlow::Step::Next;
    });

    // Wait for the popup, then click the row in its view. The scroll is programmatic because
    // that is what the popup itself does to show the current entry; the choice is still a click.
    steps.append([guard, index](ClickFlow &flow) {
        if (!guard)
            throw CommandError(ErrorCode::Stale, QStringLiteral("the combo box was destroyed"));
        QAbstractItemView *view = guard->view();
        if (!view || !view->isVisible())
            return ClickFlow::Step::Wait;
        const QModelIndex item =
            guard->model()->index(index, guard->modelColumn(), guard->rootModelIndex());
        const QRect shown = WidgetBackend::revealItem(view, item);
        if (shown.isEmpty())
            return ClickFlow::Step::Wait;
        flow.click(view->viewport(), shown, QEvent::MouseButtonRelease);
        return ClickFlow::Step::Next;
    });

    auto cleanup = [guard]() {
        if (guard)
            guard->hidePopup();
    };

    new ClickFlow(steps, std::move(resolve), std::move(reject), cleanup,
                  QStringLiteral("the combo popup did not appear after being clicked (stage %1)"));
}

} // namespace menu_walker

} // namespace liberaqt
