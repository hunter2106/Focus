/**
 * What to tell the daemon about the tabs that are open.
 *
 * Pure, so it can be tested without a browser. The chrome call that produces
 * the raw list and the fetch that sends it are in background.js, which has no
 * decisions in it; everything that counts as a decision is here and in
 * desktop/focus/core/tabs.py, which refuses the same things again on arrival.
 *
 * Refusing twice is on purpose rather than duplication. This end stops a url
 * leaving the browser at all, which is the half that matters for privacy; the
 * daemon end does not trust a sender it cannot see the source of, which is the
 * half that matters for correctness. Neither is sufficient alone, and the two
 * lists of rules are tested against each other nowhere, because they are not
 * the same rule: this one may be stricter and must never be looser.
 */

/** Only pages. Everything else is local to this machine or meaningless off it. */
const ALLOWED = ["http://", "https://"];

/**
 * How many to send. The daemon caps at forty too; this keeps the request
 * small rather than relying on the far end to throw most of it away.
 */
export const MAX_TABS = 40;

/** Matches TITLE_LIMIT in desktop/focus/core/tabs.py. */
export const TITLE_LIMIT = 120;

/**
 * The tabs worth publishing, from whatever chrome.tabs.query returned.
 *
 * Order is the browser's own, which is the order they sit in the window, so
 * the list on the phone reads the way the tab strip does.
 *
 * Incognito windows are excluded by the caller rather than here: the
 * extension is not granted access to them unless the user asks, and a tab
 * from one should never reach another device even if it were.
 */
export function tabsToPublish(raw) {
  const found = [];
  const seen = new Set();
  for (const tab of raw ?? []) {
    const url = String(tab?.url ?? "").trim();
    if (!ALLOWED.some((scheme) => url.toLowerCase().startsWith(scheme))) continue;
    if (seen.has(url)) continue;
    seen.add(url);
    found.push({
      title: String(tab?.title ?? "").replace(/\s+/g, " ").trim().slice(0, TITLE_LIMIT),
      url,
    });
    if (found.length >= MAX_TABS) break;
  }
  return found;
}

/**
 * The url of the tab in front of you, or "".
 *
 * Put through the same gate as the rest, because this is the one the phone
 * may be told to open by itself.
 */
export function activeUrl(raw) {
  const tab = (raw ?? []).find((candidate) => candidate?.active === true);
  const url = String(tab?.url ?? "").trim();
  return ALLOWED.some((scheme) => url.toLowerCase().startsWith(scheme)) ? url : "";
}

/**
 * Whether a new list is worth sending, given what was sent last.
 *
 * The extension hears about every tab event, and a page that updates its own
 * title fires one every few seconds. Sending each of those would be a request
 * a second for no new information; this is what makes publishing event driven
 * rather than a poll, without making it a flood.
 *
 * Compared on the urls and titles rather than on object identity, because the
 * objects are rebuilt on every query and would never match.
 */
export function worthSending(next, previous, nextActive = "", previousActive = "") {
  if (previous === null || previous === undefined) return true;
  // Switching tabs changes nothing about the list and is the whole of what
  // mirroring follows, so it has to count as worth sending on its own.
  if (nextActive !== previousActive) return true;
  if (next.length !== previous.length) return true;
  return next.some(
    (tab, index) =>
      tab.url !== previous[index]?.url || tab.title !== previous[index]?.title,
  );
}
