---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

I am trying to drive a vendor's Qt application with the `liberaqt` Python package on 64-bit
Windows 11. The application is `C:/Tools/Vendor/bin/vendor.exe`; its About box says it was built
with Qt 5.15 and it is a 32-bit program. `LiberaQt().launch(...)` starts it, the window appears,
and then `launch()` fails with `LaunchError: the liberaqt agent did not report a port`. I have
not changed anything else. What should I check and do, in order?
