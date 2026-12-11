import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  blockedMessage,
  BOUNDARY_GRACE_MS,
  IDLE,
  IDLE_DELAY_MS,
  MIN_DELAY_MS,
  nextDelayMs,
  NOTHING_UNLOCKED,
  PROTOCOL,
  readSession,
  readUnlock,
  running,
  UNKNOWN,
} from "../src/session.js";

const full = JSON.stringify({
  protocol: PROTOCOL,
  session: { settings: { focus_minutes: 25 }, start_wall_ms: 1700000000000 },
  allowlist: {
    task: "DSA: segment trees",
    sites: { domains: ["leetcode.com"], urls: ["https://x.test/a"] },
    freeze: ["discord"],
  },
  phase: { kind: "focus", index: 2, total: 7, remaining_ms: 123456, is_focus: true },
});

describe("reading the daemon's reply", () => {
  it("reads a running session in full", () => {
    const state = readSession(full);
    assert.equal(state.kind, "running");
    assert.equal(state.phase, "focus");
    assert.equal(state.task, "DSA: segment trees");
    assert.deepEqual(state.domains, ["leetcode.com"]);
    assert.deepEqual(state.urls, ["https://x.test/a"]);
    assert.equal(state.remainingMs, 123456);
    assert.equal(state.phaseIndex, 2);
    assert.equal(state.totalPhases, 7);
  });

  it("tells no session apart from an unreadable reply", () => {
    // The distinction this project has got wrong three times. Both block
    // nothing, but they do not mean the same thing to the blocked page or to
    // when we ask again.
    assert.equal(readSession(JSON.stringify({ protocol: PROTOCOL, session: null, phase: null })), IDLE);
    assert.equal(readSession("not json"), UNKNOWN);
  });

  it("reads a finished but uncleared session as idle", () => {
    const body = JSON.stringify({
      protocol: PROTOCOL,
      session: { settings: {}, start_wall_ms: 1 },
      phase: null,
    });
    assert.equal(readSession(body), IDLE);
  });

  it("refuses a protocol it does not speak", () => {
    // Every number that is not this build's, including the one before it:
    // a daemon from before the effort clock calls itself protocol 1, and
    // reading its phase would mean reading effort remaining as time
    // remaining and leaving a tab open that should have closed.
    for (const protocol of [0, PROTOCOL - 1, PROTOCOL + 1, 99, "1", null, 1.5]) {
      const body = JSON.stringify({ protocol, session: null });
      assert.equal(readSession(body), UNKNOWN, `protocol ${protocol}`);
    }
  });

  it("refuses nonsense rather than throwing", () => {
    for (const body of ["", "   ", "not json", "[]", "null", "123", '"a string"', "{"]) {
      assert.equal(readSession(body), UNKNOWN, `body ${body}`);
    }
  });

  it("refuses a phase with no name", () => {
    for (const phase of [{ kind: "" }, { kind: 5 }, {}]) {
      const body = JSON.stringify({ protocol: PROTOCOL, session: { settings: {} }, phase });
      assert.equal(readSession(body), UNKNOWN);
    }
  });

  it("survives an allowlist that is missing or the wrong shape", () => {
    const body = JSON.stringify({
      protocol: PROTOCOL,
      session: { settings: {} },
      phase: { kind: "focus", remaining_ms: 10 },
    });
    const state = readSession(body);
    assert.equal(state.kind, "running");
    assert.equal(state.task, "");
    assert.deepEqual(state.domains, []);
    assert.deepEqual(state.urls, []);
  });

  it("survives sites that are not arrays", () => {
    const body = JSON.stringify({
      protocol: PROTOCOL,
      session: { settings: {} },
      allowlist: { task: 5, sites: { domains: "leetcode.com", urls: 3 } },
      phase: { kind: "focus", remaining_ms: 1 },
    });
    const state = readSession(body);
    assert.deepEqual(state.domains, []);
    assert.deepEqual(state.urls, []);
    assert.equal(state.task, "");
  });

  it("declares the protocol it speaks", () => {
    // Two since the effort clock. The daemon refuses to speak to a build
    // that says anything else, so this number and PROTOCOL in core/api.py
    // are one fact: there is a test on the daemon's side that says the same.
    assert.equal(PROTOCOL, 2);
  });
});

describe("when to ask again", () => {
  it("asks just after a boundary, not exactly on it", () => {
    // A request landing a moment early is told about the phase that is
    // ending rather than the one beginning.
    const state = running({ phase: "focus", remainingMs: 120_000 });
    assert.equal(nextDelayMs(state), 120_000 + BOUNDARY_GRACE_MS);
  });

  it("never asks sooner than chrome will allow", () => {
    // A phase with less than the floor left is waited out: the rules already
    // applied are the right ones until it ends.
    assert.equal(nextDelayMs(running({ phase: "focus", remainingMs: 0 })), MIN_DELAY_MS);
    assert.equal(nextDelayMs(running({ phase: "focus", remainingMs: 5_000 })), MIN_DELAY_MS);
  });

  it("ticks over steadily when nothing is running", () => {
    assert.equal(nextDelayMs(IDLE), IDLE_DELAY_MS);
    assert.equal(nextDelayMs(UNKNOWN), IDLE_DELAY_MS);
    assert.equal(nextDelayMs(null), IDLE_DELAY_MS);
  });

  it("handles a negative remaining time without asking in the past", () => {
    assert.equal(nextDelayMs(running({ phase: "focus", remainingMs: -5_000 })), MIN_DELAY_MS);
  });
});

describe("what the blocked page says", () => {
  it("names the task when there is one", () => {
    const message = blockedMessage(running({ phase: "focus", task: "DSA" }));
    assert.match(message, /"DSA"/);
  });

  it("manages without a task", () => {
    const message = blockedMessage(running({ phase: "focus", task: "" }));
    assert.match(message, /this session/);
  });

  it("says so when the block is stale", () => {
    // Being honest here matters: a block with no session behind it is the
    // extension being wrong, and saying "not part of your session" would be
    // a lie the person cannot check.
    assert.match(blockedMessage(IDLE), /stale/);
    assert.match(blockedMessage(UNKNOWN), /could not reach/);
  });
});

describe("the unlocked window", () => {
  it("is read from any answer, session or not", () => {
    const body = JSON.stringify({
      protocol: 2,
      session: null,
      phase: null,
      unlock: { nonce: "abc123abc123abc1", asked: false, asked_nonce: "" },
    });
    assert.equal(readUnlock(body).nonce, "abc123abc123abc1");
  });

  it("carries who is asking, and only while they are", () => {
    const asking = JSON.stringify({
      unlock: { nonce: "", asked: true, asked_nonce: "deadbeefdeadbeef" },
    });
    assert.equal(readUnlock(asking).asked, true);
    assert.equal(readUnlock(asking).askedNonce, "deadbeefdeadbeef");
  });

  it("reads anything it cannot understand as nothing unlocked", () => {
    // Which is the state where everything is blocked. A half read answer
    // must never be the one that lets a window through.
    for (const body of ["", "not json", "{}", '{"unlock": null}',
                        '{"unlock": []}', '{"unlock": "yes"}']) {
      assert.deepEqual(readUnlock(body), NOTHING_UNLOCKED);
    }
  });

  it("will not take a truthy value for a yes", () => {
    const body = '{"unlock": {"nonce": 7, "asked": "yes", "asked_nonce": null}}';
    assert.deepEqual(readUnlock(body), NOTHING_UNLOCKED);
  });
});
