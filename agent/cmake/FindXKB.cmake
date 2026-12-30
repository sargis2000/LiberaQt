# Stands in for the FindXKB module Qt 6 brings.
#
# On Linux, Qt 6's private QtGui names the system's xkbcommon, which only Qt's own sources use.
# Without its development package CMake refused to generate anything, so building an agent needed a
# library the agent has no use for.
if(NOT TARGET XKB::XKB)
  add_library(XKB::XKB INTERFACE IMPORTED)
endif()
set(XKB_FOUND TRUE)
