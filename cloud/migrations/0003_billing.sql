-- Billing: what is on sale, who is paying for it, and what the processor
-- has told us.
--
-- Three decisions are written into this file and are worth stating,
-- because each of them is a mistake that is normally made once.
--
-- ONE. Nothing here names a processor. Not in a column type, not in a
-- check constraint, not in the entitlement rule. The processor is a
-- value in a column. That is not architecture astronautics: Lemon
-- Squeezy stopped taking new sellers in November 2026 and stops
-- processing payments entirely on 31 March 2027, and anybody who had
-- welded their schema to it is now rewriting it. The cost of the column
-- is one text field; the cost of the alternative is a migration under
-- time pressure while customers cannot pay.
--
-- TWO. Entitlement is derived, never stored. There is no `is_paid`
-- boolean anywhere, because the day it disagrees with the subscription
-- row is the day somebody is locked out of something they paid for, and
-- nothing will have errored. entitled() is the single answer, and the
-- relay and the page both ask it rather than deciding for themselves.
--
-- THREE. A failed payment is a dunning problem, not a reason to lock
-- somebody out mid-month. past_due keeps access for a grace window,
-- which is what the card networks' own retry schedules assume: a card
-- expiring on the 3rd should not cost somebody the month they already
-- paid for. The alternative, cutting access the instant a renewal
-- fails, generates support tickets from people whose bank simply asked
-- for a 3-D Secure step.

-- ---------------------------------------------------------------- plans

-- What is on sale, as data.
--
-- A price in code is a price that gets quoted in three places and
-- changed in two. The page reads this, the apps read this, and a test
-- holds the page's figures to it.
create table if not exists plans (
  code          text primary key,
  name          text not null,
  -- Minor units, always. 9900 is ninety-nine rupees. Floating point money
  -- is the oldest bug in this field and it is not going to be in here.
  minor_units   integer not null check (minor_units >= 0),
  currency      text not null check (char_length(currency) = 3),
  -- month or year. Text rather than an enum so adding a term is data.
  period        text not null check (period in ('month', 'year')),
  -- Shown in order, so the page does not have to decide.
  sort          integer not null default 0,
  -- Withdrawn rather than deleted: a plan somebody is still on must
  -- stay readable, or their subscription row points at nothing.
  active        boolean not null default true,
  created_at    timestamptz not null default now()
);

-- Prices are public. A pricing page that cannot read its own prices
-- would have to hard code them, which is the thing this table prevents.
alter table plans enable row level security;

drop policy if exists "anyone may read the prices" on plans;
create policy "anyone may read the prices"
  on plans for select
  to anon, authenticated
  using (active);

insert into plans (code, name, minor_units, currency, period, sort)
values ('relay-monthly', 'Relay', 9900, 'INR', 'month', 1)
on conflict (code) do nothing;

-- -------------------------------------------------------- subscriptions

alter table subscriptions
  -- Which processor this came from, and its own ids. Kept so a support
  -- question can be answered without guessing, and so a second
  -- processor can run alongside the first during a move.
  add column if not exists provider              text,
  add column if not exists provider_customer     text,
  add column if not exists provider_subscription text,
  add column if not exists plan_code             text references plans (code),
  -- When the paid-for period runs out. This is the date that decides
  -- access, not the date the row was touched.
  add column if not exists current_period_end    timestamptz,
  -- Cancelled, but paid up until the period ends. Cancelling is not the
  -- same as expiring and must not read as it: somebody who cancels on
  -- the 2nd keeps what they bought until the 30th.
  add column if not exists cancel_at_period_end  boolean not null default false,
  -- How long a failed payment keeps access while the processor retries.
  add column if not exists grace_until           timestamptz,
  -- The occurred_at of the newest event applied to this row.
  --
  -- Webhooks are at-least-once and arrive out of order. Without this, a
  -- late "payment failed" from Tuesday can overwrite Wednesday's
  -- "payment succeeded" and cancel a paying customer. Arrival order is
  -- not event order, and only the processor's own timestamp is.
  add column if not exists last_event_at         timestamptz;

comment on column subscriptions.last_event_at is
  'occurred_at of the newest event applied. Older events are ignored.';

-- ------------------------------------------------------- billing events

-- Every webhook, by the processor's own id.
--
-- The primary key is the idempotency check, and it is a primary key
-- rather than a lookup on purpose: inserting first and letting the
-- constraint refuse a duplicate is atomic, while "select then decide"
-- has a window in it, and two deliveries of one payment arriving
-- together is exactly when that window gets hit.
create table if not exists billing_events (
  provider     text not null,
  event_id     text not null,
  kind         text not null,
  -- The processor's timestamp, not ours. Ordering by arrival is how a
  -- retry from an hour ago undoes the present.
  occurred_at  timestamptz not null,
  owner        uuid references auth.users (id) on delete set null,
  received_at  timestamptz not null default now(),
  -- Kept for a support question, and small.
  payload      jsonb,
  primary key (provider, event_id)
);

create index if not exists billing_events_owner
  on billing_events (owner, occurred_at desc);

-- Nobody reads this but the webhook, which runs with the service role.
-- It holds raw processor payloads, which are nobody else's business.
alter table billing_events enable row level security;

-- ------------------------------------------------------- entitlement

-- The entitlement rule itself, over a row rather than over the table.
--
-- Written this way for one reason: touching no table, it needs no
-- privilege, so it can be granted to everyone and called from an
-- ordinary SECURITY INVOKER function. That is what lets the relay's
-- question and a person's own question share one rule instead of each
-- carrying a copy of it.
--
-- Four ways to be entitled, and the last two are the ones that get
-- forgotten:
--
--   active or trialing, and the period has not run out
--   past_due, inside the grace window, because a failed renewal is a
--     dunning problem and the processor is still retrying
--   cancelled, but paid up to the end of the period they bought
--
-- A row with no current_period_end is open ended, which is what a
-- manually granted subscription looks like.
create or replace function is_entitled(s public.subscriptions)
returns boolean
language sql
immutable
set search_path = ''
as $$
  select
    (s.status in ('trialing', 'active')
      and (s.current_period_end is null or s.current_period_end > now()))
    or (s.status = 'past_due'
      and s.grace_until is not null and s.grace_until > now())
    or (s.status = 'cancelled'
      and s.current_period_end is not null and s.current_period_end > now());
$$;

grant execute on function public.is_entitled(public.subscriptions) to anon, authenticated;

-- The relay's question, about anybody.
--
-- SECURITY DEFINER because the relay asks it about an account that is
-- not the caller, and revoked because it takes a uuid: left callable,
-- one signed in person could ask whether another is paying.
create or replace function entitled(for_owner uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    (select public.is_entitled(s) from public.subscriptions s where s.owner = for_owner),
    false
  );
$$;

revoke execute on function public.entitled(uuid) from public, anon, authenticated;

-- A person's own question, for the billing screen in the apps.
--
-- SECURITY INVOKER, deliberately: it sees only what row level security
-- already allows, which is their own row, and it takes no argument so
-- it can answer about nobody else. An earlier version of this was
-- SECURITY DEFINER and Supabase's own linter flagged it, correctly: a
-- definer function reachable from the public API is worth avoiding even
-- when the filter looks airtight, because the next person to add a
-- parameter will not think about it.
--
-- Deliberately not the whole row. The processor's customer id is of no
-- use to a person and is exactly the sort of thing that ends up pasted
-- into a support chat.
create or replace function my_billing()
returns table (
  status               text,
  plan_code            text,
  current_period_end   timestamptz,
  cancel_at_period_end boolean,
  grace_until          timestamptz,
  entitled             boolean
)
language sql
stable
security invoker
set search_path = ''
as $$
  select
    s.status,
    s.plan_code,
    s.current_period_end,
    s.cancel_at_period_end,
    s.grace_until,
    public.is_entitled(s)
  from public.subscriptions s
  where s.owner = (select auth.uid());
$$;

revoke execute on function public.my_billing() from public, anon;
grant execute on function public.my_billing() to authenticated;
