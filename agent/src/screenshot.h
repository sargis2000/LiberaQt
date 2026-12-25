// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QVariantMap>

namespace liberaqt {

class ObjectRegistry;

class Screenshot
{
public:
    // Grabs a widget, a window -- a widget's or a Qt Quick one -- or the part of its window a Qt
    // Quick item covers, or (with no handle) the active window. Returns base64 PNG. A dead handle
    // is Stale, and anything else given is refused, never swapped for another.
    static QVariantMap grab(ObjectRegistry &registry, const QVariantMap &params);
};

} // namespace liberaqt
