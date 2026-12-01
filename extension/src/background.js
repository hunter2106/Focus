/**
 * The service worker: ask the daemon, apply the rules, schedule the next ask.
 *
 * Deliberately thin. Every decision is in rules.js and session.js, which are
 * pure and tested, so what is left here is three lines of sequencing and the
 * chrome calls. Testing this file would mean mocking the whole chrome
 * namespace to prove an array was passed along.
 *
 * Nothing here computes a phase. The daemon is asked, says which phase is
 * running and how long is left, and the next ask is scheduled for the
 * boundary. The phase arithmetic exists twice already, on the PC and the
 * phone, kept in step by a test; a third copy with nothing checking it would
 * eventually disagree with the other two.
 */

import { ownedRuleIds, rulesFor } from "./rules.js";
import { UNKNOWN, nextDelayMs, readSession } from "./session.js";
import { activeUrl, tabsToPublish, worthSending } from "./tabs.js";

const SESSION_URL = "http://127.0.0.1:46337/session";
const TABS_URL = "http://127.0.0.1:46337/tabs";
const ALARM = "focus-refresh";
const STATE_KEY = "focusState";

/**
 * Asks the daemon what is running.
 *
 * Needs no token, because this is loopback and the daemon exempts reads from
 * it: /etc/focus/session.json is world readable, so anything on the machine
 * can already see the session and a token here would protect nothing while
 * making the extension go through pairing.
 *
 * Every failure reads as UNKNOWN, which produces no rules. Failing open is
 * the point: a blocker stuck on is worse than one stuck off, because the
 * person it traps cannot work and cannot easily find out why.
 */
async function askDaemon() {
  try {
    const response = await fetch(SESSION_URL, { cache: "no-store" });
    if (!response.ok) return UNKNOWN;
    return readSession(await response.text());
  } catch {
    return UNKNOWN;
  }
}

/**
 * Replaces this extension's rules with the ones for the current state.
 *
 * Every id it may own is removed first, rather than only the ids it is about
 * to add. Removing just the new set would leave a rule from a longer previous
 * allowlist in place, and a stale allow rule is a hole that nothing reports.
 */
async function applyRules(state) {
  const addRules = rulesFor(state);
  await chrome.declarativeNetRequest.updateDynamicRules({
    removeRuleIds: ownedRuleIds(),
    addRules,
  });
  return addRules.length;
}

async function refresh(reason) {
  // Re-stated on every refresh as well as on every tab event. The daemon
  // calls a list stale after two minutes, and a browser left untouched would
  // otherwise drop off the phone while still sitting there open.
  publishTabs(reason);
  const state = await askDaemon();
  const applied = await applyRules(state);
  // Kept where the blocked page can read it, since that page cannot ask the
  // daemon itself without the host permission applying to it as well.
  await chrome.storage.session.set({ [STATE_KEY]: state });
  await chrome.alarms.create(ALARM, { when: Date.now() + nextDelayMs(state) });
  console.log(
    `[focus] ${reason}: ${state.kind}` +
      (state.kind === "running" ? ` ${state.phase}` : "") +
      `, ${applied} rules`,
  );
}

/**
 * Tells the daemon what is open, so the phone can offer it back to you.
 *
 * The phone cannot open a page by itself: Android has restricted background
 * activity starts since Android 10 and a foreground service is not one of the
 * documented exemptions, so what it can do is hold the list and open one when
 * you tap it. This is the half that puts the list there.
 *
 * Only normal windows. Incognito is excluded explicitly rather than relying
 * on the extension not being granted access to it, because that is a setting
 * a user can turn on without thinking about this feature at all.
 *
 * Failures are silent and that is deliberate. The daemon not being there is
 * the ordinary case on a machine where it is not installed, and an extension
 * that logged an error every few seconds about a feature you are not using
 * would be worse than one that quietly does nothing.
 */
let lastPublished = null;
let lastActive = "";

async function publishTabs(reason) {
  let raw;
  try {
    raw = await chrome.tabs.query({ windowType: "normal" });
  } catch {
    return;
  }
  const normal = raw.filter((tab) => tab?.incognito !== true);
  const tabs = tabsToPublish(normal);
  const active = activeUrl(normal);
  if (!worthSending(tabs, lastPublished, active, lastActive)) return;
  try {
    const response = await fetch(TABS_URL, {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tabs, active }),
    });
    if (!response.ok) return;
  } catch {
    // The daemon is not there. Nothing to say and nothing to retry: the next
    // tab event will try again.
    return;
  }
  lastPublished = tabs;
  lastActive = active;
  console.log(`[focus] published ${tabs.length} tabs (${reason})`);
}

// Every way a tab can change. onUpdated alone misses a tab being closed, and
// onRemoved alone misses the title arriving after the page loads, which is
// the one that decides what the list on the phone actually reads as.
chrome.tabs.onCreated.addListener(() => publishTabs("tab opened"));
chrome.tabs.onRemoved.addListener(() => publishTabs("tab closed"));
chrome.tabs.onUpdated.addListener(() => publishTabs("tab changed"));
chrome.tabs.onMoved.addListener(() => publishTabs("tab moved"));
// The one that mirroring lives on. Switching tabs changes no tab, so none of
// the listeners above fire for it, and without this the phone would follow
// pages being opened and closed but never the one you are actually looking at.
chrome.tabs.onActivated.addListener(() => publishTabs("tab switched"));
chrome.windows.onFocusChanged.addListener(() => publishTabs("window switched"));

chrome.runtime.onInstalled.addListener(() => refresh("installed"));
chrome.runtime.onStartup.addListener(() => refresh("browser started"));
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM) refresh("alarm");
});
// Clicking the icon asks now, which is the way out when a session has just
// started and the next scheduled ask is up to a minute away.
chrome.action.onClicked.addListener(() => refresh("asked by hand"));

// The blocked page's "check again" button. Without this listener that button
// sends a message nothing answers, so it looks like it works and does
// nothing, which is worse than not having it.
chrome.runtime.onMessage.addListener((message, _sender, respond) => {
    if (message?.type !== "refresh") return false;
    refresh("asked from the blocked page").then(() => respond({ ok: true }));
    // Returning true keeps the message channel open for the async respond.
    return true;
});
