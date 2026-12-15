-- Who is entitled to the relay.
--
-- The relay is the only part of this that costs anything to run, so it is
-- the only part with a gate on it. Everything local stays free and stays
-- account free: the cable and your own wifi have to work with no internet
-- and no Google, so the account is required by the one thing that already
-- needs the internet and by nothing else.
--
-- The phone will send two things to the relay. The pairing token says
-- which PC, and a Google backed token says who is paying. They are
-- separate on purpose: one is about reaching a machine and the other is
-- about an account, and folding them together would mean a laptop you
-- could not reach because you had not signed in to anything.

create table if not exists subscriptions (
  owner       uuid primary key references auth.users (id) on delete cascade,
  -- none, trialing, active, past_due, cancelled. Text rather than an enum
  -- because every processor names these differently and the mapping
  -- belongs in the webhook that knows which processor it is.
  status      text not null default 'none',
  -- When it lapses. Null for a status that does not lapse, which is every
  -- status except the ones that do: a cancelled subscription usually runs
  -- to the end of the period it was paid for.
  until       timestamptz,
  -- What the processor calls this, so a webhook can find the row again
  -- without guessing at the email.
  reference   text,
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

-- A person may read their own and nothing else. Writing is nobody's: the
-- only thing that may change what somebody has paid for is the webhook,
-- which runs with the service role and is not subject to this.
alter table subscriptions enable row level security;

drop policy if exists "read your own subscription" on subscriptions;
create policy "read your own subscription"
  on subscriptions for select
  using ((select auth.uid()) = owner);

-- Whether the relay should carry this account's calls, as one answer, so
-- the function and the page cannot come to different conclusions about the
-- same row.
create or replace function entitled(for_owner uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.subscriptions
    where owner = for_owner
      and status in ('trialing', 'active', 'past_due')
      and (until is null or until > now())
  );
$$;

-- It takes any uuid, so leaving it callable lets one signed in person ask
-- whether another is paying. The linter caught that. It exists for the
-- relay, which runs with the service role and is not subject to this.
revoke execute on function public.entitled(uuid) from public, anon, authenticated;
