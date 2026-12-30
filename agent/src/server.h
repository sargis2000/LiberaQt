// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include "loopback.h"

#include <QObject>
#include <QVariantMap>

namespace liberaqt {

class Dispatcher;

// Newline-delimited JSON over a loopback TCP socket. One client at a time.
//
// The socket lives on the GUI thread in this skeleton for simplicity. Milestone 1 moves it to a
// worker thread and marshals every handler back with a queued invocation, so that a blocked GUI
// thread produces a clean client-side timeout instead of a hang.
class Server : public QObject
{
    Q_OBJECT
public:
    explicit Server(Dispatcher &dispatcher, QObject *parent = nullptr);
    ~Server() override;

    bool listen(quint16 port, const QString &token);
    void close();

    quint16 port() const { return m_listener.port(); }
    QString errorString() const { return m_listener.errorString(); }

    void sendEvent(const QString &name, const QVariantMap &data);

private:
    void onConnected(Connection *connection);
    void onReceived(const QByteArray &data);
    void dropClient();
    void sendHello();
    void writeMessage(const QVariantMap &message);
    void handleLine(const QByteArray &line);

    Dispatcher &m_dispatcher;
    Listener m_listener;
    Connection *m_client = nullptr;
    QByteArray m_buffer;
    QString m_token;
    bool m_authenticated = false;
    bool m_dispatching = false;
};

} // namespace liberaqt
