---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

Our project has no GUI tests yet. It is a Python repository with a `pyproject.toml` at the root
that configures pytest (`[tool.pytest.ini_options]`), and the unit tests live in `tests/unit/`.
We want to start testing our Qt 6 desktop application, `C:/Program Files/Notes/notes.exe`, with
the `liberaqt` package. When it starts, it sometimes shows a "What's new" dialog first.

You cannot run anything from here. Tell me, step by step, what to install and check, and give me
the full content of every file to create, with where each one goes.
