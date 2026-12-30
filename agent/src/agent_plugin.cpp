// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "agent_plugin.h"
#include "agent.h"

#include <QCoreApplication>
#include <QLoggingCategory>
#include <QTimer>
#include <QVariant>

Q_LOGGING_CATEGORY(lcAgent, "liberaqt.agent")

#if defined(__GLIBC__)
// std::shared_ptr reads this variable to skip its atomics while a process has one thread. glibc
// has had it only since 2.32, so an agent built on a newer system asked for that version and could
// not load where Qt itself runs well: Ubuntu 20.04, Debian 11, RHEL 8. A copy of our own, saying
// "there may be more threads", which is always safe, leaves nothing newer than Qt needs.
extern "C" {
__attribute__((visibility("hidden"))) char __libc_single_threaded = 0;
}
#endif

namespace liberaqt {

AgentPlugin::AgentPlugin(QObject *parent)
    : QGenericPlugin(parent)
{
    // Refuse to do anything unless the launcher explicitly asked for automation. This means a
    // binary that accidentally ships with the plugin present is inert in production.
    if (qEnvironmentVariableIsEmpty("LIBERAQT_TOKEN")) {
        qCDebug(lcAgent) << "LIBERAQT_TOKEN not set; agent stays dormant";
        return;
    }

    // One agent to a process. The launcher asks for every installed agent's key, since a child of
    // the application may need another one, and Qt also takes a plugin built against an older
    // minor version of its own. So an application could get two: two servers behind one port
    // file, and the client talked to whichever wrote it last.
    static const char armed[] = "liberaqtAgent";
    const QVariant other = qApp->property(armed);
    if (other.isValid()) {
        qCDebug(lcAgent) << "already served by" << other.toString() << "; this agent stays dormant";
        return;
    }
    qApp->setProperty(armed, QStringLiteral(LIBERAQT_PLUGIN_KEY));

    // We are constructed from inside the QGuiApplication constructor: too early to create widgets
    // or bind sockets safely. Defer to the first event loop iteration.
    QTimer::singleShot(0, qApp, [] { Agent::instance().start(); });

    qCWarning(lcAgent) << "liberaqt agent armed -- this process is remotely automatable. "
                          "Never ship this plugin in a production build.";
}

QObject *AgentPlugin::create(const QString &, const QString &)
{
    return nullptr; // side-effect-only plugin
}

} // namespace liberaqt
