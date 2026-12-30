// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
//
// A TCP server for this machine only, on the system's own sockets.
//
// QtNetwork would do, but it is one library more than a Qt application has to bring, and the agent
// can count on nothing the application did not load itself. Without it the agent did not load at
// all; and on Linux the loader took the system's QtNetwork instead, whose Qt was another one, and
// Qt then ended the application: "Cannot mix incompatible Qt library".
#pragma once

#include <QByteArray>
#include <QObject>

class QSocketNotifier;

namespace liberaqt {

// One connected client. Never blocks: what the system does not take at once is sent later.
class Connection : public QObject
{
    Q_OBJECT
public:
    explicit Connection(qintptr socket, QObject *parent = nullptr);
    ~Connection() override;

    void write(const QByteArray &data);
    void close();
    // Closes it after the client has read everything. For when the application quits: nothing is
    // sent later then, and what the client has not read may be lost with the connection.
    void finish();

signals:
    void received(const QByteArray &data);
    // The other end has closed it, or it broke. close() does not emit this.
    void closed();

private:
    void read();
    void flush();

    qintptr m_socket;
    QSocketNotifier *m_readable;
    QSocketNotifier *m_writable;
    QByteArray m_outgoing;
    qsizetype m_sent = 0;       // how much of it has gone
};

// Listens on 127.0.0.1, and nowhere else: the agent is a remote-code-execution surface.
class Listener : public QObject
{
    Q_OBJECT
public:
    explicit Listener(QObject *parent = nullptr);
    ~Listener() override;

    // Port 0 lets the system choose one.
    bool listen(quint16 port);
    void close();

    quint16 port() const { return m_port; }
    QString errorString() const { return m_error; }

signals:
    // The receiver owns the connection.
    void connected(liberaqt::Connection *connection);

private:
    void accept();
    bool fail(const char *what);

    qintptr m_socket;
    QSocketNotifier *m_readable = nullptr;
    quint16 m_port = 0;
    QString m_error;
};

} // namespace liberaqt
