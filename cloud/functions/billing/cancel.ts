// Stopping a subscription, as values.
//
// Razorpay publishes no hosted page a customer can be sent to, so this
// is ours to run. Its docs show one way to stop a subscription:
//
//   POST /v1/subscriptions/:id/cancel
//   { "cancel_at_cycle_end": true }
//
//   "true: Cancel the subscription at the end of the current billing
//    cycle." / "false (default): Cancel the subscription immediately."
//
// and one warning worth repeating: "Once cancelled, you cannot renew or
// reactivate it."
//
// Everything below takes values and returns values. Nothing here opens a
// socket or reads a clock it was not handed.

import { RAZORPAY_API } from "./checkout.ts";

/**
 * Always at the end of the cycle, never immediately.
 *
 * Somebody who cancels on day two of a month they have paid for keeps
 * the other twenty-nine. Cancelling immediately would take back time
 * that was already bought and charge nothing back for it, which is
 * theft with extra steps, and the database already agrees: a cancelled
 * row stays entitled until current_period_end.
 *
 * A refund is a different request and a different decision. This is
 * only about not selling the next month.
 */
export const AT_CYCLE_END = true;

export function cancelUrl(subscription: string): string {
  return `${RAZORPAY_API}/subscriptions/${encodeURIComponent(subscription)}/cancel`;
}

export function cancelBody(): Record<string, unknown> {
  return { cancel_at_cycle_end: AT_CYCLE_END };
}

/** What the subscriptions row says, as far as cancelling cares. */
export interface Holding {
  status?: string | null;
  provider_subscription?: string | null;
  cancel_at_period_end?: boolean | null;
}

export type Stopping =
  | { what: "ask"; subscription: string }
  | { what: "refused"; why: string };

/** Statuses there is nothing left to stop. */
export const ALREADY_OVER = ["cancelled", "expired", "none"];

/**
 * Whether there is anything to cancel, and what.
 *
 * Checked here rather than left to the processor, because "Subscription
 * is not cancellable in cancelled status" is a sentence about an API
 * and not about somebody's account.
 */
export function mayStop(holding: Holding | null): Stopping {
  if (!holding || !holding.status) {
    return { what: "refused", why: "there is no subscription to cancel" };
  }
  if (ALREADY_OVER.includes(holding.status)) {
    return { what: "refused", why: "this subscription has already ended" };
  }
  if (holding.cancel_at_period_end) {
    // Not an error. Saying it is already stopping is the truth and
    // reads better than the processor refusing a second cancel.
    return { what: "refused", why: "this subscription is already set to stop" };
  }
  if (!holding.provider_subscription) {
    // A row with a status but no processor id is one somebody put there
    // by hand. Better said plainly than turned into a request for
    // /subscriptions/null/cancel.
    return {
      what: "refused",
      why: "this subscription has no processor record, so it cannot be cancelled here",
    };
  }
  return { what: "ask", subscription: holding.provider_subscription };
}

export type Stopped =
  | { what: "stopped"; endsAtPeriodEnd: boolean }
  | { what: "refused"; why: string };

/** What to make of the processor's answer. */
export function readStop(status: number, said: any): Stopped {
  if (status < 200 || status >= 300) {
    const why = said?.error?.description
      ?? `the processor would not cancel this (${status})`;
    return { what: "refused", why: String(why) };
  }
  // Cancelled at cycle end, Razorpay keeps status "active" and raises
  // the flag; cancelled now, the status itself changes. Either is a
  // stop, and the flag is what the screen needs to say which.
  return {
    what: "stopped",
    endsAtPeriodEnd: Boolean(said?.cancel_at_cycle_end)
      || said?.status === "active",
  };
}
