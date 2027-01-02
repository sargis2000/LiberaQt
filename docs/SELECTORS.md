

# LiberaQT — Selectors and the Object Map

## 1. Two equivalent forms

```python
win.locator("QPushButton#okButton")                       # string mini-language
win.locator(type="QPushButton", objectName="okButton")    # keyword form
win.locator({"type": "QPushButton", "objectName": "okButton"})   # the same keywords, as a dict
```

All three compile to the same selector JSON that goes over the wire
(`{"steps": [{"type": "QPushButton", "objectName": "okButton"}], ...}`, see `PROTOCOL.md`). The
string form exists because it is compact and greppable; the keyword form because it needs no
quoting. In the keyword and dict forms, `type` and `objectName` are structural, `index=` means
`:nth()`, `first=True` and `last=True` are `:first` and `:last`, and `visible=True`,
`enabled=True`, `checked=True` and `focused=True` are the pseudo-classes. The first three of those
take `False` as well, for what does not show, is switched off or is not ticked. Every other key is
an exact property match. A single step only: use the string form for `>` and descendant chains.

## 2. Grammar

```
selector    := step ( combinator step )*
combinator  := ">"   (direct child)
             | " "   (any descendant)
step        := [ type ] [ "#" objectName ] { attr } { pseudo }
type        := ClassName | "*"          ; QMetaObject class name, e.g. QPushButton, MyCustomView
attr        := "[" key op value "]"
op          := "="   exact
             | "*="  contains
             | "^="  starts with
             | "$="  ends with
             | "~="  regex
             | "!="  not equal
pseudo      := ":visible" | ":enabled" | ":checked" | ":focused"
             | ":nth(N)" | ":first" | ":last"
             | ":has(SELECTOR)" | ":parent(SELECTOR)"
```

Examples:

```
QDialog#settings > QPushButton[text='Apply']
QTableView QLineEdit:visible
*[accessibleName^='Volume']:enabled
QLabel[text~='^Total: \d+']
QListView:has(QLabel[text='Inbox'])
```

Type matching walks `QMetaObject::superClass()`, so `QAbstractButton` matches `QPushButton`,
`QCheckBox`, and your `MyFancyButton`. Exact-class matching is `QPushButton!` (trailing bang).

`#` takes a name of letters, digits and `_`. Any other one is written as an attribute,
`[objectName='error-message']`, and the error for `#error-message` says so.

`:visible` is what shows, wherever on the screen: not what is hidden, nor what is cut away entirely
by what it lies in, as in a dock behind another one. What is scrolled away or covered counts as
showing: [the whole list](guide/actions.md#what-shows-and-what-does-not).

`:checked` is what a user sees ticked: not a box that shows the dash of a third state, nor a group
box without a tick box, although Qt's `checked` is true for both. `:nth(N)` counts from 0.

**Quoted values and backslashes.** A value may be quoted with `'` or `"`; inside the quotes
`\'`, `\"` and `\\` are escapes and every other backslash is kept, so
`r"QLabel[text~='^Total: \d+']"` reaches the agent as `^Total: \d+`. Write it as a raw string, or
Python takes the backslashes first.

## 3. Attribute keys

Four keys are special, and every other key is read as a Qt property with `QObject::property()`:

| Key | Meaning |
| --- | --- |
| `text` | What the object says, as `loc.text` reads it. Of a field that is what it holds, and nothing when it is empty; its hint is `placeholderText`. Of anything else it is the first non-empty of `text`, `title`, `windowTitle`, `plainText`, `currentText` and `displayText`, as it reads on the screen: without the `&` that marks a shortcut, and with white space collapsed. |
| `objectName` | `QObject::objectName()`. Same as `#name`, for names that are not identifiers. |
| `visible`, `checked` | The same as `:visible` and `:checked`. `[checked='false']` is what can be ticked and is not, so neither a box that shows the dash nor an ordinary button. |
| anything else | `QObject::property(key)`, converted to a string. Any `Q_PROPERTY` works (`toolTip`, `accessibleName`, `checkable`, `placeholderText`, `windowTitle`), and so does a dynamic property. A key that is not a property reads as empty -- no error -- so it matches nothing, and with `!=` everything. |

`=` and `!=` compare with whitespace collapsed on both sides; `*=`, `^=` and `$=` are exact
substring tests; `~=` is a `QRegularExpression` search (anchor it with `^` and `$` yourself). One
that does not compile raises `InvalidSelectorError`, as a selector that does not parse does.

!!! note "There is no key for a QML `id`, a role or a position"
    `[id=...]`, `[role=...]` and `[index=...]` are looked up as Qt properties like any other key, and
    match nothing. Give a QML item an `objectName`. For a position, use `:nth(N)`, or `index=` in the
    keyword form.

## 4. QWidget vs QML — one API

The same selector language covers both trees. A search in a Qt Quick window steps from the
window into its scene and on through every item in it, so a Quick window is searched as a widget
window is. Against Qt's own `quick/layouts` example:

```python
quick = app.window(title="Basic layouts")             # an ApplicationWindow: quick.kind == "quick"
quick.locator("GroupBox[title='Row layout'] Button")  # the one Button in that group box
```

A QML-defined type's C++ class name is mangled (`Button_QMLTYPE_0`), so the engine also matches
the declared QML type name (`Button`, `TextField`, `MyDelegate`) -- what the test author sees in
the .qml file. The C++ class, and every class it inherits (`QQuickButton`, `QQuickItem`), still
matches too. This needs an agent built with Qt Quick: check `app.capabilities["quick"]`.

!!! warning "A scene inside a `QQuickWidget` is not reached yet"
    A `QQuickWidget` draws its Qt Quick scene from a window that is never shown, so that window is
    not in `app.windows`, and the scene is not under the widget: `QQuickWidget QQuickItem` matches
    nothing, and the widget's only children are its `QQmlEngine` and `QQmlComponent`. The widget
    itself is an ordinary widget, so it can be found and read, and its screenshot shows the scene.
    Measured on Qt's own `quickwidget` example, Qt 6.7.3.

!!! warning "Finding a Quick item is not the same as clicking it"
    Discovery, property reads, keys and screenshots work. Mouse input and `highlight()` at Qt
    Quick raise `UnsupportedOperationError` in 0.1.x, and `geometry` is `()`. See
    [Troubleshooting](troubleshooting.md#qml-discovery-keys-and-screenshots-work-the-mouse-does-not).

## 5. Deterministic ordering and strictness

* Candidates are collected depth-first, in child-insertion order — stable across runs.
* Each object is a candidate once, however many paths lead to it, and comes where the walk first
  reaches it. Two things make several: a Qt Quick item drawn somewhere other than under its
  QObject parent is a child of both (every child declared on a Qt Quick Controls control is), and
  a descendant step is searched beneath every match of the step before it, so in `QWidget
  QLineEdit` a field sits inside several QWidgets. So `.count` counts objects and `:nth(i)` the
  i-th object.
* A locator resolving to >1 object raises `AmbiguousSelectorError`, and so does a row, an item or a
  cell of which there are several. Opt out with `.first`, `.last` or `.nth(i)`. There is no
  `strict=False`: keyword arguments to `locator()` are an alternative *to* a selector string, so
  passing both raises `InvalidSelectorError`.
* `.filter(has=..., has_text=...)` narrows without a second round trip: the filter is compiled
  into the same selector and evaluated by the agent. `has_text` means *contains*.
  `.filter(has_not=...)` keeps what contains no match. It travels as the step's own `has_not`
  field. The agent says which selector features it evaluates, and to one that does not list a
  feature the client raises `UnsupportedOperationError` instead of sending a condition that would
  be ignored.

## 6. Chaining

```python
row = win.locator("QTableView#orders").row(has_text="INV-1042")
row.locator("QPushButton[text='Void']").click()
```

A window, a row, a cell and what `.first`, `.last`, `.nth(i)` or `.all()` gives is one object, and
what is looked for below it is looked for inside that object, however many steps follow. It is found
anew for each action, so a row that is not there yet is waited for too. Below any other locator, the
next step simply becomes a part of the selector.

Rows and cells are not objects, so what a selector finds in a row is the widgets the view shows
there: one that the application put in a cell (`setCellWidget()`, `setItemWidget()`,
`setIndexWidget()`) or an open editor, in that row or in the rows beneath it.

## 7. Object map

Large suites should not embed selectors inline. `objects.yaml`:

```yaml
# objects.yaml
login:
  username: "QLineEdit#usernameField"
  password: "QLineEdit#passwordField"
  submit:   "QPushButton[text='Log in']"
  error:    "QLabel#loginError"

orders:
  table:  "QTableView#ordersTable"
  new:    "QToolButton[toolTip*='New order']"
```

```python
app = lq.launch("./app", object_map="objects.yaml")
win.obj("login.submit").click()
```

Object maps need PyYAML: `pip install "liberaqt[yaml]"`. `liberaqt inspect --map
objects.yaml` writes a first draft from a running app, one entry per uniquely addressable object,
and `liberaqt inspect --validate objects.yaml` checks that every entry still resolves uniquely, and
exits non-zero when one does not -- a cheap way to find selectors broken by a refactor before the
whole suite goes red.

## 8. Anti-patterns

* Coordinate-only clicks -- supported (`win.mouse.click(x, y)`) for widgets that paint their own
  contents, and nothing else.
* Index-only selectors (`QPushButton:nth(3)`) -- `liberaqt inspect` marks them
  `positional (N of this type)`, because the order of siblings is a layout detail.

The single highest-leverage thing a team can do is set `objectName` on interactive widgets.
`liberaqt inspect` ends with a summary that counts the objects addressable by `objectName`, by
text, by a placeholder, accessible name or tool tip, and by type, and says how many have nothing
but their position.
