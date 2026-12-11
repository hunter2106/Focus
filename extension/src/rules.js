/**
 * Turning a session into blocking rules, as a pure function.
 *
 * Chrome's declarativeNetRequest is the right tool for this rather than
 * watching navigations and redirecting them: the rules are enforced in the
 * network stack, so there is no window in which a blocked page has already
 * started loading, and nothing to race.
 *
 * It is also the whole of the interesting logic, which is why it lives here
 * with tests rather than inside a service worker. What goes wrong with an
 * allowlist is never the plumbing, it is the edges: a domain entry that also
 * matches an attacker's lookalike, an extension that blocks its own polling,
 * or a rule set that keeps blocking after the focus phase has ended.
 */

/** Only main frame navigations are blocked, never sub-resources. */
export const RESOURCE_TYPES = ["main_frame"];

/**
 * Rule ids are fixed ranges so a rebuild can replace exactly its own rules.
 * Chrome requires ids to be unique and positive, and removing by id is the
 * only way to replace a dynamic rule set without clearing somebody else's.
 */
export const CATCH_ALL_ID = 1;
export const LOCAL_ALLOW_ID = 2;
export const FIRST_SITE_ID = 100;

/**
 * The unlocked window's rule, which lives in the session ruleset and not
 * beside the others.
 *
 * It has to: a tabIds condition is only valid in a session rule. That turns
 * out to be the right place for it anyway. Session rules are cleared when
 * the browser shuts down and when the extension updates, so if the two sets
 * ever come apart it is the exemption that is lost and never the block. The
 * catch all stays in the dynamic set for exactly that reason, and swapping
 * them would make a browser restart a hole.
 */
export const UNLOCK_ID = 1;

/** Priorities: a higher number wins, so allow rules must outrank the block. */
export const BLOCK_PRIORITY = 1;
export const ALLOW_PRIORITY = 10;
export const UNLOCK_PRIORITY = 50;
export const LOCAL_PRIORITY = 100;

export const BLOCKED_PAGE = "/blocked.html";

/**
 * Hosts the extension must never block, whatever the allowlist says.
 *
 * Its own requests are subject to its own rules, so without this the catch
 * all would block the polling that tells it the session is over, and the
 * block would then outlive the focus phase with no way to notice.
 *
 * claude.ai is here for a different reason: it is where the work happens, so
 * blocking it is blocking the day. A task still names the one conversation it
 * is worked in, and that is not a contradiction: naming the conversation is
 * how the time is attributed to a task, and this is about what is reachable.
 * The two questions came apart the moment most of the work moved into one
 * site, and keeping one answer for both meant unlocking the workbench several
 * times an hour.
 */
export const ALWAYS_ALLOWED_DOMAINS = ["localhost", "127.0.0.1", "[::1]", "claude.ai"];

/**
 * The rules for a given moment.
 *
 * An empty array means block nothing, which is the right answer for a break,
 * for no session, and for a session this build cannot make sense of. Failing
 * open is deliberate: a blocker stuck on is worse than one stuck off, because
 * the person it traps cannot work and cannot easily discover why.
 */
export function rulesFor(state) {
  if (!state || state.phase !== "focus") return [];

  const rules = [
    {
      id: LOCAL_ALLOW_ID,
      priority: LOCAL_PRIORITY,
      action: { type: "allow" },
      condition: { requestDomains: ALWAYS_ALLOWED_DOMAINS, resourceTypes: RESOURCE_TYPES },
    },
  ];

  const domains = cleanList(state.domains).map(bareDomain).filter(Boolean);
  if (domains.length > 0) {
    rules.push({
      id: FIRST_SITE_ID,
      priority: ALLOW_PRIORITY,
      action: { type: "allow" },
      // requestDomains matches the domain and its subdomains, and nothing
      // else. It is a host match rather than a string one, so an entry for
      // leetcode.com cannot be satisfied by leetcode.com.attacker.net, which
      // is the oldest hole in this kind of list.
      condition: { requestDomains: domains, resourceTypes: RESOURCE_TYPES },
    });
  }

  cleanList(state.urls).forEach((url, index) => {
    const filter = urlFilterFor(url);
    if (!filter) return;
    rules.push({
      id: FIRST_SITE_ID + 1 + index,
      priority: ALLOW_PRIORITY,
      action: { type: "allow" },
      condition: { urlFilter: filter, resourceTypes: RESOURCE_TYPES },
    });
  });

  rules.push({
    id: CATCH_ALL_ID,
    priority: BLOCK_PRIORITY,
    action: { type: "redirect", redirect: { extensionPath: BLOCKED_PAGE } },
    condition: { urlFilter: "*", resourceTypes: RESOURCE_TYPES },
  });

  return rules;
}

/**
 * The session rules for an unlocked window, which is none or exactly one.
 *
 * Four ways of not having one, and each is a real case rather than defensive
 * tidiness:
 *
 *   nothing is blocked         no session, or a break. The dynamic rules are
 *                              empty too, so an allow rule would be an
 *                              exemption from nothing.
 *   no grant                   the ordinary state.
 *   a grant for another key    this browser restarted, so the key it minted
 *                              is gone and the grant on disk names a window
 *                              that no longer exists. Blocked again, which
 *                              is the direction this is meant to fail in.
 *   no tabs                    the window was closed. Chrome rejects an
 *                              empty tabIds outright, so this one would be
 *                              an exception rather than a wrong rule.
 */
export function unlockRulesFor(state, grantNonce, myNonce, tabIds) {
  if (!state || state.phase !== "focus") return [];
  const granted = String(grantNonce ?? "");
  const mine = String(myNonce ?? "");
  if (!granted || !mine || granted !== mine) return [];
  const ids = (Array.isArray(tabIds) ? tabIds : []).filter(Number.isInteger);
  if (ids.length === 0) return [];
  return [
    {
      id: UNLOCK_ID,
      priority: UNLOCK_PRIORITY,
      action: { type: "allow" },
      condition: { tabIds: ids, resourceTypes: RESOURCE_TYPES },
    },
  ];
}

/** Every id this extension may own, so a rebuild can clear exactly its own. */
export function ownedRuleIds(count = 200) {
  const ids = [CATCH_ALL_ID, LOCAL_ALLOW_ID];
  for (let i = 0; i < count; i += 1) ids.push(FIRST_SITE_ID + i);
  return ids;
}

function cleanList(value) {
  if (!Array.isArray(value)) return [];
  return value.map((entry) => String(entry ?? "").trim()).filter((entry) => entry.length > 0);
}

/**
 * The bare host of a domain entry.
 *
 * Accepts what a person pastes: a scheme, a www, a trailing path. The leading
 * www is dropped because an entry for www.leetcode.com means the site, and
 * keeping it would exclude the bare host it redirects from. Mirrors
 * _domain_key in desktop/focus/core/allowlist.py.
 */
export function bareDomain(entry) {
  let text = String(entry ?? "").trim().toLowerCase();
  if (text.includes("//")) text = text.split("//")[1] ?? "";
  text = text.split("/")[0];
  if (text.includes("@")) text = text.split("@").pop();
  if (text.startsWith("[")) {
    const closing = text.indexOf("]");
    return closing > 1 ? text.slice(0, closing + 1) : "";
  }
  text = text.split(":")[0].replace(/\.+$/, "");
  if (text.startsWith("www.")) text = text.slice(4);
  return text;
}

/**
 * A urlFilter matching one page.
 *
 * Anchored at the start with ||, which in Chrome's syntax means "this host or
 * any subdomain", then the exact path. The scheme is dropped so http and
 * https are the same page, matching what the desktop does.
 */
export function urlFilterFor(url) {
  const text = String(url ?? "").trim();
  if (!text) return "";
  const withoutScheme = text.includes("//") ? text.split("//").slice(1).join("//") : text;
  const trimmed = withoutScheme.replace(/^www\./i, "");
  if (!trimmed || trimmed.startsWith("/")) return "";
  return `||${trimmed}`;
}
