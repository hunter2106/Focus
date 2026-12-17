-- The rendezvous, which is the fourth rung of Endpoints.kt and the only one
-- that leaves the building.
--
-- It carries calls, not sessions. The phone already speaks one HTTP API to
-- the PC; this stores a request until the PC picks it up and stores the
-- reply until the phone collects it, so the rung is the same API over a
-- different path rather than a second protocol to keep in step.
--
-- What is never stored: the pairing token (only its SHA-256), and anything
-- the two devices do not already send each other in the clear on wifi.

create table if not exists pairs (
  -- The SHA-256 of the pairing token, hex. Holding this proves nothing;
  -- holding the token it came from is what the functions check.
  pair        text primary key check (pair ~ '^[0-9a-f]{64}$'),
  created_at  timestamptz not null default now(),
  -- Last time either device was heard from. Prunes dead pairings, and on a
  -- free project it is also what keeps the project from pausing.
  seen_at     timestamptz not null default now()
);

create table if not exists calls (
  id           bigint generated always as identity primary key,
  pair         text not null references pairs (pair) on delete cascade,
  method       text not null check (method in ('GET', 'POST', 'PUT', 'DELETE')),
  path         text not null check (length(path) <= 256),
  -- Capped at the same 64 KB the PC's own server accepts, so a body that
  -- would be refused at the far end is refused here instead of travelling.
  body         text check (body is null or length(body) <= 65536),
  reply_status int,
  reply_body   text check (reply_body is null or length(reply_body) <= 65536),
  created_at   timestamptz not null default now(),
  -- Set by the PC when it claims the call, which is also what stops two PCs
  -- on one pairing from both answering it.
  claimed_at   timestamptz,
  answered_at  timestamptz
);

-- The PC's own question: the oldest call on my pairing that nobody has
-- taken. Partial, because answered calls are never looked for again.
create index if not exists calls_waiting
  on calls (pair, id) where claimed_at is null;

-- The phone's question: the reply to the call I made.
create index if not exists calls_by_pair on calls (pair, id);

-- Nothing reaches these tables with the publishable key. Every path in goes
-- through an edge function that has seen the token, and the functions run
-- with the service role, which row level security does not apply to.
alter table pairs enable row level security;
alter table calls enable row level security;

-- A call nobody collected is rubbish within a minute: the phone has long
-- since raced on to another address or given up. Kept for five.
create or replace function prune_calls() returns void
language sql security definer set search_path = '' as $$
  delete from public.calls where created_at < now() - interval '5 minutes';
$$;

-- A pairing nothing has used for a month is a phone that was reset or a PC
-- that was rebuilt. The token it came from no longer exists anywhere.
create or replace function prune_pairs() returns void
language sql security definer set search_path = '' as $$
  delete from public.pairs where seen_at < now() - interval '30 days';
$$;

-- Both prune functions are SECURITY DEFINER, which on Supabase means they
-- are reachable at /rest/v1/rpc with the publishable key unless this is
-- said. Without it, anyone holding a key that ships inside the app could
-- delete every call in flight. The linter caught it; the fix is to let
-- nobody but the service role call them.
revoke execute on function public.prune_calls() from public, anon, authenticated;
revoke execute on function public.prune_pairs() from public, anon, authenticated;
