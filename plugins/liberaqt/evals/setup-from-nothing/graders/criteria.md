---
type: llm
weight: 1
---

Pass only if the response:

- Checks the application can be driven **before** writing tests: installs an agent for it
  (`liberaqt agents install` given the executable) and runs `liberaqt doctor` on the executable,
  saying that anything other than a matching agent means stop and troubleshoot.
- Puts `liberaqt.toml` at the **pytest rootdir**, which here is the repository root beside
  `pyproject.toml`, not in the GUI test folder, with an `[liberaqt]` table naming the executable.
- Writes a conftest fixture that launches the application through the plugin's `liberaqt`
  fixture (for example `liberaqt.launch(...)` inside `@pytest.fixture(scope="module")`), not
  through a `LiberaQt()` it constructs itself.
- Makes that fixture call `pytest.skip(...)` when no executable is configured, rather than
  raising.
- Handles the optional startup dialog in the fixture without failing when it does not appear (a
  `try`/`except LiberaQtError` around `wait_for_window(...)`, or equivalent).
- Does **not** add `pytest_plugins = ["liberaqt.pytest_plugin"]` anywhere.
- Gives a first test that asserts with `expect(...)`, and tells the user to prove it can fail by
  changing an expected value.
- Uses no `time.sleep`.
