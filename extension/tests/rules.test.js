import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ALLOW_PRIORITY,
  ALWAYS_ALLOWED_DOMAINS,
  BLOCKED_PAGE,
  BLOCK_PRIORITY,
  CATCH_ALL_ID,
  FIRST_SITE_ID,
  LOCAL_ALLOW_ID,
  LOCAL_PRIORITY,
  bareDomain,
  ownedRuleIds,
  rulesFor,
  UNLOCK_ID,
  UNLOCK_PRIORITY,
  unlockRulesFor,
  urlFilterFor,
} from "../src/rules.js";

const focus = {
  phase: "focus",
  domains: ["leetcode.com", "codeforces.com"],
  urls: ["https://www.youtube.com/watch?v=ZBHKZF5w4YU"],
};

describe("when to block at all", () => {
  it("blocks nothing during a break", () => {
    assert.deepEqual(rulesFor({ ...focus, phase: "short_break" }), []);
    assert.deepEqual(rulesFor({ ...focus, phase: "long_break" }), []);
  });

  it("blocks nothing with no session", () => {
    assert.deepEqual(rulesFor(null), []);
    assert.deepEqual(rulesFor({ phase: null }), []);
    assert.deepEqual(rulesFor(undefined), []);
  });

  it("blocks nothing for a phase it does not recognise", () => {
    // Failing open on purpose: a blocker stuck on is worse than one stuck
    // off, because the person it traps cannot work and cannot see why.
    assert.deepEqual(rulesFor({ ...focus, phase: "meditation" }), []);
  });

  it("blocks during focus", () => {
    assert.ok(rulesFor(focus).length > 0);
  });
});

describe("the catch all", () => {
  it("redirects every navigation to the blocked page", () => {
    const rule = rulesFor(focus).find((r) => r.id === CATCH_ALL_ID);
    assert.equal(rule.action.type, "redirect");
    assert.equal(rule.action.redirect.extensionPath, BLOCKED_PAGE);
    assert.equal(rule.condition.urlFilter, "*");
  });

  it("is outranked by every allow rule", () => {
    // Chrome resolves by priority, so an allow that does not outrank the
    // block would silently do nothing at all.
    const rules = rulesFor(focus);
    const block = rules.find((r) => r.id === CATCH_ALL_ID);
    for (const rule of rules.filter((r) => r.action.type === "allow")) {
      assert.ok(rule.priority > block.priority, `${rule.id} must outrank the block`);
    }
    assert.ok(ALLOW_PRIORITY > BLOCK_PRIORITY);
    assert.ok(LOCAL_PRIORITY > ALLOW_PRIORITY);
  });

  it("touches only top level navigations", () => {
    // Blocking sub-resources would break allowed pages that load from a CDN.
    for (const rule of rulesFor(focus)) {
      assert.deepEqual(rule.condition.resourceTypes, ["main_frame"]);
    }
  });
});

describe("not blocking itself", () => {
  it("always allows loopback", () => {
    const rule = rulesFor(focus).find((r) => r.id === LOCAL_ALLOW_ID);
    assert.deepEqual(rule.condition.requestDomains, ALWAYS_ALLOWED_DOMAINS);
    assert.equal(rule.action.type, "allow");
  });

  it("names the hosts rather than trusting the constant", () => {
    // The test above compares the rule against the constant, so it passes
    // whatever the constant says. This is the one that fails if an entry is
    // dropped: loopback, or the site the work happens on.
    assert.ok(ALWAYS_ALLOWED_DOMAINS.includes("localhost"));
    assert.ok(ALWAYS_ALLOWED_DOMAINS.includes("127.0.0.1"));
    assert.ok(ALWAYS_ALLOWED_DOMAINS.includes("claude.ai"));
  });

  it("allows loopback even when the allowlist is empty", () => {
    // Without this the catch all blocks the polling that reports the session
    // is over, and the block outlives the focus phase with nothing left to
    // notice.
    const rules = rulesFor({ phase: "focus", domains: [], urls: [] });
    assert.ok(rules.some((r) => r.id === LOCAL_ALLOW_ID));
    assert.ok(rules.some((r) => r.id === CATCH_ALL_ID));
  });

  it("outranks everything", () => {
    const rules = rulesFor(focus);
    const local = rules.find((r) => r.id === LOCAL_ALLOW_ID);
    for (const other of rules.filter((r) => r.id !== LOCAL_ALLOW_ID)) {
      assert.ok(local.priority > other.priority);
    }
  });
});

describe("allowing sites", () => {
  it("matches a domain and its subdomains by host, not by string", () => {
    const rule = rulesFor(focus).find((r) => r.id === FIRST_SITE_ID);
    assert.deepEqual(rule.condition.requestDomains, ["leetcode.com", "codeforces.com"]);
    assert.equal(rule.condition.urlFilter, undefined);
  });

  it("gives each url entry its own rule", () => {
    const rules = rulesFor(focus).filter((r) => r.id > FIRST_SITE_ID);
    assert.equal(rules.length, 1);
    assert.equal(rules[0].condition.urlFilter, "||youtube.com/watch?v=ZBHKZF5w4YU");
  });

  it("omits the domain rule when there are no domains", () => {
    const rules = rulesFor({ phase: "focus", domains: [], urls: ["https://x.test/a"] });
    assert.equal(rules.find((r) => r.id === FIRST_SITE_ID), undefined);
    assert.ok(rules.some((r) => r.condition.urlFilter === "||x.test/a"));
  });

  it("ignores blank and missing entries", () => {
    const rules = rulesFor({ phase: "focus", domains: ["", "  ", "a.test"], urls: [null, ""] });
    const domainRule = rules.find((r) => r.id === FIRST_SITE_ID);
    assert.deepEqual(domainRule.condition.requestDomains, ["a.test"]);
    assert.equal(rules.filter((r) => r.id > FIRST_SITE_ID).length, 0);
  });

  it("survives an allowlist that is not a list", () => {
    const rules = rulesFor({ phase: "focus", domains: "leetcode.com", urls: 5 });
    assert.ok(rules.some((r) => r.id === CATCH_ALL_ID));
    assert.equal(rules.find((r) => r.id === FIRST_SITE_ID), undefined);
  });

  it("gives every rule a unique id", () => {
    const ids = rulesFor({
      phase: "focus",
      domains: ["a.test"],
      urls: ["https://b.test/1", "https://c.test/2", "https://d.test/3"],
    }).map((r) => r.id);
    assert.equal(new Set(ids).size, ids.length);
  });
});

describe("reading a domain entry", () => {
  it("takes the bare host out of whatever was pasted", () => {
    assert.equal(bareDomain("leetcode.com"), "leetcode.com");
    assert.equal(bareDomain("https://www.leetcode.com/problems/"), "leetcode.com");
    assert.equal(bareDomain("HTTPS://LeetCode.COM"), "leetcode.com");
    assert.equal(bareDomain("leetcode.com:8443"), "leetcode.com");
    assert.equal(bareDomain("user:pw@leetcode.com"), "leetcode.com");
    assert.equal(bareDomain("leetcode.com."), "leetcode.com");
  });

  it("drops a leading www, since an entry for it means the site", () => {
    assert.equal(bareDomain("www.leetcode.com"), "leetcode.com");
  });

  it("keeps a bracketed ipv6 literal whole", () => {
    assert.equal(bareDomain("[fe80::1]:8080"), "[fe80::1]");
  });

  it("gives nothing back for nothing", () => {
    for (const entry of ["", "   ", null, undefined, "https://"]) {
      assert.equal(bareDomain(entry), "");
    }
  });
});

describe("reading a url entry", () => {
  it("anchors on the host and keeps the path", () => {
    assert.equal(urlFilterFor("https://cp-algorithms.com/x.html"), "||cp-algorithms.com/x.html");
  });

  it("treats http and https as the same page", () => {
    assert.equal(urlFilterFor("http://a.test/x"), urlFilterFor("https://a.test/x"));
  });

  it("drops a leading www so the entry matches either form", () => {
    assert.equal(urlFilterFor("https://www.youtube.com/watch?v=x"), "||youtube.com/watch?v=x");
  });

  it("refuses something with no host", () => {
    for (const url of ["", "   ", null, "/just/a/path", "https://"]) {
      assert.equal(urlFilterFor(url), "");
    }
  });
});

describe("the ids it owns", () => {
  it("covers the fixed rules and the site range", () => {
    const ids = ownedRuleIds();
    assert.ok(ids.includes(CATCH_ALL_ID));
    assert.ok(ids.includes(LOCAL_ALLOW_ID));
    assert.ok(ids.includes(FIRST_SITE_ID));
    assert.equal(new Set(ids).size, ids.length);
  });

  it("covers every id a rule set can actually use", () => {
    const urls = Array.from({ length: 150 }, (_, i) => `https://s${i}.test/x`);
    const used = rulesFor({ phase: "focus", domains: ["a.test"], urls }).map((r) => r.id);
    const owned = new Set(ownedRuleIds());
    for (const id of used) assert.ok(owned.has(id), `id ${id} is not owned`);
  });
});

describe("one unlocked window", () => {
  const MINE = "0123456789abcdef0123";
  const OTHER = "fedcba9876543210fedc";

  it("allows exactly the tabs in that window", () => {
    const rules = unlockRulesFor(focus, MINE, MINE, [7, 9]);
    assert.equal(rules.length, 1);
    assert.deepEqual(rules[0].condition.tabIds, [7, 9]);
    assert.equal(rules[0].action.type, "allow");
    assert.deepEqual(rules[0].condition.resourceTypes, ["main_frame"]);
  });

  it("outranks the sites, which already outrank the block", () => {
    const [rule] = unlockRulesFor(focus, MINE, MINE, [7]);
    assert.ok(rule.priority > ALLOW_PRIORITY);
    assert.ok(ALLOW_PRIORITY > BLOCK_PRIORITY);
  });

  it("does nothing for a grant this browser did not ask for", () => {
    // The Chrome restart case. The key this browser minted is gone with the
    // session storage it lived in, so the grant on disk names a window that
    // no longer exists and everything is blocked again.
    assert.deepEqual(unlockRulesFor(focus, OTHER, MINE, [7]), []);
    assert.deepEqual(unlockRulesFor(focus, MINE, "", [7]), []);
    assert.deepEqual(unlockRulesFor(focus, "", "", [7]), []);
  });

  it("does nothing when the window has no tabs left", () => {
    // Chrome rejects an empty tabIds outright, so this would be an
    // exception rather than a rule that merely allowed nothing.
    assert.deepEqual(unlockRulesFor(focus, MINE, MINE, []), []);
    assert.deepEqual(unlockRulesFor(focus, MINE, MINE, null), []);
    assert.deepEqual(unlockRulesFor(focus, MINE, MINE, ["7"]), []);
  });

  it("does nothing when nothing is blocked", () => {
    for (const state of [null, { phase: "break" }, { kind: "idle" }]) {
      assert.deepEqual(unlockRulesFor(state, MINE, MINE, [7]), []);
    }
  });

  it("is not in the set the dynamic rebuild clears", () => {
    // The two sets are separate on purpose: the block is dynamic, the
    // exemption is session scoped, and a rebuild of one must not reach into
    // the other. Sharing id 1 is only safe because of that.
    assert.equal(UNLOCK_ID, 1);
    assert.equal(CATCH_ALL_ID, 1);
    assert.ok(rulesFor(focus).every((rule) => rule.priority !== UNLOCK_PRIORITY));
  });
});
