# Changelog

What changed for people who use LiberaQT, the newest version first.

**What a version number promises.** While the first number is 0, a new second number (0.1 to 0.2)
may change or remove something that your tests use. Its section here says what, and what to write
instead. A new third number (0.1.0 to 0.1.1) only fixes things.

**The client and the agents belong together.** `agents install` fetches the agent that was
released with the client you have. So after `pip install -U liberaqt`, run
`liberaqt agents update`. A launch warns you when that is due, and so does `liberaqt doctor`.

**Development versions**, such as 0.2.0.dev1, show what comes next. pip installs one only when it
is asked to, by its number or with `--pre`.

## 0.1.0 (not released yet)

The first release. LiberaQT tests Qt desktop applications from Python: a small agent is loaded into
the application you test, so a test finds real objects instead of pixels, and works them the way a
user does.

### What it does

- **Finds objects** by type, name, text, any property, position or what is around them.
  `liberaqt inspect` prints a checked selector for every object in your application, and an object
  map keeps them in one file.
- **Acts as a user does:** clicks, typing, shortcuts, menus, tabs, combo boxes, tick boxes, rows
  and cells, drag and drop, the wheel. The input takes Qt's own path, so a click on something that
  is covered, disabled or behind a dialog fails, as it would for a user.
- **Waits by itself.** An action waits until its target is ready and until the application has
  settled afterwards, and `expect(...)` retries until it holds. Tests need no `sleep()`.
- **Runs under pytest.** Fixtures start and end the application. A test that fails leaves a
  picture of every window and the last messages in `liberaqt-trace/`.
- **Follows what the application starts:** programs of its own, also of another architecture, and
  the web pages and files it opens.
- **Checks the setup:** `liberaqt doctor your-app` says whether an application can be tested, and
  what is missing if not.
- **Helps Claude Code write your tests**, with a plugin of five skills and four agents.

### What it runs on

- Python 3.11 or newer, on Windows and on Linux: X11, the Wayland desktops, or no screen at all.
- Applications built with Qt 5.15, or with Qt 6.5 and later, tried up to 6.13. Agents are ready to
  download for MSVC and MinGW on Windows, there with Qt 5.15 also for 32-bit applications, and for
  Linux on x86-64. For anything else, `liberaqt agents build` makes one.

### What it does not do yet

- **Click in Qt Quick (QML).** Finding items, reading them, typing and pictures work there. The
  mouse does not.
- **Record a test** while you use the application.
- **Wait for animations** or for the network to finish.
- **macOS, and Linux on ARM or Alpine**, have no agent to download.

The [guide](https://sargis2000.github.io/LiberaQt/#what-is-proven-and-what-is-not) has the details.

### If you used a development version (0.1.0.dev1 to dev10)

Upgrade both parts: `pip install -U liberaqt`, then `liberaqt agents update`. From now on, that and
`agents install` fetch the agent of the client's own version, and no longer the newest one.

**What has to be written differently:**

| It was | It is |
|---|---|
| `table.row(has_text="A", timeout=5)`, and the same with `item()` and `cell()` | `table.row(has_text="A")`. How long to wait is said where the row is used: `row.click(timeout=5)`, `expect(row, timeout=5)` |
| `loc.click("right")`, `expect(loc, 5)` and other options by their position | by their name: `loc.click(button="right")`, `expect(loc, timeout=5)` |
| `app.wait_for_window()` | `app.wait_for_window("Export")`. Without a title it gave a window that was open already |
| `if loc:` | `if loc.exists:`. The first was always true, and raises `TypeError` now |
| `wait_for_idle(animations=..., network=...)` | `wait_for_idle()`. No agent has ever seen either of them |
| `except ProtocolError`, for a wrong argument | `except InvalidArgumentError`, which is a `ValueError` too |
| `liberaqt docs --build` | `liberaqt docs build` |

Gone are `liberaqt record`, `launch(record=...)`, `Locator.evaluate()` and `Application.evaluate()`,
which no agent supported.

**What a test may find now.** Each of these let a test pass that should have failed, or acted on
something else than was asked. So when a test fails after the upgrade, look at the application first.

- **Visible is what shows.** A dock behind another tab, everything in it and a pane that is pushed
  shut passed `to_be_visible()`. They are hidden now, as they are for a user.
- **A text is what it says.** An empty field read as the hint in it, and a field or a row lost its `&`
  and its white space. A caption reads as it does on the screen, so `Terms & Conditions` written with
  one `&` is `Terms Conditions`, which is what the user sees of that mistake.
- **Of several that fit, none is simply taken.** Rows, tabs, options and menu entries raise
  `AmbiguousSelectorError`, as objects always did. `.nth(i)`, `index=` or, in a menu,
  `"notes.txt [2]"` chooses one. `row(has_text="INV-1")` finds `INV-10` as well, since it looks for a
  part of the text: `item("INV-1")` takes the whole.
- **A row is looked up when it is used**, like any other object. So
  `expect(view.item("Milk")).not_.to_exist()` works, and a row that comes later is waited for.
- **A search inside one object stays in it.** From the second step on,
  `win.locator("X").first.locator("Y").locator("Z")` searched the whole window.
- **`type("bob<Tab>secret")`** types the second word into the next field. It all went into the first.
  When a key in the text closes the window, the rest is not typed into the one behind it.
- **What a user could not do is refused:** `fill()` of a button, of a text that is too long or that the
  field's validator rejects; keys and clicks at a window behind a dialog, closing it included; typing
  into a field that is read-only; a point outside the object; `spin()` at the limit, or where there
  are no arrows; keys for a row that is not the current one.
- **What is misspelt is refused:** a mouse button, a modifier, an event, a property. `button="rihgt"`
  clicked with the left one, and `loc["enbled"]` was `None`. `connect()` says that a token is wrong,
  where the first action after it said that the application had crashed.
- **`app.window()` and the `win` fixture** give the window that opened first. Of two that open at the
  start, it was now the one and now the other.

**New:** `type(text, chords=False)` types a `<b>` as it stands. Two locators of one window are equal, so
`dlg in app.windows` works. `LiberaQtTimeoutError` is Python's `TimeoutError` as well. What is typed into
a password field is left out of `liberaqt-trace/`. Under pytest, a key that a failed test left down is
released before the next one. The package carries its type information, for editors and type checkers.
A launch warns of an agent that came with another release than the client.

**Fixed:** a menu inside another one did not open while somebody moved the mouse, always with Qt 5.15
and now and then with Qt 6. With Qt 6.13 on Windows, `spin()` clicked between the two arrows.
Replacing an agent that a running program still had loaded, on Windows, left half of the old one and
nothing of the new.
