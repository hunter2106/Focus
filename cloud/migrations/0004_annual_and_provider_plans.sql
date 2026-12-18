-- A second term, and somewhere to keep the processor's own plan ids.
--
-- The annual plan is not a discount for its own sake. At ₹99 a month a
-- merchant of record's fixed fee per transaction is roughly a third of
-- the price, which makes selling abroad through one impossible; over a
-- year the same fee is under a tenth. So the term is the thing that
-- decides whether international selling is ever viable, and it is
-- cheaper to have the row now than to re-price later.

insert into plans (code, name, minor_units, currency, period, sort)
values ('relay-yearly', 'Relay, yearly', 99900, 'INR', 'year', 2)
on conflict (code) do nothing;

-- The processor's own id for each plan.
--
-- A separate table rather than a razorpay_plan_id column on plans,
-- because the moment a column is named after a processor the schema has
-- picked one. Two processors can hold ids for the same plan here, which
-- is exactly what a migration between them looks like.
create table if not exists plan_providers (
  plan_code         text not null references plans (code) on delete cascade,
  provider          text not null,
  -- What the processor calls this plan, e.g. plan_00000000000001.
  provider_plan_id  text not null,
  created_at        timestamptz not null default now(),
  primary key (plan_code, provider)
);

-- Nobody reads this but the checkout, which runs with the service role.
-- A plan id is not a secret, but it is not a price either: there is no
-- reason for a browser to have it.
alter table plan_providers enable row level security;
