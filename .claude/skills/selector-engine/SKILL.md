---
name: selector-engine
description: How LiberaQT selectors are parsed and matched, and the bug behind each rule - the client lexer and parser in selectors.py (namespaced C++ type names, objectNames that are not identifiers, which backslashes are escapes), the agent's SelectorEngine (inheritance-chain type matching, a window excluded from its own subtree, visualChildren for Quick, deterministic ordering, near-miss ranking), pseudo-classes and :focused, :has / :parent / has_not as filters, the selectors capability in the hello banner and _require_features, parent() and ancestor() going upwards, chaining and scoping, and bound locators (.all() elements, rows, cells, windows) answering about themselves. Use before changing selectors.py, locator.py's resolution and chaining, suggest.py, selector_engine.cpp or object.find / object.ancestor, and whenever a selector matches too much, too little, the wrong object, or a different object on the next call.
---

# The selector engine

Grammar in `docs/SELECTORS.md`. The client parses (`selectors.py`) and sends a JSON query; the
agent's `SelectorEngine` walks the tree and matches. Anything the client parses and the agent does
not read is silently dropped, which is how two of the worst bugs here happened, so **every
feature the client emits must be one the agent says it evaluates**.

## Matching

* **Type matching walks the inheritance chain** (`matchesType` follows `superClass()`), so
  `QWidget` matches every widget and `MyButton : QPushButton` is matched by `QPushButton`.
  Uniqueness therefore cannot be computed from an `object.tree` dump -- always ask the engine via
  `object.find`. `suggest.py` is built around this and takes a `resolve` callable for testability.
* **A window is never inside its own subtree**: a search rooted at a window handle excludes the
  window, so the tree root always reports zero matches for it. Reach windows via
  `app.window(title=...)`.
* **Every tree walk goes through `SelectorEngine::visualChildren`**, which is what makes Quick
  items reachable at all (`qml-support`), **and keeps a set of what it has seen.**
  `visualChildren` returns QObject children and visual children, so a Qt Quick Controls item
  whose visual parent is not its QObject parent is reached along each path. And a descendant step
  is searched beneath every scope the step before it matched, so an object inside nested scopes is
  reached from each. `find` collects an object once per step, where the walk first reaches it,
  and `dumpTree` lists it once. Before that, Qt's `quick/layouts` example matched 4 `TextField`s
  16 times and called a selector for one of them ambiguous, `QWidget QLineEdit` found
  Assistant's 5 fields 10 times, and `:nth(1)` named the same object as `:nth(0)`. Pinned by
  `test_qml_controls_live.py` and `test_a_descendant_step_reports_each_object_once`.
* **A dead root must never become `nullptr`**, which means "the whole application": use
  `resolveRoot()`, not `resolveOrNull`, for any optional root. A reused `Window` after its dialog
  closed once searched the main window instead.
* **Near misses are ranked closest first by the agent**, each naming the predicate that failed
  (`:has` and `has_not` separately), and are empty only when nothing comes close. They are for the
  step that failed (`failed_step`): of `QDialog#prefs QPushButton#ok`, with no such dialog open, the
  error lists dialogs. It listed buttons, and sent people looking for the wrong thing.
* **Order is that of opening for windows** (`window.list` and rootless searches), and of the tree
  inside one. Qt's own list of top-level widgets changes from one start to the next, so
  `app.window()` was the main window in one run and a dialog in another.

## Lexing

* **A type name may be namespaced.** `QMetaObject::className()` reports the qualified name, so
  real applications need `ns::Class` to lex. A single `:` still starts a pseudo-class; only `::`
  followed by an identifier continues the type name (`_IDENT`).
* **An objectName is not necessarily an identifier.** Applications ship names with spaces and
  slashes, which cannot follow a `#`. `suggest.py` falls back to `[objectName='...']`, and so must
  anything else that builds a selector from a live object.
* **Inside a quoted value only `\'`, `\"` and `\\` are escapes.** Every other backslash reaches
  `~=` intact. The lexer used to strip them all, so every regex character class (`\d`, `\w`)
  silently broke.

## Pseudo-classes and filters

* **A pseudo-class reads the Qt property of its own name**, with three exceptions. `:focused` reads
  `activeFocus`, then `focus`; no Qt class has a `focused` property, so it used to match nothing.
  `:visible` asks `WidgetBackend::isShown()`, as `is_visible` and `to_be_visible()` do. Qt's property
  is true in a dock behind another one and in a pane that is pushed shut. Whatever is only scrolled
  away in a scroll area shows, and so does what is covered: an action says those by itself.
  `:checked` asks `SelectorEngine::checkState()`, as everything else that reports a tick does: a box
  showing the dash of a third state is not checked, and neither is a group box that has no tick box,
  although its `checked` property is true.
* **`[text=...]` compares what the user reads** (`SelectorEngine::displayText()`), the same that
  `loc.text` returns: the caption without its mnemonic, a rich text without its markup, a field's own
  content. An empty field reads as nothing; it used to read as its placeholder, and `[text='Search']`
  found it. `=` compares with runs of white space as one space, on both sides.
* **`:has(X)` and `:parent(X)` are filters**: both return the object on the *left*.
  `QPushButton:parent(QDockWidget)` is a button, not a dock.
* **`filter(has_not=...)` is a field of the step (`Step.has_not`), mirroring `:has`.** It used to
  travel as a `__has_not` attribute, which the agent skips (it skips every `__` attribute), so it
  matched everything. A step fails when `has` finds nothing or `has_not` finds something.
* **The hello banner's `capabilities["selectors"]` lists what the agent evaluates**
  (`has`, `parent`, `has_not`, `focused`; `session.selector_features`). `Locator` calls
  `_require_features` before `object.find` and `object.ancestor`, and refuses `has_not` with
  `UnsupportedOperationError` to an agent that does not list it, because silence was the bug.
  A new selector feature goes in that list and in `_require_features`.
* **What cannot match is refused before the search**, as `InvalidSelectorError`, and is not retried:
  a `:nth()` that is no number by the client, a broken regular expression after `~=` by the agent
  (`invalid_params` with `data.selector`), which has the engine that would run it. The search used
  to go on until the timeout and then report "not found".
* **`[name!='x']` matches an object without a property `name`**, so a misspelt one matches all.

## Going upwards

Every selector searches downwards; `Locator.parent()` and `Locator.ancestor(selector)` are the only
way up, both backed by `object.ancestor`. `parent()` is one level -- usually a layout or viewport
rather than anything you would point at -- and `ancestor("QDockWidget")` climbs until something
matches. Both resolve immediately rather than lazily, since the answer is one specific object.

**Ancestor matching walks the inheritance chain too**, so the result's `class_name` may be a
subclass: `ancestor("QDockWidget")` returns a plain `QDockWidget` in Assistant and
`Aqwidget::AQDockWidget` in Libero. Compare handles, not class names.

## Chaining and bound locators

* **Chaining off a narrowed locator scopes to it.** `win.locator("X").first.locator("Y")` means
  "Y inside that one X", and `.all()` elements behave the same way. It once widened back out to
  every match. Then it held for one step only: `.first.locator("Y").locator("Z")` searched the whole
  window, because the second step built a locator without the scope of the first. So whatever makes a
  `Locator` out of another passes `parent=self._parent` on; `tests/unit/test_locator_scoping.py` pins
  each way.
* **A locator that is already one object answers about itself** (`_HandleLocator`). An `.all()`
  element, a `parent()`/`ancestor()` result and a `Window` have a `_bound` handle; their `first`,
  `nth`, `all`, `count` and `exists` come from that, never from re-running the selector they came
  from (which once made `buttons[2].first` a different button and `.count` 30). Pinned by
  `test_bound_locators.py`.
* **A row, an item and a cell are lazy and strict** (`_ItemLocator`), like a locator with a selector.
  They keep what was asked for and look for it at each use, so `expect(row).not_.to_exist()` works
  and `row(...)` takes no `timeout=`. The one that `row()` resolved to on the spot made both
  impossible, and of several rows that read the same it took the first. `.nth(i)` chooses, and an
  element of `.all()` is one row by its handle. Chaining an item-view call off a row works beneath
  that row (`test_chaining_off_a_row_reads_its_children`).
* **A selector chained off a row searches the widgets the view shows in it**, or in the rows
  beneath it (`WidgetBackend::itemWidgets`, `SelectorEngine::searchItem`): the view's own children
  used to be searched, so Designer's first category "held" the lists of all eight.
* **Two handles can name one row**, asked for in two ways (`row(index=0)` and `item("Mango")`), and
  part ways once the rows move. "Compare handles" is for objects; compare what rows read.
* **`exists` is `False`, not an error, inside a closed window**: a `StaleObjectError` from the
  root means the object is not there. Of a `Window` itself it says whether the window is open, so it
  is `False` for a dialog that its application keeps and only hides.
* **Strictness**: an action needs exactly one match. `AmbiguousSelectorError` is retryable, so an
  ambiguous locator surfaces as a timeout whose root cause names the candidates.

## What `inspect` suggests (`suggest.py`)

`liberaqt inspect`, `Window.inspect()` and `Locator.inspect()` all end in `inspect_tree`: read
`object.tree`, then for each node try candidate selectors until the agent (`object.find`, never
the tree) says one matches that node alone. Each rule below fixed a suggestion a tester would
have copied into a test and later found broken.

* **The order is what lasts longest.** objectName (`#name`, or `[objectName='...']`), the
  caption, then `placeholderText`, `accessibleName` and `toolTip` (the agent sends each only when
  set), a caption prefix (`[text^='...']`, 12 to 40 characters, cut at a word), then the bare
  type. Next, the same candidates beneath the **anchor**: the nearest ancestor whose own selector
  is unique on its own. Then any caption or description with a digit in it (`0 - 0 of 0 Hits`
  changes with the data), first alone and then beneath the anchor. Last, `:nth()` inside the
  anchor and then `:nth()` everywhere. The Index field went from `QLineEdit:nth(0)` to
  `QDockWidget#IndexWindow QLineEdit` this way.
* **Never a value someone types.** An input's text (the agent's `"input": true`, from
  `inherits()` of the line edit, spin box, text edit and combo box classes, or the class-name
  fallback for an older agent) is never a candidate. Assistant's address bar was once suggested
  by the URL it held. Neither is a multi-line value (a Designer label's tool tip has "Object:"
  and "Class:" on two lines until a form is open, and then says something else) nor rich text (a
  value starting with `<`). Whitespace is collapsed, which is safe because the engine collapses
  both sides of `=` before comparing.
* **Qt's own parts are left out, and counted.** `qt_*` objectNames are hidden but their children
  kept; a scroll area's bar containers and the private classes (`QLineEditIconButton`,
  `QComboBoxPrivateContainer` and the rest of `QT_INTERNAL_CLASSES`) go with their whole subtree.
  They used to be listed, numbered, and offered the advice to set an objectName on them.
  `include_internal=True` and `--all` keep them.
* **Other windows are left out.** A dialog is a QObject child of the window that opened it, so
  the tree reaches it; `inspect_tree` skips every handle in `window.list` except the root, and
  the summary names each one. Designer's New Form was printed twice before.
* **Every answer is cached per selector** across one inspection, so a large window costs one
  `object.find` per distinct candidate, not per node.
* **A hidden object is marked, not dropped**: the agent sends `"visible": false`, the status gets
  `, hidden`. It resolves, but a click waits for it to be shown.

`--map FILE` writes every unique suggestion as an object map, one section per window, keys from
`_entry_key` (objectName, then the description or caption that told it apart, never an input's
text, then the class), a scoped entry's key prefixed with its anchor's. `--validate` calls an
entry good when one window has exactly one match, whatever the others have: taking the largest
count once failed every entry of a fresh Designer map that the main window had more of.

## Where it is pinned

`tests/unit/test_selectors.py`, `test_selector_fixes.py`, `test_locator_scoping.py` and
`test_bound_locators.py` for the client, `test_suggest.py` and `test_cli_inspect.py` for what
`inspect` suggests, with `tests/e2e/qt/test_inspect_live.py` checking each suggestion against
Assistant and Designer; `tests/e2e/qt/test_selectors_live.py` for every rule against Assistant,
`test_qml_controls_live.py` for matching in a Qt Quick Controls scene, and
`tests/e2e/libero/test_libero_selectors.py` for the other ABI, each with a negative control --
counting real matches cannot catch a filter that is not filtering, because "all of them" is a
plausible-looking answer.
