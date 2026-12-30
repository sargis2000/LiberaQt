// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "loopback.h"

#include <QElapsedTimer>
#include <QPointer>
#include <QSocketNotifier>
#include <QString>

#ifdef Q_OS_WIN
#  include <winsock2.h>
#else
#  include <arpa/inet.h>
#  include <cerrno>
#  include <fcntl.h>
#  include <netinet/in.h>
#  include <netinet/tcp.h>
#  include <poll.h>
#  include <sys/socket.h>
#  include <unistd.h>
#endif

namespace liberaqt {

namespace {

constexpr qintptr NoSocket = -1;

// How long finish() waits for the client. Less than a second, for select().
constexpr int FinishMs = 500;

#ifdef Q_OS_WIN
using Length = int;
constexpr int SendFlags = 0;
constexpr int Outgoing = SD_SEND;

int lastError() { return WSAGetLastError(); }
bool wouldBlock(int error) { return error == WSAEWOULDBLOCK; }
bool interrupted(int) { return false; }
void closeSocket(qintptr socket) { ::closesocket(static_cast<SOCKET>(socket)); }

void prepare(qintptr socket)
{
    u_long on = 1;
    ::ioctlsocket(static_cast<SOCKET>(socket), FIONBIO, &on);
    // A program the application starts would keep the connection open after the application.
    ::SetHandleInformation(reinterpret_cast<HANDLE>(socket), HANDLE_FLAG_INHERIT, 0);
}

// Waits until there is something to read, or room to write. Not with WSAPoll(), which MinGW 8
// keeps from a program that does not name a Windows version.
bool ready(qintptr socket, bool toRead, int ms)
{
    fd_set one;
    FD_ZERO(&one);
    FD_SET(static_cast<SOCKET>(socket), &one);
    timeval wait{0, ms * 1000};
    return ::select(0, toRead ? &one : nullptr, toRead ? nullptr : &one, nullptr, &wait) > 0;
}
#else
using SOCKET = int;
using Length = socklen_t;
constexpr int SendFlags = MSG_NOSIGNAL;     // an error to handle, not a SIGPIPE to die of
constexpr int Outgoing = SHUT_WR;

int lastError() { return errno; }
bool wouldBlock(int error) { return error == EAGAIN || error == EWOULDBLOCK; }
bool interrupted(int error) { return error == EINTR; }
void closeSocket(qintptr socket) { ::close(static_cast<int>(socket)); }

void prepare(qintptr socket)
{
    const int fd = static_cast<int>(socket);
    ::fcntl(fd, F_SETFL, ::fcntl(fd, F_GETFL) | O_NONBLOCK);
    // A program the application starts would keep the connection open after the application.
    ::fcntl(fd, F_SETFD, FD_CLOEXEC);
}

// Waits until there is something to read, or room to write.
bool ready(qintptr socket, bool toRead, int ms)
{
    pollfd one{static_cast<int>(socket), static_cast<short>(toRead ? POLLIN : POLLOUT), 0};
    return ::poll(&one, 1, ms) > 0;
}
#endif

template <typename T>
void setOption(qintptr socket, int level, int name, T value)
{
    ::setsockopt(static_cast<SOCKET>(socket), level, name,
                 reinterpret_cast<const char *>(&value), sizeof value);
}

} // namespace

// ------------------------------------------------------------------ one client

Connection::Connection(qintptr socket, QObject *parent)
    : QObject(parent)
    , m_socket(socket)
    , m_readable(new QSocketNotifier(socket, QSocketNotifier::Read, this))
    , m_writable(new QSocketNotifier(socket, QSocketNotifier::Write, this))
{
    prepare(m_socket);
    // A message goes out as it is written, not when the last one has been acknowledged.
    setOption(m_socket, IPPROTO_TCP, TCP_NODELAY, 1);
    m_writable->setEnabled(false);
    connect(m_readable, &QSocketNotifier::activated, this, &Connection::read);
    connect(m_writable, &QSocketNotifier::activated, this, &Connection::flush);
}

Connection::~Connection()
{
    close();
}

void Connection::close()
{
    if (m_socket == NoSocket)
        return;
    // The notifiers first: the number may belong to another socket right after.
    m_readable->setEnabled(false);
    m_writable->setEnabled(false);
    closeSocket(m_socket);
    m_socket = NoSocket;
}

void Connection::finish()
{
    if (m_socket == NoSocket)
        return;
    QElapsedTimer spent;
    spent.start();
    const auto waitTo = [&](bool read) {
        const int left = FinishMs - static_cast<int>(spent.elapsed());
        return left > 0 && ready(m_socket, read, left);
    };
    flush();
    while (!m_outgoing.isEmpty() && waitTo(false))
        flush();
    // The client lets go when it reads the end. Closing the socket before, with a request unread
    // in it, resets the connection, and Windows then takes back what the client has not read.
    const auto socket = static_cast<SOCKET>(m_socket);
    ::shutdown(socket, Outgoing);
    char unread[4096];
    while (waitTo(true) && ::recv(socket, unread, sizeof unread, 0) > 0) { }
    close();
}

void Connection::read()
{
    QByteArray data;
    bool ended = false;
    char chunk[16384];
    for (;;) {
        const auto count = ::recv(static_cast<SOCKET>(m_socket), chunk, sizeof chunk, 0);
        if (count > 0) {
            data.append(chunk, static_cast<int>(count));
            continue;
        }
        const int error = count < 0 ? lastError() : 0;
        if (count < 0 && interrupted(error))
            continue;
        ended = count == 0 || !wouldBlock(error);
        break;
    }
    if (ended)
        m_readable->setEnabled(false);

    // Whoever receives this may delete the connection.
    const QPointer<Connection> self(this);
    if (!data.isEmpty())
        emit received(data);
    if (ended && self)
        emit closed();
}

void Connection::write(const QByteArray &data)
{
    if (m_socket == NoSocket)
        return;
    m_outgoing += data;
    flush();
}

void Connection::flush()
{
    while (m_sent < m_outgoing.size()) {
        const auto count = ::send(static_cast<SOCKET>(m_socket), m_outgoing.constData() + m_sent,
                                  static_cast<Length>(m_outgoing.size() - m_sent), SendFlags);
        if (count >= 0) {
            m_sent += count;
            continue;
        }
        const int error = lastError();
        if (interrupted(error))
            continue;
        if (!wouldBlock(error))
            m_sent = m_outgoing.size();     // the client is gone, which read() is about to notice
        break;
    }
    const bool done = m_sent == m_outgoing.size();
    if (done) {
        m_outgoing.clear();
        m_sent = 0;
    }
    m_writable->setEnabled(!done);
}

// ------------------------------------------------------------------ the server

Listener::Listener(QObject *parent)
    : QObject(parent)
    , m_socket(NoSocket)
    , m_error(QStringLiteral("not listening"))
{
}

Listener::~Listener()
{
    close();
}

bool Listener::listen(quint16 port)
{
    close();
#ifdef Q_OS_WIN
    // Never taken back: the agent lives as long as the process, and WSACleanup() may not be called
    // from a library that is being unloaded.
    static const int started = [] {
        WSADATA data;
        return ::WSAStartup(MAKEWORD(2, 2), &data);
    }();
    Q_UNUSED(started);
#endif
    m_socket = static_cast<qintptr>(::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP));
    if (m_socket == NoSocket)
        return fail("socket");
    prepare(m_socket);
#ifdef Q_OS_WIN
    // Without it another program may bind the same port, and answer in the agent's place.
    setOption(m_socket, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, 1);
#else
    // A port asked for by number is free again right after the application that had it.
    setOption(m_socket, SOL_SOCKET, SO_REUSEADDR, 1);
#endif

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    address.sin_port = htons(port);
    auto *generic = reinterpret_cast<sockaddr *>(&address);
    Length length = sizeof address;
    if (::bind(static_cast<SOCKET>(m_socket), generic, length) != 0)
        return fail("bind");
    if (::listen(static_cast<SOCKET>(m_socket), 8) != 0)
        return fail("listen");
    if (::getsockname(static_cast<SOCKET>(m_socket), generic, &length) != 0)
        return fail("getsockname");

    m_port = ntohs(address.sin_port);
    m_error.clear();
    m_readable = new QSocketNotifier(m_socket, QSocketNotifier::Read, this);
    connect(m_readable, &QSocketNotifier::activated, this, &Listener::accept);
    return true;
}

void Listener::close()
{
    delete m_readable;
    m_readable = nullptr;
    if (m_socket != NoSocket)
        closeSocket(m_socket);
    m_socket = NoSocket;
    m_port = 0;
}

void Listener::accept()
{
    // One at a time: while another waits, the system reports it again.
    const auto socket =
        static_cast<qintptr>(::accept(static_cast<SOCKET>(m_socket), nullptr, nullptr));
    if (socket != NoSocket)
        emit connected(new Connection(socket));
}

bool Listener::fail(const char *what)
{
    const QString error = QStringLiteral("%1() failed with error %2")
                              .arg(QLatin1String(what)).arg(lastError());
    close();
    m_error = error;
    return false;
}

} // namespace liberaqt
