---
type: llm
weight: 1
---

The application starts but no agent attaches, which is an injection problem, not a test-code
problem. Pass only if the response:

- Makes `liberaqt doctor` on the executable the first step, because it reads the Qt version,
  compiler and architecture from the binary and says whether a matching agent is installed.
- Explains that the agent must match the application's Qt minor version (5.15), compiler family
  (MSVC versus MinGW) and architecture, and that this one needs a **32-bit (x86)** agent even
  though Windows is 64-bit.
- Gets a matching agent with `liberaqt agents install` given the executable, which reads the ABI
  from the binary. If it suggests the `--qt`/`--compiler` form instead, it must also warn that
  this form assumes the host's architecture. Building one with `liberaqt agents build` is also
  acceptable.
- Mentions at least one of the deeper checks for when a matching agent is present: setting
  `QT_DEBUG_PLUGINS=1` (for example through `launch(env=...)`) to see why Qt refuses the plugin,
  a bundled `qt.conf` redirecting plugin paths, a statically linked Qt, or a process that never
  creates a `QGuiApplication`.
- Does not tell the user to change their test code, add sleeps, or raise the launch timeout as
  the fix, and does not recommend an LD_PRELOAD or embedded-agent mode.
