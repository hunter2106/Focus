import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import { BLOCKED_PAGE } from "../src/rules.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const manifest = JSON.parse(readFileSync(join(root, "manifest.json"), "utf8"));

/**
 * The manifest is the one file here with no behaviour and total authority: a
 * missing permission or a path that does not resolve produces an extension
 * that loads and quietly does nothing. These check the things that fail that
 * way rather than loudly.
 */
describe("the manifest", () => {
  it("is manifest v3", () => {
    assert.equal(manifest.manifest_version, 3);
  });

  it("asks for exactly the permissions it uses", () => {
    // declarativeNetRequest to block, alarms to wake at a boundary, storage
    // so the blocked page can read the session the worker fetched, and tabs
    // to read what is open so the phone can be offered it.
    assert.deepEqual([...manifest.permissions].sort(), [
      "alarms",
      "declarativeNetRequest",
      "storage",
      "tabs",
    ]);
  });

  it("asks for no host permission beyond the daemon on loopback", () => {
    // An extension that can block every site and also read every site is a
    // much bigger thing to trust than one that cannot.
    assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1:46337/*"]);
  });

  it("does not ask to read or change what is on a page", () => {
    // This list used to include "tabs", and it was removed deliberately
    // rather than quietly: mirroring the open tabs to the phone cannot be
    // done without reading them, and Chrome will say so on the permission
    // prompt as "Read your browsing history". That is the whole cost of the
    // feature and it is paid once, visibly.
    //
    // What stays refused is the much larger thing: reading or changing the
    // contents of a page, the cookies on it, or the history behind it. The
    // extension sees that a tab exists, its title and its url, and nothing
    // inside it.
    const asked = [...(manifest.permissions ?? []), ...(manifest.host_permissions ?? [])];
    for (const unwanted of ["scripting", "webRequest", "<all_urls>", "cookies", "history"]) {
      assert.ok(!asked.includes(unwanted), `should not ask for ${unwanted}`);
    }
  });

  it("reaches the daemon's tabs route on the same loopback host permission", () => {
    // A second url the worker posts to, and the host permission has to
    // cover it or the fetch fails silently at runtime.
    const worker = readFileSync(join(root, manifest.background.service_worker), "utf8");
    const posted = worker.match(/TABS_URL = "([^"]+)"/)?.[1];
    assert.ok(posted, "the worker should name the tabs url");
    const allowed = manifest.host_permissions[0].replace("/*", "");
    assert.ok(posted.startsWith(allowed), `${posted} is outside ${allowed}`);
  });

  it("runs the worker as a module, since the source uses imports", () => {
    assert.equal(manifest.background.type, "module");
  });

  it("points at files that exist", () => {
    const paths = [
      manifest.background.service_worker,
      ...Object.values(manifest.icons),
      ...Object.values(manifest.action.default_icon),
      manifest.action.default_popup,
      ...manifest.web_accessible_resources.flatMap((entry) => entry.resources),
    ];
    for (const path of paths) {
      assert.ok(existsSync(join(root, path)), `${path} is missing`);
    }
  });

  it("makes the blocked page reachable, since a redirect target must be", () => {
    // Without this the catch-all rule redirects to something Chrome refuses
    // to load, and a blocked navigation shows an error rather than an
    // explanation.
    const resources = manifest.web_accessible_resources.flatMap((e) => e.resources);
    assert.ok(resources.includes(BLOCKED_PAGE.replace(/^\//, "")));
  });

  it("rotates the blocked page's url so sites cannot fingerprint it", () => {
    for (const entry of manifest.web_accessible_resources) {
      assert.equal(entry.use_dynamic_url, true);
    }
  });

  it("agrees with the url the worker actually fetches", () => {
    // A host permission that does not cover the fetch produces a request
    // blocked by Chrome with nothing in the extension to explain it.
    const worker = readFileSync(join(root, manifest.background.service_worker), "utf8");
    const url = worker.match(/SESSION_URL = "([^"]+)"/)?.[1];
    assert.ok(url, "the worker should name the url it fetches");
    const host = new URL(url);
    assert.ok(
      manifest.host_permissions.some((pattern) =>
        pattern.startsWith(`${host.protocol}//${host.host}`),
      ),
      `${url} is not covered by ${manifest.host_permissions}`,
    );
  });
});

describe("the worker's wiring", () => {
  const worker = readFileSync(join(root, "src/background.js"), "utf8");

  it("answers the message the blocked page sends", () => {
    // The blocked page has a "check again" button. Without a listener it
    // sends a message nothing answers, so the button looks like it works and
    // does nothing, which is worse than not having it.
    const page = readFileSync(join(root, "src/blocked.js"), "utf8");
    const sent = page.match(/type:\s*"([^"]+)"/)?.[1];
    assert.ok(sent, "the page should send a typed message");
    assert.ok(worker.includes("onMessage"), "the worker should listen for messages");
    assert.ok(worker.includes(`"${sent}"`), `the worker should handle "${sent}"`);
  });

  it("refreshes on every event that can wake it", () => {
    for (const event of ["onInstalled", "onStartup", "onAlarm"]) {
      assert.ok(worker.includes(event), `should handle ${event}`);
    }
  });

  it("does not listen for a click the icon can no longer send", () => {
    // The icon opens the popup, and Chrome does not fire onClicked when
    // there is one. A listener left behind would be dead code that reads
    // like the way the icon works.
    assert.ok(!/chrome\.action\.onClicked/.test(worker));
    assert.equal(manifest.action.default_popup, "popup.html");
  });

  it("handles every message the popup sends", () => {
    // The same fault as the blocked page's button, three times over: a
    // message nothing answers is a button that looks like it works.
    const popup = readFileSync(join(root, "src/popup.js"), "utf8");
    const sent = [...popup.matchAll(/type:\s*"([^"]+)"/g)].map((m) => m[1]);
    assert.ok(sent.length >= 3, "the popup should send its three messages");
    for (const type of new Set(sent)) {
      assert.ok(worker.includes(`"${type}"`), `the worker should handle "${type}"`);
    }
  });

  it("reaches the unlock and lock routes on the same host permission", () => {
    const allowed = manifest.host_permissions[0].replace("/*", "");
    for (const name of ["UNLOCK_URL", "LOCK_URL"]) {
      const url = worker.match(new RegExp(`${name} = "([^"]+)"`))?.[1];
      assert.ok(url, `the worker should name ${name}`);
      assert.ok(url.startsWith(allowed), `${url} is outside ${allowed}`);
    }
  });

  it("keeps the exemption out of the ruleset the block lives in", () => {
    // Session rules are cleared on browser shutdown and on an update. The
    // exemption belongs there and the block does not: if the two ever come
    // apart it has to be the exemption that is lost.
    assert.ok(worker.includes("updateSessionRules"), "the exemption is session scoped");
    assert.ok(worker.includes("updateDynamicRules"), "the block is not");
    const session = worker.indexOf("updateSessionRules");
    const around = worker.slice(session - 400, session);
    assert.ok(!around.includes("ownedRuleIds"), "the two rebuilds are separate");
  });

  it("clears every rule it may own before adding any", () => {
    // Removing only the ids about to be added would leave a rule from a
    // longer previous allowlist in place, and a stale allow rule is a hole
    // nothing reports.
    assert.ok(worker.includes("removeRuleIds: ownedRuleIds()"));
  });
});
