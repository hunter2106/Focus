// Starting a subscription, as values.
//
// Same split as decide.ts and for the same reason: the shell needs a
// network and a secret, and none of the decisions below do. Getting
// this wrong does not throw, it sells somebody the wrong thing or sells
// it to them twice.
//
// Razorpay's own rules, from its API docs, which shape most of this:
//
//   - Authentication is HTTP Basic over key_id:key_secret.
//   - POST /v1/subscriptions needs plan_id and total_count.
//   - Fields it does not document are REJECTED: "...is/are not required
//     and should not be sent." So the body is built from a fixed list,
//     never spread from a caller's object.
//   - notes takes at most 15 key-value pairs and comes back on every
//     subscription webhook, which is how a payment finds its account.
//   - The response carries short_url, "URL that can be used to make the
//     authorisation payment".

/** Where Razorpay lives. */
export const RAZORPAY_API = "https://api.razorpay.com/v1";

/**
 * How many billing cycles to ask for.
 *
 * Razorpay has no open ended subscription: total_count is required and
 * is a number of cycles. Its docs disagree with themselves about the
 * ceiling, the API reference saying a hundred years and the integration
 * guide saying ten, so this takes the smaller of the two and asks for
 * ten years. Nobody is going to notice the difference between ten years
 * and forever, and a subscription that is refused at creation because
 * the count was too large is a sale that does not happen.
 */
export const YEARS = 10;

export function cyclesFor(period: string): number {
  return period === "year" ? YEARS : YEARS * 12;
}

export interface Wanted {
  providerPlanId: string;
  period: string;
  owner: string;
}

/**
 * The body for POST /v1/subscriptions.
 *
 * Built field by field from a fixed list. Spreading a caller's object
 * in here would be rejected by Razorpay the moment anything extra rode
 * along, and the error would arrive at the worst possible moment: when
 * somebody is trying to pay.
 */
export function subscriptionBody(wanted: Wanted): Record<string, unknown> {
  return {
    plan_id: wanted.providerPlanId,
    total_count: cyclesFor(wanted.period),
    // The account id, carried by the only field that comes back on
    // every webhook. Matching a payment to an account by email breaks
    // the moment somebody pays with a different address from the one
    // they signed in with, which is common, and which they will not
    // think to mention when they write in asking where it went.
    notes: { owner: wanted.owner },
    // Razorpay sends the mandate and receipt emails. Doing it ourselves
    // would mean a second set of templates and a second thing to get
    // wrong about a payment.
    customer_notify: 1,
  };
}

/** The Basic header Razorpay wants, which it is strict about. */
export function basicAuth(keyId: string, keySecret: string): string {
  return "Basic " + btoa(`${keyId}:${keySecret}`);
}

export type Started =
  | { what: "go"; url: string; subscription: string }
  | { what: "refused"; why: string };

/**
 * What to make of Razorpay's answer.
 *
 * short_url is the thing the customer is sent to. Without one there is
 * nowhere to send them, and saying so beats redirecting to undefined.
 */
export function readStart(status: number, said: any): Started {
  if (status < 200 || status >= 300) {
    // Razorpay puts a readable sentence in error.description. Passing
    // it on beats a status code: "The amount must be at least INR 1.00"
    // tells somebody what to do and "400" does not.
    const why = said?.error?.description ?? `the processor refused this (${status})`;
    return { what: "refused", why: String(why) };
  }
  const url = said?.short_url;
  if (!url || typeof url !== "string") {
    return { what: "refused", why: "the processor did not send a payment link" };
  }
  return { what: "go", url, subscription: String(said?.id ?? "") };
}

/**
 * Whether somebody should be sent to checkout at all.
 *
 * Selling a second subscription to somebody who already has one is the
 * kind of mistake that is noticed on a bank statement rather than in a
 * log, so it is refused here rather than left to the processor.
 */
export function mayStart(entitled: boolean): Started | null {
  if (entitled) {
    return { what: "refused", why: "this account already has a subscription" };
  }
  return null;
}
