// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Sargis Khachatryan
#pragma once

class QPoint;
class QWindow;

// Drag and drop with the agent's mouse, for what an application drags with QDrag.
//
// QDrag::exec() hands the drag to the platform, which follows the real mouse from there. The
// agent's is not one. On Windows the system waited for the real mouse to move, in a call that runs
// nothing of Qt's: the application stood still, and the agent in it. X11 dropped where the real
// pointer was, on whatever window is in front there, and the offscreen platform drags nothing.
//
// So a drag that the agent's mouse has begun is carried out here, inside the application: the
// moves the agent sends move it, and the release drops it. One that somebody's own mouse has begun
// goes to the platform as ever.
namespace liberaqt::drag_and_drop {

// Takes over the drags of the agent's mouse. To be called before it presses a button.
void enable();

// Leaves them all to the platform again, and ends the one under way, if any, without a drop.
void disable();

// The window that a drag to this point of the screen is meant for. Another one of the
// application's may lie over it.
void aimAt(QWindow *window, const QPoint &point);

// Ends a drag that no button holds any longer.
void abandon();

} // namespace liberaqt::drag_and_drop
