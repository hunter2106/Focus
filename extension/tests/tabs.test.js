import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { MAX_TABS, TITLE_LIMIT, activeUrl, tabsToPublish, worthSending } from "../src/tabs.js";

/**
 * What leaves the browser, and how often.
 *
 * The first half is privacy: this is the last point at which a url can be
 * stopped from reaching another device at all. The daemon refuses the same
 * things again on arrival, but by then it has already crossed a socket.
 *
 * The second half is restraint. The worker hears about every tab event, and a
 * page that updates its own title fires one every few seconds.
 */
describe("what is worth publishing", () => {
  it("sends an ordinary page", () => {
    const sent = tabsToPublish([{ title: "Claude", url: "https://claude.ai/new" }]);
    assert.deepEqual(sent, [{ title: "Claude", url: "https://claude.ai/new" }]);
  });

  it("does not send the browser's own pages", () => {
    const sent = tabsToPublish([
      { title: "Extensions", url: "chrome://extensions" },
      { title: "New tab", url: "about:blank" },
      { title: "Options", url: "chrome-extension://abc/options.html" },
    ]);
    assert.deepEqual(sent, []);
  });

  it("does not send local files", () => {
    // A file:// url is a path on this machine. It would not open on the
    // phone, and it says where things are on the laptop.
    assert.deepEqual(tabsToPublish([{ title: "cv", url: "file:///home/me/cv.pdf" }]), []);
  });

  it("does not send a tab with no url at all", () => {
    assert.deepEqual(tabsToPublish([{ title: "loading" }, {}, null]), []);
  });

  it("keeps the order the tab strip is in", () => {
    const sent = tabsToPublish([
      { title: "one", url: "https://a.test" },
      { title: "two", url: "https://b.test" },
    ]);
    assert.deepEqual(sent.map((tab) => tab.title), ["one", "two"]);
  });

  it("sends the same page open twice only once", () => {
    const sent = tabsToPublish([
      { title: "Claude", url: "https://claude.ai" },
      { title: "Claude", url: "https://claude.ai" },
    ]);
    assert.equal(sent.length, 1);
  });

  it("flattens a title onto one line and cuts a long one", () => {
    const sent = tabsToPublish([
      { title: `  a\n\tb  `, url: "https://a.test" },
      { title: "T".repeat(500), url: "https://b.test" },
    ]);
    assert.equal(sent[0].title, "a b");
    assert.equal(sent[1].title.length, TITLE_LIMIT);
  });

  it("stops at the cap", () => {
    const raw = Array.from({ length: 300 }, (_, i) => ({
      title: String(i),
      url: `https://x.test/${i}`,
    }));
    assert.equal(tabsToPublish(raw).length, MAX_TABS);
  });

  it("does not let refused tabs use up the cap", () => {
    const raw = Array.from({ length: MAX_TABS }, () => ({
      title: "settings",
      url: "chrome://settings",
    }));
    raw.push({ title: "real", url: "https://claude.ai" });
    assert.deepEqual(tabsToPublish(raw).map((tab) => tab.title), ["real"]);
  });

  it("survives being handed nothing", () => {
    assert.deepEqual(tabsToPublish(undefined), []);
    assert.deepEqual(tabsToPublish([]), []);
  });
});

describe("which tab is in front", () => {
  it("is the active one", () => {
    const url = activeUrl([
      { url: "https://a.test", active: false },
      { url: "https://b.test", active: true },
    ]);
    assert.equal(url, "https://b.test");
  });

  it("is refused on the same terms as the rest", () => {
    // This is the one the phone may be told to open by itself.
    assert.equal(activeUrl([{ url: "chrome://settings", active: true }]), "");
    assert.equal(activeUrl([{ url: "file:///etc/passwd", active: true }]), "");
  });

  it("is empty when nothing is active", () => {
    assert.equal(activeUrl([{ url: "https://a.test", active: false }]), "");
    assert.equal(activeUrl([]), "");
    assert.equal(activeUrl(undefined), "");
  });
});

describe("when it is worth sending again", () => {
  const one = [{ title: "Claude", url: "https://claude.ai" }];

  it("sends the first list", () => {
    assert.equal(worthSending(one, null), true);
  });

  it("does not send the same list twice", () => {
    // The whole point. Without this a page that updates its own title makes
    // this a request a second, for no new information.
    assert.equal(worthSending(one, [...one]), false);
  });

  it("sends when a tab is opened or closed", () => {
    assert.equal(worthSending([...one, { title: "x", url: "https://x.test" }], one), true);
    assert.equal(worthSending([], one), true);
  });

  it("sends when a title changes, since that is what the phone reads", () => {
    assert.equal(
      worthSending([{ title: "Claude · chat", url: "https://claude.ai" }], one),
      true,
    );
  });

  it("sends when tabs are reordered", () => {
    const a = { title: "a", url: "https://a.test" };
    const b = { title: "b", url: "https://b.test" };
    assert.equal(worthSending([b, a], [a, b]), true);
  });

  it("sends when you switch tabs, even though the list did not change", () => {
    // The whole of what mirroring follows. Switching tabs opens and closes
    // nothing, so without this the phone would follow pages appearing and
    // disappearing but never the one you are actually looking at.
    assert.equal(
      worthSending(one, one, "https://b.test", "https://a.test"),
      true,
    );
    assert.equal(worthSending(one, one, "https://a.test", "https://a.test"), false);
  });

  it("treats an empty list and never having sent as different", () => {
    // "The browser has nothing open worth carrying" has to reach the daemon
    // once, or the phone keeps offering the last thing it was told.
    assert.equal(worthSending([], null), true);
    assert.equal(worthSending([], []), false);
  });
});
