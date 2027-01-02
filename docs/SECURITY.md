# Security

LiberaQT works by putting a small agent into the application you test. Whoever can talk to that
agent can do what the application can do: read its objects, call its functions, click and type in
it. That is what makes testing possible, and why the agent is careful about whom it talks to.

## What protects you

- **It sleeps unless a test wakes it.** Without the variable `LIBERAQT_TOKEN` in its environment, an
  agent that is loaded does nothing: it opens no connection and answers nobody.
- **Only this computer can reach it.** It listens on `127.0.0.1` and never on a network address.
- **Only the test that started it can use it.** Each launch makes a new random token, and the agent
  answers one client, which has to know it.
- **It says that it is there.** An application with an active agent writes a line about it to its
  log when it starts.

Other programs of the same user can read that user's processes, the token included. LiberaQT does
not protect one program from another that runs under the same account; neither does the operating
system.

## What you should do

- **Never ship the agent with your application.** It belongs on the computers that test it. It is
  installed in a folder of the user's own, never in the application's, so this only happens when
  somebody copies it there.
- **Take agents from a place you trust.** `liberaqt agents install` downloads them from this
  project's releases on GitHub, checks each against its published SHA-256 checksum, and refuses a
  file that does not match. Set `LIBERAQT_AGENT_BASE_URL` to use a copy inside your network.
- **Treat what a failed test leaves behind like a screenshot.** `liberaqt-trace/` holds pictures of
  the application and most of the text that the test typed into it. Left out are the token and what
  was typed or filled into a password field. What a test hands to a method with `invoke()` stays in,
  a password too.

## Reporting a problem

Please do not open a public issue for a security problem. Report it privately, under
[Security, Report a vulnerability](https://github.com/sargis2000/LiberaQt/security/advisories/new).
Say which version you use, what an attacker could do, and how to show it.

Fixes go into the newest release. Older ones are not corrected.
