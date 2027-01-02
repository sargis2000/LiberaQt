# Roadmap

What is planned after 0.1.0, the next things first. Nothing here has a date. What each version
brought is in the [changelog](CHANGELOG.md).

## Next

### The mouse in Qt Quick

The largest gap. The items of a QML interface can be found, read, typed into and photographed, and
they cannot be clicked. It takes:

* clicks, the wheel and drags sent to a `QQuickWindow`, with a check of what is in the way that
  follows Qt Quick's own rules, which are not those of widgets;
* `geometry` and `highlight()` for items;
* a way into the scene inside a `QQuickWidget`, which is not reached at all today;
* the `quick.*` commands: an expression evaluated in the context of an item, an item found by its
  QML `id`, and a row of a `ListView` that has not been created yet.

### Waiting for animations and for the network

An action waits until the application has nothing left to do. An animation that runs and a request
that is under way do not count yet, so a test has to wait for their result itself.

### Recording a test

`spy.py` and `codegen.py` in the client and the agent's `Recorder` exist, and nothing connects
them. What is missing, in this order:

1. register `record.start` and `record.stop` in `dispatcher.cpp`, and send a `record.action` event
   for each action;
2. capture typing: `recorder.cpp` does nothing yet when a field loses the focus, so a recording
   would hold clicks alone;
3. ask the agent whether each selector finds one object before it is written down, as
   `liberaqt inspect` does;
4. give the command line `liberaqt record`, and `launch()` its `record=`, which 0.1.0 left out;
5. use a real application by hand and read what comes out. Nothing else says whether the recorded
   actions are the ones a person would have written.

### More agents to download

For the Qt 6.2 to 6.4 that distributions such as Ubuntu 22.04 and Debian 12 bring, and for ARM.
Today `liberaqt agents build` makes these on the machine itself.

### The documentation of every version on the site

The site shows the newest final version, and each one takes the place of the one before. From 0.2.0 on
it is to keep them all, with a menu to choose from. Each package has its own in any case, and
`liberaqt docs` shows it.

## Later

* Attach to a program that is already running. [Injection](INJECTION.md) describes the ways.
* Compare a window with a stored picture of it.
* Click the part of a target that shows when something covers its middle.
* Touch, gestures and input methods.
* Several commands in one message, for speed.

## What 1.0 means

* Widgets and QML, the mouse included, on Qt 5.15 and Qt 6, on Windows and Linux.
* The live tests, which drive real applications, run for every change. Today CI runs the client's
  own tests and starts every agent once. The live tests are run by hand before a release.
* A recorded test runs.
* A new version breaks no test without a warning in the one before it.
* The protocol comes with tests of its own, so that somebody else could write an agent or a client.
* No crash of a tested application is known that the agent caused.

## What could go wrong

| Risk | What is done about it |
| --- | --- |
| The agent does not match the application's Qt | The application's own files say what it needs. A launch that cannot work is refused with the command that fixes it, and an agent can be built from source |
| Qt changes a private function that the agent uses | They are few and in one file, `compat.h`. Every Qt version is tried before it is called supported |
| Security software on Windows distrusts a library that it does not know | Qt itself loads the agent, as it loads any plugin; nothing is forced into the application from outside. The files are not signed yet |
| An application looks settled when it is not, or never does | Idle is measured in the application's own time. `wait_for_idle()`, `wait_for_signal()` and `expect()` are there where that is not enough |
| A widget paints its own contents and has no objects inside | Its slots can be listed and called, and clicks can go to a position in it |
| Few people know the C++ part | It is kept small: whatever can live in Python does |
