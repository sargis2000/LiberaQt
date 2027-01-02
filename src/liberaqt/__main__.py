"""The ``liberaqt`` command as ``python -m liberaqt``, for a shell that does not find it by name."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
