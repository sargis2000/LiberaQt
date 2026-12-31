import pytest

from liberaqt.codegen import render
from liberaqt.errors import LiberaQtError
from liberaqt.session import ObjectMap


def test_object_map_flattens_nested_yaml_structure():
    om = ObjectMap({"login": {"submit": "QPushButton#ok", "nested": {"deep": "QLabel"}}})
    assert om.resolve("login.submit") == "QPushButton#ok"
    assert om.resolve("login.nested.deep") == "QLabel"
    assert len(om) == 2


def test_object_map_unknown_name_suggests_alternatives():
    om = ObjectMap({"login": {"submit": "QPushButton#ok"}})
    with pytest.raises(LiberaQtError) as excinfo:
        om.resolve("login.missing")
    assert "login.submit" in str(excinfo.value)


def _written(tmp_path, text):
    pytest.importorskip("yaml")
    path = tmp_path / "objects.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_names_that_yaml_has_a_meaning_for_are_names(tmp_path):
    """``yes`` was read as true, so the entry of a message box's button could not be found."""
    om = ObjectMap.load(_written(tmp_path, """
confirm:
  yes: QPushButton[text='Yes']
  no: "QPushButton[text='No']"
  on: "#on"
  null: "#null"
  2026: "#year"
"""))
    assert om.resolve("confirm.yes") == "QPushButton[text='Yes']"
    assert om.resolve("confirm.no") == "QPushButton[text='No']"
    assert [om.resolve(f"confirm.{name}") for name in ("on", "null", "2026")] == [
        "#on", "#null", "#year"]


def test_a_map_may_merge_one_section_into_another(tmp_path):
    om = ObjectMap.load(_written(tmp_path, """
buttons: &buttons
  ok: "QPushButton[text='OK']"
save:
  <<: *buttons
  name: "QLineEdit#name"
"""))
    assert om.resolve("save.ok") == "QPushButton[text='OK']"
    assert om.resolve("save.name") == "QLineEdit#name"


@pytest.mark.parametrize(("text", "said"), [
    ("just a string\n", "does not map names to selectors"),
    ("- QPushButton\n- QLabel\n", "does not map names to selectors"),
    ('main: "QLabel\n', "cannot be read"),
    ("main:\n\tsave: QLabel\n", "cannot be read"),
])
def test_a_file_that_is_no_map_says_so(tmp_path, text, said):
    """Each was a traceback out of PyYAML, or an AttributeError from a string's ``items``."""
    path = _written(tmp_path, text)
    with pytest.raises(LiberaQtError, match=said) as excinfo:
        ObjectMap.load(path)
    assert path in str(excinfo.value)


def test_an_empty_map_is_no_error(tmp_path):
    assert len(ObjectMap.load(_written(tmp_path, "# nothing yet\n"))) == 0


@pytest.mark.parametrize(("entry", "said"), [
    ("ok: #okButton", "is empty, not a selector"),          # to YAML, a comment
    ("ok: [text='OK']", "not a selector"),                  # and a list
])
def test_an_entry_yaml_took_apart_is_reported_where_it_is_used(tmp_path, entry, said):
    om = ObjectMap.load(_written(tmp_path, f"main:\n  {entry}\n"))
    with pytest.raises(LiberaQtError, match=said) as excinfo:
        om.resolve("main.ok")
    assert "'main.ok'" in str(excinfo.value) and "in quotes" in str(excinfo.value)


def test_codegen_renders_a_runnable_module():
    source = render([
        {"action": "window_opened", "title": "Login"},
        {"action": "fill", "selector": "QLineEdit#usernameField", "text": "sargis"},
        {"action": "click", "selector": "QPushButton#submitButton"},
        {"action": "assert_text", "selector": "QLabel#statusLabel", "text": "Welcome"},
    ], test_name="test_login")

    compile(source, "<recorded>", "exec")      # must be syntactically valid Python
    assert "def test_login(app):" in source
    assert '.fill(\'sargis\')' in source
    assert "expect(" in source


def test_codegen_flags_brittle_selectors():
    source = render([{"action": "click", "selector": "QPushButton", "brittle": True}])
    assert "TODO: brittle selector" in source
    compile(source, "<recorded>", "exec")
