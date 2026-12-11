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

import { UNLOCK_ID, ownedRuleIds, rulesFor, unlockRulesFor } from "./rules.js";
import {
  NOTHING_UNLOCKED,
  UNKNOWN,
  nextDelayMs,
  readSession,
  readUnlock,
} from "./session.js";
import { activeUrl, tabsToPublish, worthSending } from "./tabs.js";

const SESSION_URL = "http://127.0.0.1:46337/session";
const TABS_URL = "http://127.0.0.1:46337/tabs";
const UNLOCK_URL = "http://127.0.0.1:46337/unlock";
const LOCK_URL = "http://127.0.0.1:46337/lock";
const ALARM = "focus-refresh";
const STATE_KEY = "focusState";

/**
 * Where this browser keeps the key for its unlocked window.
 *
 * chrome.storage.session, which is cleared when the browser shuts down, and
 * that is the feature rather than a limitation. The grant on the other side
 * is a file that survives anything; this is what ties it to one run of one
 * browser. Lose this and the grant stops matching, so the window is blocked
 * again without anything having to notice the browser restarted.
 */
const UNLOCK_KEY = "focusUnlockKey";

/** What the daemon last said about the unlocked window, for the popup. */
const UNLOCK_SEEN = "focusUnlockSeen";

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
    if (!response.ok) return { state: UNKNOWN, unlock: NOTHING_UNLOCKED };
    // One body, read once, understood by two readers. The unlocked window
    // is not part of the session and is reported even when there is none,
    // so it cannot ride inside the session state.
    const body = await response.text();
    return { state: readSession(body), unlock: readUnlock(body) };
  } catch {
    return { state: UNKNOWN, unlock: NOTHING_UNLOCKED };
  }
}

/**
 * The key this browser minted, and the window it is for.
 *
 * Minted once and kept, rather than per request, so that asking twice is
 * asking about the same window rather than quietly moving the grant.
 */
async function myKey() {
  const stored = await chrome.storage.session.get(UNLOCK_KEY);
  const mine = stored?.[UNLOCK_KEY];
  return mine && typeof mine.nonce === "string" ? mine : null;
}

/**
 * Ask for this window to be let through.
 *
 * Nothing is unblocked by this call. The daemon writes nothing, and the
 * person has to answer a root prompt in the floating timer. All that
 * happens here is that the window is named and the question is asked.
 */
async function askForWindow(windowId) {
  const nonce = crypto.randomUUID().replaceAll("-", "");
  await chrome.storage.session.set({ [UNLOCK_KEY]: { nonce, windowId } });
  const response = await fetch(UNLOCK_URL, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nonce }),
  });
  return response.ok;
}

async function lockAgain() {
  const response = await fetch(LOCK_URL, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  return response.ok;
}

/**
 * The session rules, which are the exemption and nothing else.
 *
 * A second ruleset rather than more rules in the first, because a tabIds
 * condition is only valid in a session rule. It also means the two can only
 * come apart in the safe direction: session rules are cleared on shutdown
 * and on an extension update, so what is lost is the exemption and never
 * the block.
 *
 * The tab ids are read fresh every time rather than tracked, because the
 * set is small, the query is local, and a tracked copy is one more thing
 * that can disagree with the browser.
 */
async function applyUnlock(state, unlock) {
  const mine = await myKey();
  let ids = [];
  if (mine && unlock.nonce && unlock.nonce === mine.nonce) {
    try {
      const tabs = await chrome.tabs.query({ windowId: mine.windowId });
      ids = tabs.map((tab) => tab.id).filter(Number.isInteger);
    } catch {
      // The window was closed. No tabs, so no rule, so it is blocked like
      // any other, which is what closing it should mean.
      ids = [];
    }
  }
  const addRules = unlockRulesFor(state, unlock.nonce, mine?.nonce, ids);
  await chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [UNLOCK_ID],
    addRules,
  });
  // Said on every window's icon, not only the unlocked one. An exemption
  // that lasts until it is taken back has to be visible from wherever you
  // happen to be looking.
  await chrome.action.setBadgeText({ text: addRules.length > 0 ? "ON" : "" });
  await chrome.action.setBadgeBackgroundColor({ color: "#f59e0b" });
  return addRules.length;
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
  const { state, unlock } = await askDaemon();
  const applied = await applyRules(state);
  const exempt = await applyUnlock(state, unlock);
  // Kept where the blocked page and the popup can read it, since neither
  // can ask the daemon itself without the host permission applying to them
  // as well.
  await chrome.storage.session.set({ [STATE_KEY]: state, [UNLOCK_SEEN]: unlock });
  await chrome.alarms.create(ALARM, { when: Date.now() + nextDelayMs(state) });
  console.log(
    `[focus] ${reason}: ${state.kind}` +
      (state.kind === "running" ? ` ${state.phase}` : "") +
      `, ${applied} rules` +
      (exempt > 0 ? ", one window unlocked" : ""),
  );
}

/**
 * Re-apply the exemption without asking the daemon anything.
 *
 * Tabs open and close far more often than the session changes, and the rule
 * names tab ids, so it goes stale on every one of them. This is the cheap
 * half of refresh: no network, one local query.
 */
async function syncUnlock(reason) {
  const stored = await chrome.storage.session.get([STATE_KEY, UNLOCK_SEEN]);
  const state = stored?.[STATE_KEY];
  const unlock = stored?.[UNLOCK_SEEN] ?? NOTHING_UNLOCKED;
  if (!state || !unlock.nonce) return;
  await applyUnlock(state, unlock);
  console.log(`[focus] unlocked window re-checked (${reason})`);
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
// Every one of these also moves the exemption, because the rule that
// carries it names tab ids and Chrome has no condition for a window. The
// two that matter most are the last pair: a tab dragged out of the unlocked
// window has to lose the exemption, and one dragged in has to gain it.
chrome.tabs.onCreated.addListener(() => {
  publishTabs("tab opened");
  syncUnlock("tab opened");
});
chrome.tabs.onRemoved.addListener(() => {
  publishTabs("tab closed");
  syncUnlock("tab closed");
});
chrome.tabs.onUpdated.addListener(() => publishTabs("tab changed"));
chrome.tabs.onMoved.addListener(() => publishTabs("tab moved"));
chrome.tabs.onAttached.addListener(() => syncUnlock("tab moved between windows"));
chrome.tabs.onDetached.addListener(() => syncUnlock("tab taken out of a window"));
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

// The blocked page's "check again" button. Without this listener that button
// sends a message nothing answers, so it looks like it works and does
// nothing, which is worse than not having it.
// The blocked page's "check again" button, and the popup's three. The icon
// opens the popup now, so there is no onClicked to hang the first on: every
// way of asking by hand arrives here.
chrome.runtime.onMessage.addListener((message, _sender, respond) => {
  const type = message?.type;
  if (type === "refresh") {
    refresh("asked by hand").then(() => respond({ ok: true }));
    // Returning true keeps the message channel open for the async respond.
    return true;
  }
  if (type === "ask-unlock") {
    askForWindow(message.windowId)
      .then((ok) => refresh("asked to unlock").then(() => respond({ ok })))
      .catch(() => respond({ ok: false }));
    return true;
  }
  if (type === "lock") {
    lockAgain()
      .then((ok) => refresh("locked again").then(() => respond({ ok })))
      .catch(() => respond({ ok: false }));
    return true;
  }
  return false;
});
