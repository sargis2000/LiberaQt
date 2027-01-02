#!/usr/bin/env python3
"""Find LiberaQT test code that runs without error and tests nothing, or fails slowly.

Usage::

    python lint_liberaqt.py [PATH ...] [--strict] [--github]

Each finding is printed as ``path:line: CODE severity: message``. Severities:

* ``error``: the line certainly does not do what it reads as (an assertion that never runs, a
  locator that is never used) or breaks the run (the plugin registered twice).
* ``warning``: a pattern that makes a suite flaky or slow (``sleep``, an ``assert`` on a single
  read, an expected failure that waits out the whole timeout).
* ``note``: a choice that needs a comment saying why (positional selectors, synthetic input).

Exits 1 when there is an error (with ``--strict``, also a warning), else 0. Only the standard
library is used, so any Python 3.11+ can run it, whatever the project's environment holds.
"""

from __future__ import annotations

import argparse
import ast
import io
import os
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", ".tox", ".nox", "node_modules",
    "site-packages", "__pycache__", "build", "dist", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "liberaqt-trace",
}
TEXT_NAMES = {"pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "Makefile", "justfile"}
TEXT_SUFFIXES = {".ini", ".cfg", ".toml", ".yml", ".yaml", ".sh", ".bash", ".ps1", ".bat", ".cmd"}

#: Locator calls that act, and so retry until their timeout.
ACTIONS = {
    "click", "double_click", "right_click", "hover", "type", "press", "fill", "clear", "check",
    "uncheck", "set_checked", "select_option", "select_tab", "select_item", "spin", "wheel",
    "drag_to", "context_menu", "context_menu_entries", "resolve", "click_link",
}
#: Calls that build a locator and do nothing else.
LOCATING = {"locator", "obj"}
#: Calls that give another locator when they are made on one.
NARROWING = {"locator", "obj", "nth", "filter", "child", "row", "cell", "item"}
#: Signals that an action sends before it returns.
AT_ONCE = {
    "clicked", "pressed", "released", "toggled", "triggered", "activated", "textEdited",
    "textChanged", "currentChanged", "currentIndexChanged", "valueChanged",
}
#: State reads that an ``assert`` takes once, mapped to the retrying assertion for it.
STATE = {
    "text": "expect(loc).to_have_text(...)",
    "is_visible": "expect(loc).to_be_visible()",
    "is_enabled": "expect(loc).to_be_enabled()",
    "is_checked": "expect(loc).to_be_checked()",
    "value": "expect(loc).to_have_value(...)",
    "count": "expect(loc).to_have_count(...)",
    "title": "expect(win).to_have_title(...)",
    "is_active": "expect(win).to_be_active()",
}
#: Names a test conventionally gives a window.
WINDOW_NAMES = {"win", "dlg", "dialog"}
#: Errors raised at once, so a ``pytest.raises`` for them needs no ``timeout=0``.
NOT_RETRIED = {
    "UnsupportedOperationError", "InvalidSelectorError", "IdleTimeoutError", "LaunchError",
    "AgentMismatchError", "TypeError", "ValueError", "IndexError",
}
DEAD_KEY = re.compile(r"\[\s*(qmlId|role|path)\s*[~^$*]?=\s*['\"]")
EXE_SPLIT = re.compile(r"--liberaqt-exe[ \t]+(?!-)\S")


@dataclass(frozen=True)
class Finding:
    """One problem at one place.

    Args:
        path: File it was found in.
        line: 1-based line number.
        code: Stable rule code, ``LQ`` and three digits.
        severity: ``error``, ``warning`` or ``note``.
        message: What is wrong and what to do instead.
    """

    path: Path
    line: int
    code: str
    severity: str
    message: str

    def render(self, github: bool = False) -> str:
        """Format the finding for a terminal or for GitHub Actions annotations.

        Args:
            github: Emit a ``::error``/``::warning``/``::notice`` workflow command.

        Returns:
            One line of text.
        """
        if github:
            level = {"error": "error", "warning": "warning"}.get(self.severity, "notice")
            return f"::{level} file={self.path},line={self.line}::{self.code} {self.message}"
        return f"{self.path}:{self.line}: {self.code} {self.severity}: {self.message}"


def _chain(node: ast.AST) -> list[ast.AST]:
    """The nodes of an attribute/call chain, outermost first: ``a.b().c`` gives c, b(), b, a."""
    out = []
    while True:
        out.append(node)
        if isinstance(node, ast.Attribute):
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        elif isinstance(node, ast.Subscript):
            node = node.value
        else:
            return out


def _calls(chain: list[ast.AST], names: set[str]) -> bool:
    """Whether the chain calls a method named in ``names``."""
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr in names for n in chain)


def _root_name(chain: list[ast.AST]) -> str | None:
    """The name a chain starts from, if it starts from a plain name."""
    root = chain[-1]
    return root.id if isinstance(root, ast.Name) else None


def _is_expect(node: ast.AST) -> bool:
    """Whether ``node`` is a call to ``expect(...)``."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "expect")


class _Checker(ast.NodeVisitor):
    """Walk one module and collect findings."""

    def __init__(self, path: Path, source: str):
        self.path = path
        self.findings: list[Finding] = []
        self.is_test_module = (path.name == "conftest.py" or path.name.startswith("test_")
                               or path.name.endswith("_test.py"))
        self.commented = _commented_lines(source)
        self.sleep_names: set[str] = set()      # names bound to time.sleep
        self.time_modules: set[str] = set()     # names bound to the time module
        self.driver_names: set[str] = set()     # LiberaQt / liberaqt imported from liberaqt
        self.liberaqt_modules: set[str] = set()  # names bound to the liberaqt package
        self.locator_names: list[set[str]] = [set()]  # per function: locators, and what is read
        self.bound: list[set[str]] = [set()]          # per function: certainly a locator now
        self.timeout_managed: list[bool] = [False]    # per function: set_default_timeout()
        self.raises_depth = 0                         # inside a pytest.raises block
        self.timeout_depth = 0                        # inside a `with ....timeout(...)` block

    # ------------------------------------------------------------------ helpers

    def add(self, node: ast.AST, code: str, severity: str, message: str) -> None:
        self.findings.append(Finding(self.path, getattr(node, "lineno", 1), code, severity,
                                     message))

    def has_comment(self, node: ast.AST) -> bool:
        first = getattr(node, "lineno", 0)
        last = getattr(node, "end_lineno", first) or first
        return any(line in self.commented for line in range(first - 1, last + 1))

    def locatorish(self, node: ast.AST) -> bool:
        """Whether an expression is, or is built from, a LiberaQT locator or window."""
        chain = _chain(node)
        if _calls(chain, LOCATING | {"row", "cell", "item", "child", "nth", "window",
                                    "wait_for_window"}):
            return True
        if any(isinstance(n, ast.Attribute) and n.attr in {"first", "last"} for n in chain[1:]):
            return True
        root = _root_name(chain)
        return root is not None and (root in WINDOW_NAMES or root in self.locator_names[-1])

    # ------------------------------------------------------------------ scopes and imports

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == "time":
                self.time_modules.add(alias.asname or "time")
            if alias.name == "liberaqt":
                self.liberaqt_modules.add(alias.asname or "liberaqt")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if node.module == "time" and alias.name == "sleep":
                self.sleep_names.add(alias.asname or "sleep")
            if node.module == "liberaqt" and alias.name in {"LiberaQt", "liberaqt"}:
                self.driver_names.add(alias.asname or alias.name)
        self.generic_visit(node)

    def _visit_function(self, node: ast.AST) -> None:
        self.locator_names.append(set())
        self.bound.append(set())
        self.timeout_managed.append(any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "set_default_timeout" for n in ast.walk(node)))
        self.generic_visit(node)
        self.timeout_managed.pop()
        self.bound.pop()
        self.locator_names.pop()

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def generic_visit(self, node: ast.AST) -> None:
        """Look at the statements of a block in pairs, then at each by itself."""
        for block in (getattr(node, "body", None), getattr(node, "orelse", None),
                      getattr(node, "finalbody", None)):
            if isinstance(block, list):
                for before, statement in zip(block, block[1:]):
                    self.late_wait(before, statement)
        super().generic_visit(node)

    def late_wait(self, before: ast.stmt, statement: ast.stmt) -> None:
        """Find a wait for a signal that the action before it has sent already."""
        action, wait = (s.value if isinstance(s, ast.Expr) else None for s in (before, statement))
        if not (isinstance(action, ast.Call) and isinstance(action.func, ast.Attribute)
                and action.func.attr in ACTIONS
                and isinstance(wait, ast.Call) and isinstance(wait.func, ast.Attribute)
                and wait.func.attr == "wait_for_signal"):
            return
        same = ast.dump(action.func.value) == ast.dump(wait.func.value)
        if same or any(_is_str(arg, name) for arg in wait.args[:1] for name in AT_ONCE):
            self.add(wait, "LQ015", "warning",
                     f"`wait_for_signal` listens from now on, and what `.{action.func.attr}()` "
                     "does at once is over when it returns, its signals included. Assert on what "
                     "it did with `expect(...)`.")

    def is_locator(self, node: ast.AST) -> bool:
        """Whether an expression certainly is a locator, and not something read from one."""
        if isinstance(node, ast.Name):
            return node.id in self.bound[-1]
        if isinstance(node, ast.Attribute):
            return node.attr in {"first", "last"} and self.locatorish(node.value)
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and (node.func.attr in LOCATING | {"wait_for_window"}
                     or node.func.attr in NARROWING and self.locatorish(node.func.value)))

    def bind(self, target: ast.expr, is_locator: bool) -> None:
        """Remember whether a name stands for a locator from here on."""
        if isinstance(target, ast.Name):
            (self.bound[-1].add if is_locator else self.bound[-1].discard)(target.id)

    def condition(self, test: ast.expr) -> None:
        """Find a locator that is asked for yes or no."""
        parts = test.values if isinstance(test, ast.BoolOp) else [test]
        for part in parts:
            if isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.Not):
                part = part.operand
            if self.is_locator(part):
                self.add(part, "LQ014", "error",
                         "a locator is there whether or not its object is, so asking it for yes "
                         "or no raises TypeError. Use `expect(loc).to_exist()`, or `loc.exists` "
                         "in a condition.")

    def visit_If(self, node: ast.If) -> None:
        self.condition(node.test)
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        self.condition(node.test)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in node.targets):
            if "liberaqt.pytest_plugin" in ast.dump(node.value):
                self.add(node, "LQ001", "error",
                         "`pytest_plugins` names liberaqt.pytest_plugin, which already loads "
                         "itself through its entry point: pytest aborts with the plugin "
                         "registered twice. Delete this line.")
        if self.locatorish(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.locator_names[-1].add(target.id)
        for target in node.targets:
            self.bind(target, self.is_locator(node.value))
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        chain = _chain(node.iter)
        over_windows = isinstance(node.iter, ast.Attribute) and node.iter.attr == "windows"
        if (_calls(chain, {"all"}) or over_windows) and isinstance(node.target, ast.Name):
            self.locator_names[-1].add(node.target.id)
        self.bind(node.target, over_windows or (
            isinstance(node.iter, ast.Call) and isinstance(node.iter.func, ast.Attribute)
            and node.iter.func.attr == "all" and self.locatorish(node.iter.func.value)))
        self.generic_visit(node)

    # ------------------------------------------------------------------ statements

    def visit_Expr(self, node: ast.Expr) -> None:
        value = node.value
        chain = _chain(value)
        if isinstance(value, ast.Attribute) and value.attr == "not_" and \
                any(_is_expect(n) for n in chain):
            self.add(node, "LQ002", "error",
                     "`.not_` on its own asserts nothing. Follow it with an assertion, such as "
                     "`.not_.to_be_visible()`.")
        elif isinstance(value, ast.Attribute) and any(_is_expect(n) for n in chain):
            self.add(node, "LQ002", "error",
                     f"`.{value.attr}` is never called, so this assertion never runs. "
                     "Add the parentheses.")
        elif _is_expect(value):
            self.add(node, "LQ002", "error",
                     "`expect(...)` on its own asserts nothing. Call an assertion on it, such "
                     "as `.to_be_visible()`.")
        elif (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
              and value.func.attr == "menu"):
            self.add(node, "LQ003", "error",
                     "`menu(...)` only names a path; nothing is clicked. Call `.trigger()` "
                     "on it, or `.entries()` to list it.")
        elif (_calls(chain, LOCATING) and not _calls(chain, ACTIONS | {"all", "trigger"})
              and not self.raises_depth):
            # Inside pytest.raises a bare locator is how a test provokes InvalidSelectorError.
            last = chain[0]
            if isinstance(last, ast.Call) and isinstance(last.func, ast.Attribute):
                last_name = last.func.attr
            elif isinstance(last, ast.Attribute):
                last_name = last.attr
            else:
                last_name = ""
            if last_name in LOCATING | {"first", "last", "nth", "filter", "child"}:
                self.add(node, "LQ004", "error",
                         "a locator does nothing until you act on it or read from it; this "
                         "statement finds nothing and checks nothing. Use `expect(...)` to "
                         "check it exists, or call an action.")
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        self.condition(node.test)
        for sub in ast.walk(node.test):
            if (isinstance(sub, ast.Compare) and isinstance(sub.ops[0], (ast.In, ast.NotIn))
                    and isinstance(sub.comparators[0], ast.Attribute)
                    and sub.comparators[0].attr == "windows"):
                self.add(node, "LQ007", "warning",
                         "`assert` reads `app.windows` once and races the application. Use "
                         "`expect(dlg).to_be_hidden()` or `.to_be_visible()`, which retries until "
                         "it holds or times out.")
                break
            if isinstance(sub, ast.Attribute) and sub.attr in STATE and \
                    self.locatorish(sub.value):
                self.add(node, "LQ007", "warning",
                         f"`assert` reads `.{sub.attr}` once and races the application. Use "
                         f"{STATE[sub.attr]}, which retries until it holds or times out.")
                break
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        raises = [item.context_expr for item in node.items
                  if isinstance(item.context_expr, ast.Call) and _is_raises(item.context_expr.func)]
        scoped = any(isinstance(item.context_expr, ast.Call)
                     and isinstance(item.context_expr.func, ast.Attribute)
                     and item.context_expr.func.attr == "timeout" for item in node.items)
        bounded = scoped or self.timeout_depth or self.timeout_managed[-1]
        for call in raises:
            expected = {n.id if isinstance(n, ast.Name) else getattr(n, "attr", "")
                        for arg in call.args[:1] for n in ast.walk(arg)
                        if isinstance(n, (ast.Name, ast.Attribute))}
            if bounded or expected & NOT_RETRIED:
                continue
            for stmt in node.body:
                for sub in ast.walk(stmt):
                    if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
                            and sub.func.attr in ACTIONS
                            and not any(k.arg == "timeout" for k in sub.keywords)
                            and self.locatorish(sub.func.value)
                            and not _through_raw_input(sub.func.value)):
                        self.add(sub, "LQ011", "warning",
                                 f"`.{sub.func.attr}()` is expected to fail but has no "
                                 "`timeout=0`, so the test waits out the whole timeout "
                                 "before raising what it predicted.")
        self.raises_depth += bool(raises)
        self.timeout_depth += scoped
        self.generic_visit(node)
        self.raises_depth -= bool(raises)
        self.timeout_depth -= scoped

    # ------------------------------------------------------------------ expressions

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "windows" and not node.args:
            self.add(node, "LQ005", "error",
                     "`windows` is a property, so `windows()` raises TypeError. Drop the "
                     "parentheses.")
        if (isinstance(func, ast.Name) and func.id in self.sleep_names) or (
                isinstance(func, ast.Attribute) and func.attr == "sleep"
                and isinstance(func.value, ast.Name) and func.value.id in self.time_modules):
            self.add(node, "LQ006", "warning",
                     "`sleep` makes a test slow when the application is fast and flaky when "
                     "it is slow. Wait for the specific thing: `expect(...)`, "
                     "`app.wait_for_window(...)` or `liberaqt.waits.wait_until(...)`.")
        if self.is_test_module and (
                (isinstance(func, ast.Name) and func.id in self.driver_names) or (
                isinstance(func, ast.Attribute) and func.attr in {"LiberaQt", "liberaqt"}
                and isinstance(func.value, ast.Name) and func.value.id in self.liberaqt_modules)):
            self.add(node, "LQ008", "warning",
                     "a driver built here is not the pytest plugin's: its applications get no "
                     "screenshot or protocol log on failure and ignore --liberaqt-timeout and "
                     "--liberaqt-slowmo. Build fixtures on the `liberaqt` fixture instead.")
        synthetic = any(k.arg in {"mode", "input_mode"} and _is_str(k.value, "synthetic")
                        for k in node.keywords) or (
            isinstance(func, ast.Attribute) and func.attr == "set_input_mode"
            and any(_is_str(a, "synthetic") for a in node.args))
        if synthetic and not self.has_comment(node):
            self.add(node, "LQ009", "note",
                     "synthetic input reaches what a user could not, so the test no longer "
                     "proves a user can do this. Add a comment saying why that is acceptable.")
        if (isinstance(func, ast.Attribute) and func.attr == "nth" and self.locatorish(func.value)
                and not self.has_comment(node)):
            self.add(node, "LQ010", "note",
                     "a positional selector breaks when the layout changes. Comment why the "
                     "position means something, or ask for an objectName.")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (node.attr in {"first", "last"} and _calls(_chain(node.value), LOCATING)
                and not self.has_comment(node)):
            self.add(node, "LQ010", "note",
                     f"`.{node.attr}` turns strictness off and picks by position. Comment why "
                     "the order means something; otherwise narrow the selector.")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            match = DEAD_KEY.search(node.value)
            if match:
                self.add(node, "LQ012", "warning", _dead_key_message(match.group(1)))
            if EXE_SPLIT.search(node.value):
                self.add(node, "LQ013", "error", EXE_MESSAGE)
            if ":nth(" in node.value and not self.has_comment(node):
                self.add(node, "LQ010", "note",
                         "`:nth(...)` in a selector breaks when the layout changes. Comment "
                         "why the position means something, or ask for an objectName.")
        self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        parts = node.values
        for part, following in zip(parts, parts[1:]):
            if (isinstance(part, ast.Constant) and isinstance(part.value, str)
                    and re.search(r"--liberaqt-exe[ \t]+$", part.value)
                    and isinstance(following, ast.FormattedValue)):
                self.add(node, "LQ013", "error", EXE_MESSAGE)
        self.generic_visit(node)

    def _sequence(self, node: ast.AST) -> None:
        items = getattr(node, "elts", [])
        for first, second in zip(items, items[1:]):
            if _is_str(first, "--liberaqt-exe") and isinstance(second, (ast.Constant, ast.Name,
                                                                         ast.JoinedStr)):
                self.add(first, "LQ013", "error", EXE_MESSAGE)
        self.generic_visit(node)

    visit_List = _sequence
    visit_Tuple = _sequence


EXE_MESSAGE = ("`--liberaqt-exe` followed by a separate value: pytest picks its rootdir before "
               "the plugin loads, takes the path for a test path and roots the run in the "
               "application's folder. Write `--liberaqt-exe=PATH` as one argument.")


def _dead_key_message(key: str) -> str:
    return (f"`[{key}=...]` matches nothing: apart from text and objectName every key is read "
            "as a Qt property, and there is no such property. Use one `loc.properties()` "
            "lists, such as accessibleName, toolTip or placeholderText.")


def _through_raw_input(node: ast.AST) -> bool:
    """Whether a chain goes through ``.keyboard`` or ``.mouse``, whose input never retries."""
    return any(isinstance(n, ast.Attribute) and n.attr in {"keyboard", "mouse"}
               for n in _chain(node))


def _is_str(node: ast.AST, value: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


def _is_raises(func: ast.AST) -> bool:
    return (isinstance(func, ast.Attribute) and func.attr == "raises") or (
        isinstance(func, ast.Name) and func.id == "raises")


def _commented_lines(source: str) -> set[int]:
    lines = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
    except (tokenize.TokenError, SyntaxError):
        pass
    return lines


def _uses_liberaqt(tree: ast.Module, source: str) -> bool:
    """Whether a module is LiberaQT test code: it mentions liberaqt or takes its fixtures."""
    if "liberaqt" in source:
        return True
    fixtures = {"app", "win", "app_session"}
    return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and any(a.arg in fixtures for a in n.args.args) for n in ast.walk(tree))


def check_python(path: Path, source: str) -> list[Finding]:
    """Check one Python file.

    Args:
        path: Where the source came from, for the report.
        source: Its text.

    Returns:
        The findings, in line order. A file that does not parse yields none.
    """
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return []
    if not _uses_liberaqt(tree, source):
        return []
    checker = _Checker(path, source)
    checker.visit(tree)
    unique = {(f.line, f.code): f for f in checker.findings}
    return sorted(unique.values(), key=lambda f: (f.line, f.code))


def check_text(path: Path, source: str) -> list[Finding]:
    """Check a configuration, CI or object-map file line by line.

    Args:
        path: Where the text came from, for the report.
        source: Its contents.

    Returns:
        The findings, in line order.
    """
    findings = []
    for number, line in enumerate(source.splitlines(), start=1):
        if EXE_SPLIT.search(line):
            findings.append(Finding(path, number, "LQ013", "error", EXE_MESSAGE))
        match = DEAD_KEY.search(line)
        if match:
            findings.append(Finding(path, number, "LQ012", "warning",
                                    _dead_key_message(match.group(1))))
    return findings


def iter_files(paths: list[Path]):
    """Every file worth checking under ``paths``, skipping environments and build output.

    Args:
        paths: Files or directories.

    Yields:
        File paths.
    """
    for root in paths:
        if root.is_file():
            yield root
            continue
        for directory, subdirs, files in os.walk(root):
            # Pruned in place, so a virtualenv or node_modules is never even listed.
            subdirs[:] = sorted(d for d in subdirs if d not in SKIP_DIRS)
            for name in sorted(files):
                path = Path(directory) / name
                if path.suffix in {".py"} | TEXT_SUFFIXES or name in TEXT_NAMES:
                    yield path


def lint(paths: list[Path]) -> list[Finding]:
    """Check every relevant file under ``paths``.

    Args:
        paths: Files or directories.

    Returns:
        All findings, file by file.
    """
    findings = []
    for path in iter_files(paths):
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if path.suffix == ".py":
            findings.extend(check_python(path, source))
        else:
            findings.extend(check_text(path, source))
    return findings


def main(argv: list[str] | None = None) -> int:
    """Run the checker from the command line.

    Args:
        argv: Arguments, without the program name. Defaults to ``sys.argv[1:]``.

    Returns:
        The exit status: 1 when anything failing was found, else 0.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="*", type=Path, default=[Path(".")],
                        help="files or directories (default: the current directory)")
    parser.add_argument("--strict", action="store_true", help="fail on warnings too")
    parser.add_argument("--github", action="store_true",
                        help="print GitHub Actions annotations")
    args = parser.parse_args(argv)
    findings = lint(args.paths)
    for finding in findings:
        print(finding.render(github=args.github))
    counts = {s: sum(f.severity == s for f in findings) for s in ("error", "warning", "note")}
    print(f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['note']} note(s)",
          file=sys.stderr)
    failing = {"error", "warning"} if args.strict else {"error"}
    return 1 if any(f.severity in failing for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
