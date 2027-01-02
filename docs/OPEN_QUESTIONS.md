# Decisions and open questions

## Decided

**Who is it for?** Everybody who tests a Qt application, also one they did not build and have no
sources of. So nothing has to change in the application: Qt's own plugin mechanism loads the agent.

**Which Windows compilers?** MSVC 2015 to 2022, which are compatible with each other, and MinGW,
which is not compatible with them. There are agents for both.

**A static Qt?** Not supported. Such an application loads no plugins, and a second Qt in one process
does not work. It would have to contain the agent itself: see below.

**Tests without a screen?** On Linux with Xvfb or Qt's offscreen platform. On Windows a desktop
session is needed: [Running in CI](guide/ci.md#3-give-the-windows-somewhere-to-exist).

**Applications with models and views of their own?** A test reads the data as the view shows it, with
`to_records()`, `row()` and `cell()`, rather than comparing pictures.

**A recorder in the first version?** No. [The roadmap](ROADMAP.md#recording-a-test) says what it
still needs.

**The licence.** Apache-2.0. The agent is loaded into applications that are not open source, and
this licence allows that without a question.

**The name.** `liberaqt`, on PyPI as well. "Qt" is a trademark of The Qt Company: the name says what
the tool is for, and nothing may suggest that it comes from them.

**One repository or two?** One. The client, the agent and the protocol between them change together.

**One branch or two?** Two, from 0.1.0 on: `main` is the last final version, and `dev` the work on the
next one. So whoever opens the repository reads about what `pip install` gives them, and the Claude
Code plugin, which is fetched from `main`, describes that as well.
[Contributing](CONTRIBUTING.md#branches) has the rules.

## Open

**Should the agent be something an application can contain?** That is the only way to test one with
a static Qt. [Injection](INJECTION.md#4-an-agent-linked-into-the-application-not-implemented)
sketches it, and nothing implements it.

**What about pages inside a `QtWebEngine` view?** They are no Qt objects, so no selector reaches
them. The way in would be the browser's own debugging port, beside the agent.

**Should there be a converter for the scripts of other tools?** For Squish, pytest-qt and pywinauto
the [Claude Code plugin](https://github.com/sargis2000/LiberaQt#using-it-with-claude-code) has a skill that
translates a suite with you. A program that does it alone would be a project of its own.
