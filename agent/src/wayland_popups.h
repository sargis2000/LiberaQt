// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

#include <QObject>

namespace liberaqt {

// Lets the application's popups open on Wayland, where they need a click of a person's.
//
// Qt asks the compositor for a grab with every menu, combo box list and completer, so that a click
// anywhere else closes it. A compositor gives one only to what a person has just clicked or typed,
// and Qt names that event by its number. The agent's clicks do not come from the compositor, so Qt
// named an older event, or had none to name:
//
//  * The compositor closed the menu again, the moment after it had opened.
//  * A submenu ended the application, "The Wayland connection experienced a fatal error": to grab
//    on top of a popup that the compositor has closed breaks the protocol.
//  * From Qt 6.9 on no menu opened at all while the mouse was over another program, because the
//    application had been given no event yet.
//
// A tooltip takes no grab, and is otherwise the same kind of surface. Qt looks at the type of the
// window when it creates that surface, so a popup is a tooltip then, and at no other time. What a
// grab is for, Qt does by itself within the application, as it does on other platforms.
//
// Popups and tooltips also need a window to open over. For one that was given none, Qt takes the
// window that got the last real input, and from 6.9 on it shows nothing when there was none.
class WaylandPopups : public QObject
{
public:
    // Only does something on Wayland.
    static void install(QObject *parent);

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    using QObject::QObject;
};

} // namespace liberaqt
