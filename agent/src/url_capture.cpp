// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#include "url_capture.h"

#include <QDesktopServices>
#include <QDir>
#include <QFileInfo>
#include <QMutexLocker>
#include <QVariantMap>

#ifdef Q_OS_WIN
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#  include <shellapi.h>
#  include <tlhelp32.h>
#  include <vector>
#endif

namespace liberaqt {

namespace {
// Never destroyed: QDesktopServices and the patched import tables keep pointers into it for as
// long as a capture runs, and the application may open a URL during its own shutdown.
UrlCapture *s_instance = nullptr;

thread_local bool t_passingThrough = false;

// Passes one open on to the desktop with recording suppressed for this thread.
template <typename F>
auto passThrough(F &&open) -> decltype(open())
{
    const bool was = t_passingThrough;
    t_passingThrough = true;
    auto result = open();
    t_passingThrough = was;
    return result;
}

// What a shell "open" of a program would start rather than show, so it is never captured.
bool isProgram(const QString &path)
{
    static const QStringList programs = {
        QStringLiteral("exe"), QStringLiteral("com"), QStringLiteral("bat"),
        QStringLiteral("cmd"), QStringLiteral("msi"), QStringLiteral("lnk"),
        QStringLiteral("ps1"), QStringLiteral("vbs"), QStringLiteral("scr"),
        QStringLiteral("cpl"), QStringLiteral("msc"), QStringLiteral("sh"),
        QStringLiteral("appimage")};
    return programs.contains(QFileInfo(path).suffix().toLower());
}

#ifdef Q_OS_WIN
// ------------------------------------------------------------------ the Windows shell route

struct Route
{
    const char *name;   // as exported by shell32.dll
    void *hook;
    void *real = nullptr;
};

struct Patch
{
    void **slot;
    void *original;
    void *hook;
};

std::vector<Patch> s_patches;   // guarded by s_patchMutex
QMutex s_patchMutex;

HINSTANCE WINAPI hookShellExecuteA(HWND, LPCSTR, LPCSTR, LPCSTR, LPCSTR, INT);
HINSTANCE WINAPI hookShellExecuteW(HWND, LPCWSTR, LPCWSTR, LPCWSTR, LPCWSTR, INT);
BOOL WINAPI hookShellExecuteExA(SHELLEXECUTEINFOA *);
BOOL WINAPI hookShellExecuteExW(SHELLEXECUTEINFOW *);

Route s_routes[] = {
    {"ShellExecuteA", reinterpret_cast<void *>(&hookShellExecuteA)},
    {"ShellExecuteW", reinterpret_cast<void *>(&hookShellExecuteW)},
    {"ShellExecuteExA", reinterpret_cast<void *>(&hookShellExecuteExA)},
    {"ShellExecuteExW", reinterpret_cast<void *>(&hookShellExecuteExW)},
};

template <typename T>
T realOf(int index)
{
    return reinterpret_cast<T>(s_routes[index].real);
}

// Only "open" -- or no verb, which means the default, almost always open -- shows a document.
bool isOpenVerb(const QString &verb)
{
    return verb.isEmpty() || verb.compare(QStringLiteral("open"), Qt::CaseInsensitive) == 0;
}

// Decides one shell call: returns the URL to record, or an invalid one to let it through.
QUrl shellTarget(const QString &verb, const QString &file, const QString &directory)
{
    if (t_passingThrough || !s_instance || !isOpenVerb(verb) || file.isEmpty())
        return QUrl();
    return s_instance->capturable(file, directory);
}

constexpr INT_PTR ShellSuccess = 42;   // anything above 32 is success to a ShellExecute caller

HINSTANCE WINAPI hookShellExecuteA(HWND hwnd, LPCSTR verb, LPCSTR file, LPCSTR params,
                                   LPCSTR dir, INT show)
{
    auto real = realOf<decltype(&ShellExecuteA)>(0);
    const QUrl url = shellTarget(QString::fromLocal8Bit(verb ? verb : ""),
                                 QString::fromLocal8Bit(file ? file : ""),
                                 QString::fromLocal8Bit(dir ? dir : ""));
    if (!url.isValid())
        return real(hwnd, verb, file, params, dir, show);
    const bool through = s_instance->passthrough();
    HINSTANCE result = reinterpret_cast<HINSTANCE>(ShellSuccess);
    if (through)
        result = passThrough([&] { return real(hwnd, verb, file, params, dir, show); });
    s_instance->record(url, QStringLiteral("ShellExecuteA"), through,
                       through && reinterpret_cast<INT_PTR>(result) > 32);
    return result;
}

HINSTANCE WINAPI hookShellExecuteW(HWND hwnd, LPCWSTR verb, LPCWSTR file, LPCWSTR params,
                                   LPCWSTR dir, INT show)
{
    auto real = realOf<decltype(&ShellExecuteW)>(1);
    const QUrl url = shellTarget(QString::fromWCharArray(verb ? verb : L""),
                                 QString::fromWCharArray(file ? file : L""),
                                 QString::fromWCharArray(dir ? dir : L""));
    if (!url.isValid())
        return real(hwnd, verb, file, params, dir, show);
    const bool through = s_instance->passthrough();
    HINSTANCE result = reinterpret_cast<HINSTANCE>(ShellSuccess);
    if (through)
        result = passThrough([&] { return real(hwnd, verb, file, params, dir, show); });
    s_instance->record(url, QStringLiteral("ShellExecuteW"), through,
                       through && reinterpret_cast<INT_PTR>(result) > 32);
    return result;
}

// A swallowed ShellExecuteEx reports success with no process, which is what the shell itself
// reports when a running browser takes the URL over.
template <typename Info>
void reportSwallowed(Info *info)
{
    info->hInstApp = reinterpret_cast<HINSTANCE>(ShellSuccess);
    if (info->fMask & SEE_MASK_NOCLOSEPROCESS)
        info->hProcess = nullptr;
}

BOOL WINAPI hookShellExecuteExA(SHELLEXECUTEINFOA *info)
{
    auto real = realOf<decltype(&ShellExecuteExA)>(2);
    // A PIDL or a class key names the target some other way than lpFile; leave those alone.
    const bool byName = info && !(info->fMask & (SEE_MASK_IDLIST | SEE_MASK_CLASSNAME));
    const QUrl url = byName ? shellTarget(QString::fromLocal8Bit(info->lpVerb ? info->lpVerb : ""),
                                          QString::fromLocal8Bit(info->lpFile ? info->lpFile : ""),
                                          QString::fromLocal8Bit(info->lpDirectory
                                                                 ? info->lpDirectory : ""))
                            : QUrl();
    if (!url.isValid())
        return real(info);
    const bool through = s_instance->passthrough();
    BOOL ok = TRUE;
    if (through)
        ok = passThrough([&] { return real(info); });
    else
        reportSwallowed(info);
    s_instance->record(url, QStringLiteral("ShellExecuteExA"), through, through && ok);
    return ok;
}

BOOL WINAPI hookShellExecuteExW(SHELLEXECUTEINFOW *info)
{
    auto real = realOf<decltype(&ShellExecuteExW)>(3);
    const bool byName = info && !(info->fMask & (SEE_MASK_IDLIST | SEE_MASK_CLASSNAME));
    const QUrl url = byName ? shellTarget(QString::fromWCharArray(info->lpVerb ? info->lpVerb : L""),
                                          QString::fromWCharArray(info->lpFile ? info->lpFile : L""),
                                          QString::fromWCharArray(info->lpDirectory
                                                                  ? info->lpDirectory : L""))
                            : QUrl();
    if (!url.isValid())
        return real(info);
    const bool through = s_instance->passthrough();
    BOOL ok = TRUE;
    if (through)
        ok = passThrough([&] { return real(info); });
    else
        reportSwallowed(info);
    s_instance->record(url, QStringLiteral("ShellExecuteExW"), through, through && ok);
    return ok;
}

bool writeSlot(void **slot, void *value)
{
    DWORD old = 0;
    if (!VirtualProtect(slot, sizeof(void *), PAGE_READWRITE, &old))
        return false;
    *slot = value;   // pointer-sized and aligned, so a thread calling through it sees one or the other
    VirtualProtect(slot, sizeof(void *), old, &old);
    return true;
}

// Points one module's shell32 imports at the recorders. Imports are matched by the address they
// hold rather than by name, which also covers a module whose name table was stripped.
void patchModule(HMODULE module)
{
    auto *base = reinterpret_cast<BYTE *>(module);
    const auto *dos = reinterpret_cast<const IMAGE_DOS_HEADER *>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE)
        return;
    const auto *nt = reinterpret_cast<const IMAGE_NT_HEADERS *>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE)
        return;
    const IMAGE_DATA_DIRECTORY &imports =
        nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!imports.VirtualAddress || !imports.Size)
        return;

    for (auto *desc = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR *>(base + imports.VirtualAddress);
         desc->Name; ++desc) {
        if (_stricmp(reinterpret_cast<const char *>(base + desc->Name), "shell32.dll") != 0)
            continue;
        for (auto *thunk = reinterpret_cast<IMAGE_THUNK_DATA *>(base + desc->FirstThunk);
             thunk->u1.Function; ++thunk) {
            void **slot = reinterpret_cast<void **>(&thunk->u1.Function);
            for (const Route &route : s_routes) {
                if (route.real && *slot == route.real && writeSlot(slot, route.hook))
                    s_patches.push_back({slot, route.real, route.hook});
            }
        }
    }
}

// Returns the routes now intercepted.
QStringList installShellRoute()
{
    HMODULE shell32 = LoadLibraryW(L"shell32.dll");
    if (!shell32)
        return {};
    for (Route &route : s_routes)
        route.real = reinterpret_cast<void *>(GetProcAddress(shell32, route.name));

    HMODULE self = nullptr;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS
                           | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       reinterpret_cast<LPCWSTR>(&installShellRoute), &self);

    QMutexLocker lock(&s_patchMutex);
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, GetCurrentProcessId());
    if (snapshot != INVALID_HANDLE_VALUE) {
        MODULEENTRY32W entry;
        entry.dwSize = sizeof(entry);
        for (BOOL more = Module32FirstW(snapshot, &entry); more;
             more = Module32NextW(snapshot, &entry)) {
            if (entry.hModule != self)
                patchModule(entry.hModule);
        }
        CloseHandle(snapshot);
    }

    QStringList routes;
    for (const Patch &patch : s_patches) {
        for (const Route &route : s_routes) {
            const QString name = QString::fromLatin1(route.name);
            if (patch.hook == route.hook && !routes.contains(name))
                routes << name;
        }
    }
    return routes;
}

void removeShellRoute()
{
    QMutexLocker lock(&s_patchMutex);
    for (const Patch &patch : s_patches) {
        if (*patch.slot == patch.hook)
            writeSlot(patch.slot, patch.original);
    }
    s_patches.clear();
}
#else
QStringList installShellRoute() { return {}; }
void removeShellRoute() {}
#endif
} // namespace

bool urlCapturePassingThrough()
{
    return t_passingThrough;
}

UrlCapture &UrlCapture::instance()
{
    if (!s_instance)
        s_instance = new UrlCapture;
    return *s_instance;
}

void UrlCapture::releaseIfActive()
{
    if (s_instance && s_instance->active())
        s_instance->stop();
}

QStringList UrlCapture::start(const QStringList &schemes, bool passthrough)
{
    stop();
    {
        QMutexLocker lock(&m_mutex);
        m_schemes = schemes;
        m_passthrough = passthrough;
        m_opened.clear();
        m_sequence = 0;
        m_clock.start();
    }
    for (const QString &scheme : schemes)
        QDesktopServices::setUrlHandler(scheme, this, "handleUrl");
    return QStringList{QStringLiteral("QDesktopServices")} + installShellRoute();
}

QStringList UrlCapture::stop()
{
    removeShellRoute();
    QStringList released;
    {
        QMutexLocker lock(&m_mutex);
        released.swap(m_schemes);
    }
    for (const QString &scheme : released)
        QDesktopServices::unsetUrlHandler(scheme);
    return released;
}

bool UrlCapture::active() const
{
    QMutexLocker lock(&m_mutex);
    return !m_schemes.isEmpty();
}

QStringList UrlCapture::schemes() const
{
    QMutexLocker lock(&m_mutex);
    return m_schemes;
}

bool UrlCapture::passthrough() const
{
    QMutexLocker lock(&m_mutex);
    return m_passthrough;
}

QUrl UrlCapture::capturable(const QString &target, const QString &directory) const
{
    const QStringList captured = schemes();
    const QString trimmed = target.trimmed();
    // A one-letter "scheme" is a drive letter, so C:/x.html is a path, not a URL.
    const int colon = trimmed.indexOf(QLatin1Char(':'));
    if (colon > 1) {
        const QUrl url(trimmed);
        if (url.isValid() && captured.contains(url.scheme().toLower()))
            return url;
        if (url.isValid() && url.scheme().size() > 1)
            return QUrl();
    }
    if (!captured.contains(QStringLiteral("file")))
        return QUrl();
    QString path = QDir::fromNativeSeparators(trimmed);
    if (QFileInfo(path).isRelative() && !directory.isEmpty())
        path = QDir(QDir::fromNativeSeparators(directory)).filePath(path);
    // A folder opens a file manager, and a program runs: neither is a document being shown.
    if (QFileInfo(path).isDir() || isProgram(path))
        return QUrl();
    return QUrl::fromLocalFile(QDir::cleanPath(path));
}

void UrlCapture::record(const QUrl &url, const QString &via, bool passedThrough,
                        bool openedByDesktop)
{
    QVariantMap entry;
    // Encoded, so it can be fetched as it stands; a local file is also given as a native path,
    // which only this side can convert correctly for its own platform.
    entry.insert(QStringLiteral("url"), QString::fromUtf8(url.toEncoded()));
    entry.insert(QStringLiteral("scheme"), url.scheme());
    if (url.isLocalFile())
        entry.insert(QStringLiteral("local_file"), url.toLocalFile());
    entry.insert(QStringLiteral("via"), via);
    entry.insert(QStringLiteral("passed_through"), passedThrough);
    if (passedThrough)
        entry.insert(QStringLiteral("opened_by_desktop"), openedByDesktop);

    QMutexLocker lock(&m_mutex);
    entry.insert(QStringLiteral("sequence"), ++m_sequence);
    entry.insert(QStringLiteral("elapsed_ms"), static_cast<qint64>(m_clock.elapsed()));
    m_opened.append(entry);
}

QVariantList UrlCapture::opened(bool clear)
{
    QMutexLocker lock(&m_mutex);
    QVariantList out = m_opened;
    if (clear)
        m_opened.clear();
    return out;
}

void UrlCapture::handleUrl(const QUrl &url)
{
    const bool through = passthrough();
    // Called from inside a handler, openUrl skips the handlers and goes straight to the platform
    // (QDesktopServices guards against exactly this recursion; its registry lock is recursive),
    // so this opens the URL as though nothing had been registered. On Windows that ends in
    // ShellExecuteW, which must not record it a second time.
    const bool opened = through && passThrough([&] { return QDesktopServices::openUrl(url); });
    record(url, QStringLiteral("QDesktopServices"), through, opened);
}

} // namespace liberaqt
