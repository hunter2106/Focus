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

const db = createClient(
  Deno.env.get("SUPABASE_URL")!,
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
  { auth: { persistSession: false } },
);

const MAX_BODY = 128 * 1024;

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

const READERS: Record<string, typeof readRazorpay> = {
  razorpay: readRazorpay,
};

Deno.serve(async (request) => {
  const url = new URL(request.url);
  const route = url.pathname.replace(/^\/billing/, "").replace(/\/+$/, "") || "/";

  if (route === "/health") return json(200, { ok: true });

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
