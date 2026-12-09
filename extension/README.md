# The browser half

Chrome extension, Manifest V3, no dependencies and no build step. The files
Chrome loads are `manifest.json`, `src/` and `blocked.html`; `package.json`
and `tests/` are only here so the logic can be tested, and Chrome ignores
them.

`package.json` exists for two lines: `"type": "module"`, so the same ES module
files run in Node and in a service worker without a build, and a `test`
script. There are no dependencies, and `node --test` is built in.

```
cd extension
npm test          # or: node --test tests/*.test.js
```

## What is tested, and what is not

`src/rules.js` and `src/session.js` are pure and carry every decision: which
rules a session produces, how a domain or URL entry is read, and what the
daemon's reply means. Those have tests.

`src/background.js` is the service worker, and it is deliberately thin:
poll, call a pure function, apply the result. There is nothing in it worth
testing that is not already covered, and testing it would mean mocking the
whole `chrome` namespace to prove that an array was passed along.

## The one thing worth knowing

Blocking fails **open**. A break, no session, an unreachable daemon or a
session this build cannot parse all produce no rules at all. A blocker stuck
on is worse than one stuck off, because the person it traps cannot work and
cannot easily discover why.

Since the effort clock the reply carries a protocol number, and one that does
not match this build counts as a session it cannot parse: no rules, nothing
blocked. An extension still loaded from before that change therefore keeps a
stale copy of this code and fails open the whole time it sits beside a current
daemon. Reloading it at `chrome://extensions` is the whole of the fix, and it
belongs in the same sitting as the daemon install.

The extension also always allows loopback, whatever the allowlist says. Its
own requests are subject to its own rules, so without that exemption the
catch-all would block the polling that tells it the focus phase has ended,
and the block would outlive the session with nothing left running to notice.
