// The billing webhook: the shell around decide.ts.
//
// Everything this file does needs Deno, a network or a database. Every
// decision it makes is in decide.ts, which needs none of them and is
// tested in decide.test.mjs. The split is not tidiness: the decisions
// here are the ones that lose somebody money or access when they are
// wrong, and they should not only be reachable by posting a signed
// payload at a deployed function.
//
// The order below is the whole security of the thing, and it is the
// order for a reason:
//
//   1. The signature, over the RAW body. Parsing first and verifying
//      the re-serialised object verifies something the processor never
//      sent, because JSON.stringify does not reproduce byte for byte.
//   2. The event id, as a primary key insert. Not select-then-decide:
//      two deliveries of one payment arriving together is exactly when
//      that window gets hit.
//   3. The processor's own timestamp against the last one applied.
//
// 200 goes back as soon as the event is recorded. A processor that does
// not hear 200 retries, and a slow receiver turns one event into a pile.
import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

import STATES from "./states.json" with { type: "json" };
import { decide, readRazorpay, signatureIsGood } from "./decide.ts";
import {
  RAZORPAY_API, basicAuth, mayStart, readStart, subscriptionBody,
} from "./checkout.ts";
import { cancelBody, cancelUrl, mayStop, readStop } from "./cancel.ts";

const db = createClient(
  Deno.env.get("SUPABASE_URL")!,
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
  { auth: { persistSession: false } },
);

const MAX_BODY = 128 * 1024;

/**
 * Who may call this from a browser.
 *
 * A list rather than "*", even though no cookie is involved and "*"
 * would work. The checkout route starts a subscription on somebody's
 * account; the set of pages that should be able to ask for that is
 * small and known, and writing it down costs one line.
 *
 * The webhook needs none of this: processors are not browsers and
 * send no preflight.
 */
const ORIGINS = (Deno.env.get("BILLING_ORIGINS")
  ?? "https://hunter2106.github.io,http://localhost:8731")
  .split(",").map((one) => one.trim()).filter(Boolean);

function corsFor(request: Request): Record<string, string> {
  const asked = request.headers.get("origin");
  if (!asked || !ORIGINS.includes(asked)) return {};
  return {
    "access-control-allow-origin": asked,
    "access-control-allow-headers": "authorization, content-type, apikey",
    "access-control-allow-methods": "POST, OPTIONS",
    "access-control-max-age": "86400",
    // Caches must not hand one origin's reply to another.
    "vary": "Origin",
  };
}

let cors: Record<string, string> = {};

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...cors },
  });

const READERS: Record<string, typeof readRazorpay> = {
  razorpay: readRazorpay,
};

/** Which processor is taking money today. */
const PROVIDER = Deno.env.get("BILLING_PROVIDER") ?? "razorpay";

/**
 * Start a subscription and hand back a link to pay.
 *
 * This route, unlike the webhook, is called by a signed in person, so
 * it verifies their token and works out the owner itself. The account
 * id is never taken from the request body: a caller who could name the
 * owner could buy a subscription for somebody else, or worse, attach
 * their own payment to another account.
 */
async function checkout(request: Request): Promise<Response> {
  const offered = request.headers.get("authorization") ?? "";
  if (!offered.toLowerCase().startsWith("bearer ")) {
    return json(401, { error: "sign in first" });
  }
  const { data: who, error: badToken } = await db.auth.getUser(offered.slice(7));
  if (badToken || !who.user) return json(401, { error: "sign in first" });
  const owner = who.user.id;

  let asked: { plan?: string };
  try {
    asked = await request.json();
  } catch {
    return json(400, { error: "body is not json" });
  }
  const planCode = String(asked.plan ?? "");
  if (!planCode) return json(400, { error: "which plan?" });

  const keyId = Deno.env.get("RAZORPAY_KEY_ID");
  const keySecret = Deno.env.get("RAZORPAY_KEY_SECRET");
  if (!keyId || !keySecret) {
    // Said plainly rather than failing somewhere further in. Nobody
    // should be sent towards a payment page that cannot exist.
    return json(503, { error: "no payment processor is wired up yet" });
  }

  // Already paying? Then this is a second subscription, and that is
  // noticed on a bank statement rather than in a log.
  const { data: entitled } = await db.rpc("entitled", { for_owner: owner });
  const refused = mayStart(entitled === true);
  if (refused) return json(409, { error: refused.why });

  const { data: plan } = await db
    .from("plans")
    .select("code, period, active")
    .eq("code", planCode)
    .eq("active", true)
    .maybeSingle();
  if (!plan) return json(404, { error: "no such plan" });

  const { data: mapped } = await db
    .from("plan_providers")
    .select("provider_plan_id")
    .eq("plan_code", planCode)
    .eq("provider", PROVIDER)
    .maybeSingle();
  if (!mapped) {
    return json(503, { error: "that plan is not set up with the processor yet" });
  }

  let answer: Response;
  try {
    answer = await fetch(`${RAZORPAY_API}/subscriptions`, {
      method: "POST",
      headers: {
        "authorization": basicAuth(keyId, keySecret),
        "content-type": "application/json",
      },
      body: JSON.stringify(subscriptionBody({
        providerPlanId: mapped.provider_plan_id,
        period: plan.period,
        owner,
      })),
    });
  } catch {
    return json(502, { error: "could not reach the payment processor" });
  }

  const said = await answer.json().catch(() => null);
  const started = readStart(answer.status, said);
  if (started.what === "refused") return json(502, { error: started.why });

  return json(200, { url: started.url });
}

/**
 * Stop a subscription at the end of what was paid for.
 *
 * Razorpay publishes no page a customer can be sent to, so the app's
 * "Manage" button lands here instead. Same rule as checkout: the
 * account comes from the token, never from the body, or one person
 * could cancel another's subscription by naming it.
 */
async function cancel(request: Request): Promise<Response> {
  const offered = request.headers.get("authorization") ?? "";
  if (!offered.toLowerCase().startsWith("bearer ")) {
    return json(401, { error: "sign in first" });
  }
  const { data: who, error: badToken } = await db.auth.getUser(offered.slice(7));
  if (badToken || !who.user) return json(401, { error: "sign in first" });
  const owner = who.user.id;

  const keyId = Deno.env.get("RAZORPAY_KEY_ID");
  const keySecret = Deno.env.get("RAZORPAY_KEY_SECRET");
  if (!keyId || !keySecret) {
    return json(503, { error: "no payment processor is wired up yet" });
  }

  // The row is found by the owner from the token. The subscription id
  // is read out of it, never accepted from the caller.
  const { data: holding } = await db
    .from("subscriptions")
    .select("status, provider_subscription, cancel_at_period_end")
    .eq("owner", owner)
    .maybeSingle();

  const stopping = mayStop(holding);
  if (stopping.what === "refused") return json(409, { error: stopping.why });

  let answer: Response;
  try {
    answer = await fetch(cancelUrl(stopping.subscription), {
      method: "POST",
      headers: {
        "authorization": basicAuth(keyId, keySecret),
        "content-type": "application/json",
      },
      body: JSON.stringify(cancelBody()),
    });
  } catch {
    return json(502, { error: "could not reach the payment processor" });
  }

  const said = await answer.json().catch(() => null);
  const stopped = readStop(answer.status, said);
  if (stopped.what === "refused") return json(502, { error: stopped.why });

  // The webhook will write the row, and it is the only thing that
  // does: two writers for one fact is how they come to disagree. But
  // the processor's event and this reply are two journeys and this one
  // usually wins, so the screen is told what to expect rather than
  // left to poll a row that still says "renews".
  return json(200, { ok: true, endsAtPeriodEnd: stopped.endsAtPeriodEnd });
}

Deno.serve(async (request) => {
  const url = new URL(request.url);
  const route = url.pathname.replace(/^\/billing/, "").replace(/\/+$/, "") || "/";

  cors = corsFor(request);
  // The preflight. Without it the browser never sends the real
  // request, and the page reports that it could not reach the payment
  // service, which is true and tells nobody why.
  if (request.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: cors });
  }

  if (route === "/health") return json(200, { ok: true });

  if (route === "/checkout" && request.method === "POST") return await checkout(request);
  if (route === "/cancel" && request.method === "POST") return await cancel(request);

  const match = route.match(/^\/webhook\/([a-z0-9_-]+)$/);
  if (!match || request.method !== "POST") return json(404, { error: "no such route" });

  const provider = match[1];
  const reader = READERS[provider];
  const known = (STATES as any).providers[provider];
  if (!reader || !known) return json(404, { error: "unknown provider" });

  const secret = Deno.env.get(`BILLING_SECRET_${provider.toUpperCase()}`);
  if (!secret) {
    // Refused rather than waved through. A receiver with no secret
    // configured that accepts anyway is an open door to the one table
    // that decides who has paid.
    return json(503, { error: "this provider is not configured here" });
  }

  // Raw, and read exactly once.
  const raw = await request.text();
  if (raw.length > MAX_BODY) return json(413, { error: "body too large" });

  const offered = request.headers.get(known.signature_header);
  if (!await signatureIsGood(secret, raw, offered)) {
    return json(401, { error: "bad signature" });
  }

  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return json(400, { error: "body is not json" });
  }

  const now = Date.now();
  const seen = reader((name) => request.headers.get(name), body, now);
  if ("error" in seen) return json(422, { error: seen.error });

  // The idempotency check, as an insert. If this row exists the event
  // has been handled, and 200 is the right answer: the processor must
  // stop retrying something that is done.
  const { error: already } = await db.from("billing_events").insert({
    provider,
    event_id: seen.eventId,
    kind: seen.kind,
    occurred_at: new Date(seen.occurredAtMs).toISOString(),
    owner: seen.owner,
    payload: body,
  });
  if (already) {
    if ((already as { code?: string }).code === "23505") {
      return json(200, { ok: true, repeat: true });
    }
    return json(500, { error: already.message });
  }

  const { data: current } = await db
    .from("subscriptions")
    .select("last_event_at, grace_until")
    .eq("owner", seen.owner ?? "")
    .maybeSingle();

  const verdict = decide(current, seen, now);
  if (verdict.what === "no-owner") {
    // Recorded above so it can be looked at, but there is nobody to
    // apply it to. This is what a subscription created without the
    // account id in its notes looks like, and it is worth finding.
    return json(202, { ok: true, note: "no owner on this subscription" });
  }
  if (verdict.what === "stale") return json(200, { ok: true, stale: true });

  const { error: failed } = await db
    .from("subscriptions")
    .upsert({ ...verdict.row, provider, updated_at: new Date().toISOString() },
            { onConflict: "owner" });

  if (failed) return json(500, { error: failed.message });
  return json(200, { ok: true });
});
