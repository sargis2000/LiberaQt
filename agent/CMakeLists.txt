cmake_minimum_required(VERSION 3.16)
project(liberaqt_agent LANGUAGES CXX VERSION 0.1.0)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# The agent is a Qt plugin, so it must be built against the SAME Qt minor version and the SAME
# compiler/stdlib as the application under test. Point CMAKE_PREFIX_PATH at that Qt install.
#   cmake -S agent -B build/agent -DCMAKE_PREFIX_PATH=/opt/Qt/6.7.2/gcc_64
find_package(QT NAMES Qt6 Qt5 REQUIRED COMPONENTS Core Gui Widgets)
if(UNIX AND NOT APPLE)
  # cmake/FindXKB.cmake answers for xkbcommon, which Qt asks for itself only since 6.10.
  list(PREPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
  find_package(XKB)
endif()
find_package(Qt${QT_VERSION_MAJOR} REQUIRED COMPONENTS Core Gui Widgets)
# Since Qt 6.10 a module's private headers are a package of their own, found only when asked for.
if(NOT TARGET Qt${QT_VERSION_MAJOR}::GuiPrivate)
  find_package(Qt${QT_VERSION_MAJOR} REQUIRED COMPONENTS GuiPrivate)
endif()

# Qt Quick support is optional at build time: an agent built without it still drives widget apps.
find_package(Qt${QT_VERSION_MAJOR} QUIET COMPONENTS Quick Qml QuickTest)
set(LIBERAQT_HAVE_QUICK ${Qt${QT_VERSION_MAJOR}Quick_FOUND})

message(STATUS "liberaqt agent: Qt ${QT_VERSION} (${CMAKE_CXX_COMPILER_ID}), quick=${LIBERAQT_HAVE_QUICK}")

if(QT_VERSION VERSION_LESS 5.15)
  message(FATAL_ERROR "liberaqt requires Qt 5.15 or newer")
endif()

set(LIBERAQT_SOURCES
  src/agent_plugin.cpp
  src/agent.cpp
  src/server.cpp
  src/loopback.cpp
  src/dispatcher.cpp
  src/item_handles.cpp
  src/item_search.cpp
  src/object_registry.cpp
  src/meta_invoke.cpp
  src/selector_engine.cpp
  src/widget_backend.cpp
  src/input_synth.cpp
  src/drag_and_drop.cpp
  src/menu_walker.cpp
  src/screenshot.cpp
  src/recorder.cpp
  src/idle_tracker.cpp
  src/signal_waiter.cpp
  src/url_capture.cpp
  src/value_codec.cpp
  src/wayland_popups.cpp
)

# Give this build a plugin key no other ABI can claim.
#
# Qt binds a plugin key to exactly one library -- qLoadPlugin takes the first match on
# QT_PLUGIN_PATH and never tries a second -- so two builds sharing a key cannot coexist on one
# path: the first directory wins and every other process gets nothing, silently. Pointer size
# alone is not enough to tell them apart, because a 64-bit MinGW plugin and a 64-bit MSVC plugin
# are equally unloadable in each other's process. Qt version, pointer size and compiler together
# are, so the key carries all three:
#
#   liberaqt_5_15_64_msvc     liberaqt_6_7_64_gnu     liberaqt_5_15_32_msvc
#
# Keep this in step with plugin_key_for() in src/liberaqt/agent_registry.py, which has to derive
# the same string from an install tag.
if(CMAKE_SIZEOF_VOID_P EQUAL 8)
  set(LIBERAQT_ABI_BITS 64)
else()
  set(LIBERAQT_ABI_BITS 32)
endif()

if(MSVC)
  set(LIBERAQT_ABI_COMPILER msvc)
elseif(CMAKE_CXX_COMPILER_ID STREQUAL "Clang" AND NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
  set(LIBERAQT_ABI_COMPILER clang)
else()
  # On Linux Clang's too: a plugin by either compiler loads there into a Qt by either.
  set(LIBERAQT_ABI_COMPILER gnu)
endif()

string(REGEX MATCH "^([0-9]+)\\.([0-9]+)" _liberaqt_qt_match "${Qt${QT_VERSION_MAJOR}_VERSION}")
set(LIBERAQT_PLUGIN_KEY
    "liberaqt_${CMAKE_MATCH_1}_${CMAKE_MATCH_2}_${LIBERAQT_ABI_BITS}_${LIBERAQT_ABI_COMPILER}")
message(STATUS "liberaqt agent: plugin key ${LIBERAQT_PLUGIN_KEY}")

# Ask the system only for libraries the agent uses. Qt 6's CMake files add libGLX and libOpenGL to
# everything that links QtGui, which itself loads libGL, so a machine that runs the application
# need not have libOpenGL: the loader then refuses the plugin, Qt says nothing, and no agent ever
# appears. --as-needed, below, does not drop these two by itself, because QtGui refers to GL
# symbols.
if(UNIX AND NOT APPLE AND TARGET WrapOpenGL::WrapOpenGL)
  set_property(TARGET WrapOpenGL::WrapOpenGL PROPERTY INTERFACE_LINK_LIBRARIES "")
endif()

# One agent plugin: the target, the key only it advertises, whether it has Qt Quick, and any
# further keys.
function(liberaqt_add_agent target key quick)
  add_library(${target} MODULE ${LIBERAQT_SOURCES})
  # The C++ library first, on Linux. A function belongs to a library's version there, and the
  # linker takes the first library that has it. The QtCore of Qt's 5.15 installer exports a few of
  # C++'s own, operator delete among them, so the agent asked for QtCore's; no distribution's
  # QtCore has one, and an application using it ended with "undefined symbol: _ZdlPvm".
  if(UNIX AND NOT APPLE)
    target_link_libraries(${target} PRIVATE stdc++)
  endif()
  target_link_libraries(${target} PRIVATE
    Qt${QT_VERSION_MAJOR}::Core
    Qt${QT_VERSION_MAJOR}::Gui
    Qt${QT_VERSION_MAJOR}::Widgets
    # Private headers give access to QWindowSystemInterface, which is how we deliver input events
    # that behave like real ones. It is a private API: guarded, version-checked, and isolated in
    # compat.h.
    Qt${QT_VERSION_MAJOR}::GuiPrivate
  )
  target_compile_definitions(${target} PRIVATE
    LIBERAQT_VERSION="${PROJECT_VERSION}"
    LIBERAQT_PROTOCOL=1
    QT_NO_CAST_FROM_ASCII
    # The same key, compiled in, so the hello banner reports the key Qt actually loaded this
    # plugin under. The banner used to rebuild it from pointer size alone -- "liberaqt_64" --
    # which is the scheme per-ABI keys replaced, so every agent described itself wrongly. One
    # variable feeds both the plugin metadata and the banner, so they cannot drift apart again.
    LIBERAQT_PLUGIN_KEY="${key}"
  )
  if(WIN32)
    target_link_libraries(${target} PRIVATE ws2_32)     # src/loopback.cpp
  endif()
  if(quick)
    target_sources(${target} PRIVATE src/quick_backend.cpp)
    target_link_libraries(${target} PRIVATE Qt${QT_VERSION_MAJOR}::Quick Qt${QT_VERSION_MAJOR}::Qml)
    target_compile_definitions(${target} PRIVATE LIBERAQT_HAVE_QUICK=1)
  endif()

  # moc resolves Q_PLUGIN_METADATA's FILE against the target's include directories, so each
  # target finds the metadata generated for it, and only that, in a directory of its own.
  set(LIBERAQT_PLUGIN_KEYS "\"${key}\"")
  foreach(_more IN LISTS ARGN)
    string(APPEND LIBERAQT_PLUGIN_KEYS ", \"${_more}\"")
  endforeach()
  set(_metadata "${CMAKE_CURRENT_BINARY_DIR}/metadata/${target}")
  configure_file(src/liberaqt_plugin.json.in "${_metadata}/liberaqt_plugin.json" @ONLY)
  target_include_directories(${target} PRIVATE src "${_metadata}")

  if(UNIX AND NOT APPLE)
    target_link_options(${target} PRIVATE "LINKER:--as-needed")
    # Look every symbol up when the plugin loads, as Windows does, and not at the first call. Qt
    # lets a plugin built against an older minor version in, and its private API moves within a
    # major release: a 6.5 agent loaded into a 6.7 application, answered, and then ended the
    # process at the first click, on a function 6.7 had renamed. Refused at once, it does no harm.
    target_link_options(${target} PRIVATE "LINKER:-z,now")
  endif()

  if(MSVC)
    target_compile_options(${target} PRIVATE /W4 /permissive-)
  else()
    target_compile_options(${target} PRIVATE -Wall -Wextra -Wpedantic -fvisibility=hidden)
  endif()

  # Qt looks for generic plugins in <QT_PLUGIN_PATH>/generic/
  set_target_properties(${target} PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/plugins/generic"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/plugins/generic"
  )
  if(WIN32)
    # No "lib" prefix on Windows; Qt looks for generic/liberaqt.dll.
    set_target_properties(${target} PROPERTIES PREFIX "")
  endif()

  install(TARGETS ${target}
    LIBRARY DESTINATION plugins/generic
    RUNTIME DESTINATION plugins/generic
  )
endfunction()

# Two plugins where the kit has Qt Quick. The one that can drive QML links it, so it cannot load
# into an application that ships without it -- and a widgets application normally does: Qt's own
# windeployqt leaves Qt6Quick out. The system then refuses the plugin, Qt says nothing, and no
# agent ever appears. So the same sources are built once more without Qt Quick, under a key of
# their own, which the launcher asks for after the first. AgentPlugin lets only one of them work.
#
# The bare key "liberaqt" is for clients older than the per-ABI keys, and stays with the first.
liberaqt_add_agent(liberaqt "${LIBERAQT_PLUGIN_KEY}" "${LIBERAQT_HAVE_QUICK}" liberaqt)
if(LIBERAQT_HAVE_QUICK)
  liberaqt_add_agent(liberaqt_widgets "${LIBERAQT_PLUGIN_KEY}_widgets" OFF)
endif()

# A manifest describing what this build *is*, installed beside the plugin.
#
# Without it an installed agent is an anonymous .dll: nothing on disk says which source it came
# from, so "is my agent older than the fix I just pushed?" was unanswerable and `doctor` could
# only detect the one historical case of a missing plugin key. `liberaqt agents update` compares
# against this.
#
# The revision is resolved at *configure* time, so a bare `cmake --build` after new commits
# keeps the old value. `liberaqt agents build` reconfigures every time, which is the path that
# matters; re-run cmake if you are driving the build by hand.
find_package(Git QUIET)
if(GIT_FOUND)
  execute_process(
    COMMAND "${GIT_EXECUTABLE}" describe --always --dirty --tags
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
    OUTPUT_VARIABLE LIBERAQT_REVISION
    OUTPUT_STRIP_TRAILING_WHITESPACE
    ERROR_QUIET)
endif()
if(NOT LIBERAQT_REVISION)
  set(LIBERAQT_REVISION "unknown")
endif()

# What the binary was built from, independent of git: see cmake/source_hash.cmake. Every hashed
# file is a configure dependency, so `cmake --build` after an edit re-runs this and the hash (and
# the `-dirty` revision) follow the sources rather than the last configure.
include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/source_hash.cmake")
liberaqt_source_hash("${CMAKE_CURRENT_SOURCE_DIR}" LIBERAQT_SOURCE_HASH)
liberaqt_source_files("${CMAKE_CURRENT_SOURCE_DIR}" _liberaqt_hashed)
list(TRANSFORM _liberaqt_hashed PREPEND "${CMAKE_CURRENT_SOURCE_DIR}/")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${_liberaqt_hashed})

set(LIBERAQT_PROTOCOL_VERSION 1)
set(LIBERAQT_QT_VERSION "${QT_VERSION}")
if(LIBERAQT_HAVE_QUICK)
  set(LIBERAQT_QUICK_JSON "true")
else()
  set(LIBERAQT_QUICK_JSON "false")
endif()

configure_file(src/liberaqt_agent.json.in
               "${CMAKE_CURRENT_BINARY_DIR}/liberaqt-agent.json" @ONLY)
message(STATUS "liberaqt agent: revision ${LIBERAQT_REVISION}, sources ${LIBERAQT_SOURCE_HASH}")

# What an agent has to bring along, for whoever passes it on: the licence it is under, the notice,
# which says that it uses Qt and how, and the licence of that Qt.
install(FILES ../LICENSE ../NOTICE licenses/LGPL-3.0.txt licenses/GPL-3.0.txt DESTINATION licenses)

# The manifest goes at the prefix root, where agent_registry.py looks for it.
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/liberaqt-agent.json" DESTINATION .)
