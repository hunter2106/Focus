// Everything the billing webhook decides, as values.
//
// Split out of index.ts deliberately. The server shell needs Deno, a
// network and a database to say anything at all; none of the decisions
// below need any of them, and these are the decisions that lose
// somebody money or access when they are wrong. They take values and
// return values, and decide.test.mjs runs them in a second.
//
// Nothing here opens a socket, reads a clock it was not handed, or
// touches a database.

import STATES from "./states.json" with { type: "json" };

export const DAY_MS = 86_400_000;

/**
 * Constant time compare.
 *
 * A fast exit on the first wrong byte leaks the signature one byte at a
 * time to anybody willing to measure, which is a real attack on a
 * webhook endpoint because the attacker controls how often they ask.
 */
export function same(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let different = 0;
  for (let i = 0; i < a.length; i++) different |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return different === 0;
}

/** HMAC-SHA256 of the raw body, hex, which is what Razorpay signs. */
export async function signatureOf(secret: string, raw: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const signed = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(raw));
  return [...new Uint8Array(signed)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function signatureIsGood(
  secret: string, raw: string, offered: string | null,
): Promise<boolean> {
  if (!offered) return false;
  return same(offered.toLowerCase(), await signatureOf(secret, raw));
}

/** A provider's event, in our words. */
export interface Seen {
  eventId: string;
  kind: string;
  occurredAtMs: number;
  owner: string | null;
  status: string;
  periodEndMs: number | null;
  grace: boolean;
  customer: string | null;
  subscription: string | null;
  /**
   * Cancelled, but still running to the end of what was paid for.
   *
   * Razorpay keeps the status at "active" in this case and raises a
   * flag, so a reader that only looks at the status sees a healthy
   * subscription and tells somebody they renew on the day they stop.
   */
  endsAtPeriodEnd: boolean;
}

export interface Unreadable { error: string; }

/** Razorpay's vocabulary, read from the shared table rather than typed here. */
export function readRazorpay(
  header: (name: string) => string | null, body: any, nowMs: number,
): Seen | Unreadable {
  const map = (STATES as any).providers.razorpay;

  // The id is in a header, not the body. Razorpay's own note: "You can
  // identify the duplicate webhooks using the x-razorpay-event-id
  // header." Looking for it in the payload finds nothing and would make
  // every delivery look new.
  const eventId = header(map.event_id_header);
  if (!eventId) return { error: `no ${map.event_id_header} header` };

  const subscription = body?.payload?.subscription?.entity;
  if (!subscription) return { error: "no subscription in the payload" };

  const known = map.states[subscription.status];
  if (!known) {
    // Refused rather than guessed at. Guessing either locks out
    // somebody who is paying or lets through somebody who is not, and
    // an alert is better than either.
    return { error: `unmapped subscription state: ${subscription.status}` };
  }

  const seconds = (value: unknown) =>
    typeof value === "number" && value > 0 ? value * 1000 : null;

  return {
    eventId,
    kind: String(body.event ?? "unknown"),
    // The processor's clock. Ours would make arrival order the order,
    // which is the thing being defended against.
    occurredAtMs: seconds(body[map.occurred_at_field]) ?? nowMs,
    owner: subscription?.notes?.owner ?? null,
    status: known.ours,
    periodEndMs: seconds(subscription[map.period_end_field]),
    grace: known.grace === true,
    customer: subscription.customer_id ?? null,
    subscription: subscription.id ?? null,
    // Razorpay sends 1 and 0 here, not true and false.
    endsAtPeriodEnd: Boolean(subscription[map.cancel_at_cycle_end_field]),
  };
}

/** What the subscriptions row looks like now, as far as this cares. */
export interface Current {
  last_event_at?: string | null;
  grace_until?: string | null;
}

export type Decision =
  | { what: "stale" }
  | { what: "no-owner" }
  | { what: "apply"; row: Record<string, unknown> };

/**
 * What to do with an event, given what the row already says.
 *
 * The two rules worth stating:
 *
 * An older event never overwrites a newer one. Razorpay: "you may not
 * always receive the webhooks in the order". A retry of Tuesday's
 * "payment failed" arriving after Wednesday's "payment succeeded" would
 * otherwise cancel somebody who is paid up.
 *
 * Grace is set once, on the first failure, and never extended. Extended
 * on each retry, a card that fails forever would buy access forever,
 * which is the whole point of having a limit.
 */
export function decide(current: Current | null, seen: Seen, nowMs: number): Decision {
  if (!seen.owner) return { what: "no-owner" };

  if (current?.last_event_at) {
    const applied = Date.parse(current.last_event_at);
    if (Number.isFinite(applied) && applied > seen.occurredAtMs) return { what: "stale" };
  }

  const graceDays = (STATES as any).grace_days;
  let graceUntil: string | null = null;
  if (seen.status === "past_due") {
    graceUntil = current?.grace_until
      ?? (seen.grace ? new Date(nowMs + graceDays * DAY_MS).toISOString() : null);
  }

  return {
    what: "apply",
    row: {
      owner: seen.owner,
      status: seen.status,
      provider_customer: seen.customer,
      provider_subscription: seen.subscription,
      current_period_end: seen.periodEndMs === null
        ? null : new Date(seen.periodEndMs).toISOString(),
      // Exactly what the name says: this subscription will not renew.
      //
      // Paused is deliberately NOT in here, though it was. A pause can
      // be resumed, so a paused subscription has not stopped renewing,
      // and it can still be cancelled. Treating the two as one thing
      // made the screens offer to cancel a pause and then refuse it.
      // What a paused subscription has already paid for is kept by
      // is_entitled(), which handles paused on its own.
      cancel_at_period_end: seen.status === "cancelled" || seen.endsAtPeriodEnd,
      grace_until: graceUntil,
      last_event_at: new Date(seen.occurredAtMs).toISOString(),
    },
  };
}
