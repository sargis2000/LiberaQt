// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QElapsedTimer>
#include <QMutex>
#include <QObject>
#include <QStringList>
#include <QUrl>
#include <QVariantList>

namespace liberaqt {

// Records the URLs and documents the application hands to the desktop -- a browser, a PDF
// viewer, a mail client -- instead of (or, with passthrough, as well as) letting them open.
//
// Two routes are covered, because real applications use both:
//
// * QDesktopServices::openUrl, the cross-platform Qt way, through setUrlHandler: Qt's own hook,
//   identical on Windows, Linux and macOS.
// * On Windows, the shell directly -- ShellExecuteA/W and ShellExecuteExA/W, which Libero's Help
//   menu calls from its non-Qt core. Every loaded module's import table is pointed at a recorder
//   for as long as the capture runs. Only "open" of a URL or a document is captured; starting a
//   program always goes through.
//
// Not seen: a module loaded after the capture started, a function looked up with GetProcAddress,
// and a browser started as a program (QProcess, CreateProcess, system("xdg-open ...")).
//
// Capturing replaces any handler the application registered with QDesktopServices for the same
// scheme, and Qt has no way to read one back, so releasing leaves the scheme with no handler at
// all. A capture is released when the client disconnects: a test that dies mid-capture must not
// leave the application's links going nowhere.
class UrlCapture : public QObject
{
    Q_OBJECT
public:
    static UrlCapture &instance();

    // Releases a capture if one is running, without creating the instance when none ever was.
    static void releaseIfActive();

    // Captures these schemes from now on, replacing an earlier capture and what it recorded.
    // With passthrough, each one is also opened by the desktop exactly as it would have been.
    // Returns the routes now intercepted, e.g. "QDesktopServices", "ShellExecuteA".
    QStringList start(const QStringList &schemes, bool passthrough);

    // Stops capturing. Returns the schemes that were captured.
    QStringList stop();

    bool active() const;
    QStringList schemes() const;
    bool passthrough() const;

    // Whether an open of this target -- a URL or a local path -- falls inside the capture: its
    // scheme is captured, or it is a document (not a program) and "file" is captured. Returns
    // the target as a URL when it does, an invalid one when it does not.
    QUrl capturable(const QString &target, const QString &directory = QString()) const;

    // Adds one entry; `via` names the route it came through.
    void record(const QUrl &url, const QString &via, bool passedThrough, bool openedByDesktop);

    // What was opened since capturing started, oldest first; `clear` forgets it afterwards.
    QVariantList opened(bool clear);

public slots:
    // Invoked by QDesktopServices::openUrl, by name, on whichever thread called it.
    void handleUrl(const QUrl &url);

private:
    UrlCapture() = default;

    mutable QMutex m_mutex;
    QStringList m_schemes;
    bool m_passthrough = false;
    QVariantList m_opened;
    QElapsedTimer m_clock;
    int m_sequence = 0;
};

// True while this thread is passing a captured open on to the desktop, so the route it goes
// through next (QDesktopServices on Windows ends in ShellExecuteW) does not record it twice.
bool urlCapturePassingThrough();

} // namespace liberaqt
