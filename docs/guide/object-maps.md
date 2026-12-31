# Object maps

An object map gives selectors symbolic names in a YAML file, so a UI change is a one-line fix
instead of a hunt through the suite.

## The file

```yaml title="objects.yaml"
# The update prompt shown before the main window exists.
startup:
  dismiss: "QPushButton[text='No']"

wizard:
  project_name: "QLineEdit#projectName"
  project_location: "QLineEdit#projectLocation"
  next: "QPushButton[text='Next']"
  finish: "QPushButton[text='Finish']"

main:
  hierarchy: "QTreeView#hierarchyView"
  flow: "Flowview::View"
```

Nested keys are flattened with dots, so `wizard.next` addresses the entry above.

Quote every selector. In YAML an unquoted `#name` is a comment, and `[text='OK']` a list. The names
need no quotes, also one that is `yes` or `on`, which YAML would otherwise take for a truth value.

## Using it

```python
app = lq.launch(EXE, object_map="objects.yaml")
win = app.window(title="My Application")

win.obj("wizard.project_name").fill("demo")
win.obj("wizard.next").click()
```

The map is read before the application starts, so a file that is no map is reported at once.

`obj()` returns an ordinary `Locator`, so everything else works on it unchanged:

```python
win.obj("main.hierarchy").first.row(has_text="counter.v").context_menu("Set As Root")
```

Selectors are resolved **against the window you ask**, so the same short name works for whichever
dialog is in front — a dialog's objects are not in the main window, and that is not an error.

## Why bother

- **One place to fix.** When a vendor renames a button, you edit one line.
- **Tests read like intent.** `win.obj("wizard.finish").click()` says what it is doing;
  `win.locator("QPushButton[text='Finish']").click()` says how.
- **The map can be checked.** See below.

## Validating a map

Selectors rot when the application changes. Check them against a live application rather than
finding out mid-suite:

```bash
liberaqt inspect "C:\Path\To\app.exe" --validate objects.yaml
```

```title="Output"
  ok         startup.dismiss              QPushButton[text='No']
  ok         wizard.project_name          QLineEdit#projectName
  AMBIGUOUS  wizard.next                  QPushButton[text='Next']  (2 matches)
  MISSING    main.flow                    Flowview::View

10/12 entries resolve uniquely
```

An entry counts as valid if it resolves uniquely in **some** window: a dialog's objects are not
in the main window, and a dialog's one header view is not made ambiguous by the three in the main
window, which the line notes as `(also matches 3 in 'Qt Designer')`. An empty entry, a selector
that does not parse and a broken regular expression are reported as `INVALID`, and the rest are
still checked. The command exits
non-zero when anything is missing, ambiguous or invalid, so it works in CI as a canary against a
vendor upgrade.

It checks the windows that are open once the application has started, so an entry for a dialog
you have to open first is reported as `MISSING`. Keep such entries in a section of their own and
let the tests that open the dialog check them: every action needs exactly one match, and a test
that uses a missing or ambiguous entry fails with the reason.

## Writing a good map

!!! tip "Prefer stable attributes"
    `objectName` is the most stable thing an application gives you. Visible text changes with
    translations and product decisions; position changes with layout.

!!! warning "An objectName is not necessarily an identifier"
    Applications ship names with spaces and slashes, which cannot follow a `#`. Use the attribute
    form in the map:

    ```yaml
    context_view: "FormWidget[objectName='comment/context view']"
    ```

!!! note "Comment the awkward ones"
    A map is the right place to record *why* a selector is strange — a duplicate button that
    needed disambiguating, a namespaced vendor class. Future-you will not remember.

## Generating a starting point

```bash
liberaqt inspect "C:\Path\To\app.exe" --map objects.yaml
```

`inspect` ranks candidate selectors per object and asks the engine whether each one is actually
unique, and `--map` writes every one that is as an entry, one section per window. Qt Designer, as
it starts:

```yaml title="objects.yaml (abridged)"
new_form:   # New Form
  tree_widget: "QTreeWidget#treeWidget"
  # QFrame:nth(9)    (positional (10 of this type))
  show_this_dialog_on_startup: "QCheckBox[text='Show this Dialog on Startup']"
  create: "QPushButton[text='Create']"

qt_designer:   # Qt Designer
  file_tool_bar: "QToolBar#fileToolBar"
  file_tool_bar_new: "QToolBar#fileToolBar QToolButton[text='New']"
  widget_box_filter: "qdesigner_internal::WidgetBox QLineEdit[placeholderText='Filter']"
```

The keys come from the objectName, the caption, a placeholder or the class, and a selector
unique only beneath an ancestor is named after it (`file_tool_bar_new`). They are a first draft:
rename them to what they mean in your tests, and delete the entries you will never use. Objects
addressable only by position are left as comments, since those are the first to break; give the
widgets an `objectName`, or scope them by hand.

`--map` refuses to overwrite a file, so a map you have edited is safe. For a dialog that only
opens after a click, print `app.wait_for_window(title=...).inspect()` from a script and copy the
lines you need.
