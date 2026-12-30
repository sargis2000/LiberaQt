// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QElapsedTimer>
#include <QFile>
#include <QObject>
#include <functional>

namespace liberaqt {

// "Is the UI settled?" -- the single most important heuristic in a GUI automation tool.
//
// Layered, cheapest check first:
//   1. The event loop has kept up for `quietMs`: every tick came when it was due.
//   2. No QAbstractAnimation is running (covers QPropertyAnimation and Quick transitions).
//   3. Optionally: no QNetworkReply is in flight (opt-in; requires the app to use QNetworkAccessManager).
//   4. One extra event loop turn, so deferred deletes and queued connections have run.
//
// Each layer is independently disableable, because every app has one that does not apply --
// a permanently-running animation is common, and a policy that cannot be relaxed is a policy that
// gets worked around with sleep().
//
// The wait is *driven by* the event loop, never pumps it. Pumping (processEvents) from inside a
// command handler strands the reply whenever the pump makes the application enter a nested loop
// of its own -- a modal QDialog::exec() during startup is enough, and real applications do that.
// Timers keep ticking inside a nested loop instead, and the last tick has no delay: such a timer
// runs only once everything queued ahead of it has been delivered, so it is itself the proof that
// the queue drained.
class IdleTracker : public QObject
{
    Q_OBJECT
public:
    // Called with the milliseconds waited, or -1 if the UI never settled within the timeout.
    using Done = std::function<void(int waitedMs)>;

    explicit IdleTracker(QObject *parent = nullptr);

    // Returns immediately. `done` is invoked later, from the event loop.
    void waitForIdle(int quietMs, bool animations, bool network, int timeoutMs, Done done);

    bool hasRunningAnimations() const;
    bool hasPendingNetwork() const;

private:
    void tick();
    void tickAfter(int pauseMs);
    void finish(int waitedMs);
    qint64 ownTime();
    qint64 waitedForProcessor();

    // A tick arriving more than this late means the loop is still congested, so the quiet window
    // starts over.
    static constexpr int LateMs = 8;

    // How long the loop may sleep between two ticks. Without a pause the wait takes a whole
    // processor, and Linux then shares that out like any busy program's: beside three others, or
    // in a container limited to a quarter of a processor, every tick was late and an application
    // that did nothing was never idle. One that sleeps is woken when it is due.
    //
    // Windows runs a thread with a window ahead of the others as it is, and its timers can be as
    // coarse as 15.6 ms, which would make every tick late.
#ifdef Q_OS_WIN
    static constexpr int PauseMs = 0;
#else
    static constexpr int PauseMs = 1;
#endif

    int m_quietMs = 0;
    int m_timeoutMs = 0;
    bool m_animations = false;
    bool m_network = false;
    QElapsedTimer m_clock;        // not the calendar's, which Windows may move in steps of 15.6 ms
    QFile m_schedule;             // open where the kernel says how long a thread has waited
    qint64 m_waitedBefore = 0;    // nanoseconds, as are the two below
    qint64 m_quietSince = 0;
    qint64 m_lastTickAt = 0;
    int m_pauseMs = 0;            // before the tick that comes next
    Done m_done;
};

} // namespace liberaqt
