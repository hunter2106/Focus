// The rendezvous: the fourth rung of Endpoints.kt, and the only one that
// leaves the building.
//
// It carries calls, not sessions. The phone already speaks one HTTP API to
// the PC, so rather than inventing a second protocol for the case where they
// are not on the same network, this holds a request until the PC picks it up
// and holds the reply until the phone collects it. The rung is the same API
// over a longer path, which is why none of the deciding lives here: this file
// moves bytes and checks one secret, and core/api.py still answers.
//
// Everything in is authenticated by the pairing token the two devices already
// share. The token is never stored; its SHA-256 is the name of the pairing.
// Holding that hash buys nothing, because every route hashes what it was
// given and compares, so only the token itself opens anything.
//
// It does its own authentication, which is why verify_jwt is off: the
// publishable key is in both apps and proves nothing about who is calling.
import "jsr:@supabase/functions-js/edge-runtime.d.ts";
import { createClient } from "jsr:@supabase/supabase-js@2";

const db = createClient(
  Deno.env.get("SUPABASE_URL")!,
  Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!,
  { auth: { persistSession: false } },
);

/** The same 64 KB the PC's own server accepts, refused here instead of there. */
const MAX_BODY = 64 * 1024;
/** How long the phone will hold on for the PC to answer. */
const CALL_WAIT_MS = 15_000;
/** How long the PC holds the line open with nothing to do. Also the heartbeat
 *  that keeps a free project from pausing, so it is well under a day. */
const POLL_WAIT_MS = 25_000;
const STEP_MS = 400;

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

/** The name of a pairing: the token's SHA-256, hex, and never the token. */
async function pairOf(token: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

const sleep = (ms: number) => new Promise((done) => setTimeout(done, ms));

Deno.serve(async (request) => {
  const url = new URL(request.url);
  // The function is mounted at /relay, so the route is whatever follows it.
  const route = url.pathname.replace(/^\/relay/, "").replace(/\/+$/, "") || "/";

  // One secret, checked the same way on every route. A token too short to be
  // one of ours is refused before anything is hashed or looked up.
  const token = request.headers.get("x-focus-token") ?? "";
  if (token.length < 16 || token.length > 512) {
    return json(401, { error: "no pairing token" });
  }
  const pair = await pairOf(token);

  // The PC saying it is here. This is the only route that may create a
  // pairing, and it can because it has just proved it holds the token.
  if (route === "/register" && request.method === "POST") {
    const { error } = await db.from("pairs")
      .upsert({ pair, seen_at: new Date().toISOString() }, { onConflict: "pair" });
    if (error) return json(500, { error: error.message });
    await db.rpc("prune_calls");
    return json(200, { ok: true });
  }

  // Every other route needs the pairing to exist, which means the PC has
  // been here. A phone that gets this has a token the PC has never used.
  const { data: known } = await db.from("pairs").select("pair").eq("pair", pair).maybeSingle();
  if (!known) return json(404, { error: "no PC has registered this pairing" });

  // The phone making a call, and waiting for the PC to answer it.
  if (route === "/call" && request.method === "POST") {
    let asked: { method?: string; path?: string; body?: string };
    try {
      asked = await request.json();
    } catch {
      return json(400, { error: "body is not json" });
    }
    const method = (asked.method ?? "GET").toUpperCase();
    const path = asked.path ?? "";
    const body = asked.body ?? null;
    if (!["GET", "POST", "PUT", "DELETE"].includes(method)) {
      return json(400, { error: "method not allowed through the relay" });
    }
    if (!path.startsWith("/") || path.length > 256) {
      return json(400, { error: "path is not one of the PC's" });
    }
    if (body !== null && body.length > MAX_BODY) return json(413, { error: "body too large" });

    const { data: made, error } = await db.from("calls")
      .insert({ pair, method, path, body }).select("id").single();
    if (error) return json(500, { error: error.message });

    // Held open rather than returning a ticket, so the phone's client is the
    // same client it uses on wifi: one request, one reply, one timeout.
    const until = Date.now() + CALL_WAIT_MS;
    while (Date.now() < until) {
      await sleep(STEP_MS);
      const { data: done } = await db.from("calls")
        .select("reply_status, reply_body").eq("id", made.id)
        .not("answered_at", "is", null).maybeSingle();
      if (done) return json(200, { status: done.reply_status, body: done.reply_body });
    }
    // The PC is registered but not listening. Said plainly, because it is a
    // different problem from no network and wants a different answer.
    return json(504, { error: "your PC did not answer" });
  }

  // The PC asking for the next call, and holding the line until there is one.
  if (route === "/poll" && request.method === "GET") {
    await db.from("pairs").update({ seen_at: new Date().toISOString() }).eq("pair", pair);
    const until = Date.now() + POLL_WAIT_MS;
    for (;;) {
      const { data: waiting } = await db.from("calls")
        .select("id, method, path, body").eq("pair", pair)
        .is("claimed_at", null).order("id", { ascending: true }).limit(1).maybeSingle();
      if (waiting) {
        // Claimed with the same condition it was found by, so two PCs on one
        // pairing cannot both answer the same call: the second update
        // matches nothing and it looks for another.
        const { data: mine } = await db.from("calls")
          .update({ claimed_at: new Date().toISOString() })
          .eq("id", waiting.id).is("claimed_at", null).select("id").maybeSingle();
        if (mine) return json(200, waiting);
        continue;
      }
      if (Date.now() >= until) return new Response(null, { status: 204 });
      await sleep(STEP_MS);
    }
  }

  // The PC answering one.
  if (route === "/reply" && request.method === "POST") {
    let said: { id?: number; status?: number; body?: string };
    try {
      said = await request.json();
    } catch {
      return json(400, { error: "body is not json" });
    }
    if (typeof said.id !== "number" || typeof said.status !== "number") {
      return json(400, { error: "a reply needs an id and a status" });
    }
    if ((said.body ?? "").length > MAX_BODY) return json(413, { error: "body too large" });
    // Scoped to the pairing, so a token cannot answer another token's call.
    const { data: filed } = await db.from("calls")
      .update({ reply_status: said.status, reply_body: said.body ?? null,
                answered_at: new Date().toISOString() })
      .eq("id", said.id).eq("pair", pair).is("answered_at", null)
      .select("id").maybeSingle();
    if (!filed) return json(409, { error: "that call is gone or already answered" });
    return json(200, { ok: true });
  }

  return json(404, { error: "no such route" });
});
