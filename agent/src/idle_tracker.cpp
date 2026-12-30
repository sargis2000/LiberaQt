// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "idle_tracker.h"

#include <QAbstractAnimation>
#include <QCoreApplication>
#include <QTimer>

#ifdef Q_OS_LINUX
#  include <sys/syscall.h>
#  include <unistd.h>
#endif

namespace liberaqt {

namespace {
constexpr qint64 NsPerMs = 1000 * 1000;
} // namespace

IdleTracker::IdleTracker(QObject *parent)
    : QObject(parent)
{
}

bool IdleTracker::hasRunningAnimations() const
{
    // TODO(m2): walk QUnifiedTimer's registered animations. Qt exposes no public API for this,
    // so the real implementation tracks QAbstractAnimation::stateChanged via a global event
    // filter on QEvent::ChildAdded, which is intrusive but reliable.
    return false;
}

bool IdleTracker::hasPendingNetwork() const
{
    // TODO(m4): opt-in QNetworkAccessManager instrumentation.
    return false;
}

void IdleTracker::waitForIdle(int quietMs, bool animations, bool network, int timeoutMs, Done done)
{
    m_quietMs = quietMs;
    m_timeoutMs = timeoutMs;
    m_animations = animations;
    m_network = network;
    m_done = std::move(done);

#ifdef Q_OS_LINUX
    // By the thread's own number: "thread-self" is not there before Linux 3.17.
    m_schedule.setFileName(QStringLiteral("/proc/self/task/%1/schedstat")
                               .arg(qint64(::syscall(SYS_gettid))));
    static_cast<void>(m_schedule.open(QIODevice::ReadOnly | QIODevice::Unbuffered));
#endif
    m_waitedBefore = waitedForProcessor();
    m_clock.start();
    tickAfter(PauseMs);
}

// Nanoseconds in which this thread was ready to run and other programs had the processors, as
// far as the system tells: "<ran> <waited> <times>" on Linux.
qint64 IdleTracker::waitedForProcessor()
{
    if (!m_schedule.isOpen() || !m_schedule.seek(0))
        return 0;
    return m_schedule.read(96).split(' ').value(1).toLongLong();
}

// The time that has passed for this thread. What it spent waiting for a processor says how busy
// the machine is, not the application, so a tick held up by that alone is not late.
qint64 IdleTracker::ownTime()
{
    return m_clock.nsecsElapsed() - (waitedForProcessor() - m_waitedBefore);
}

void IdleTracker::tickAfter(int pauseMs)
{
    m_pauseMs = pauseMs;
    QTimer::singleShot(pauseMs, this, &IdleTracker::tick);
}

void IdleTracker::tick()
{
    const qint64 now = ownTime();

    // How late was this tick? A prompt one means the loop had nothing else to do; a late one
    // means it is still working through a backlog.
    const bool congested = now - m_lastTickAt > (m_pauseMs + LateMs) * NsPerMs;
    m_lastTickAt = now;

    const bool busy = congested
                      || (m_animations && hasRunningAnimations())
                      || (m_network && hasPendingNetwork());
    if (busy)
        m_quietSince = now;

    const bool settled = !busy && now - m_quietSince >= m_quietMs * NsPerMs;
    if (settled && m_pauseMs == 0)
        finish(static_cast<int>(m_clock.elapsed()));
    else if (m_clock.elapsed() >= m_timeoutMs)
        finish(-1);
    else
        tickAfter(settled ? 0 : PauseMs);
}

void IdleTracker::finish(int waitedMs)
{
    // One more turn so deferred deletes and queued connections posted by the last events have
    // run before we call the UI settled.
    if (waitedMs >= 0)
        QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
    const Done done = m_done;
    m_done = nullptr;
    if (done)
        done(waitedMs);
    deleteLater();
}

} // namespace liberaqt
