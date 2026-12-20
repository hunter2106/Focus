# The rendezvous

The fourth rung of the ladder in `android/.../core/Endpoints.kt`, and the only
one that leaves the building. USB, the saved address and mDNS all need the two
devices to be able to see each other. This is for when they cannot: the phone
is out of the house, there is no cable, and the PC is behind a router nobody
has configured.

It carries **calls, not sessions**. The phone already speaks one HTTP API to
the PC, so instead of a second protocol to keep in step, the relay holds a
request until the PC picks it up and holds the reply until the phone collects
it. `core/api.py` still does all of the deciding, as it does on wifi.

## What is here

| path | what |
| --- | --- |
| `migrations/0001_relay.sql` | two tables, row level security on, no policies |
| `functions/relay/index.ts` | the four routes, deployed as a Supabase edge function |

## Where it is

`https://cldgjoksfrezetafghct.functions.supabase.co/relay`, in ap-south-1,
which is Mumbai and so the nearest region to Pune. The project reference and
the publishable key are both meant to be public and will ship inside both
apps; neither opens anything, because the function wants the pairing token.

## The four routes

| route | who | what |
| --- | --- | --- |
| `POST /relay/register` | PC | says this pairing exists; the only route that may create one |
| `GET /relay/poll` | PC | holds the line open for up to 25 s, returns the next call |
| `POST /relay/reply` | PC | answers one |
| `ANY /relay/pc/*` | phone | the PC's own paths: `/relay/pc/session` is `/session` |
| `POST /relay/call` | phone | the same thing with the status wrapped, for poking at it by hand |

`/relay/pc/*` is the one the phone uses, and the reason it exists is that the
answer comes back unwrapped. The phone then parses one shape whichever rung
of the ladder it came in on, and there is one client rather than one for the
local rungs and another for this one.

## What it knows about you

The pairing token is never stored. Its SHA-256 is the name of the pairing, and
every route hashes what it was handed and compares, so the stored hash opens
nothing on its own.

What does pass through is the body of whatever the phone asked for, which is
the same thing that crosses your wifi today in the clear. Encrypting it
between the two devices is worth doing and is not done yet.

## Why the tables have no policies

That is the policy. Row level security is on and nothing is allowed, so the
publishable key that ships inside both apps reaches nothing. Every way in goes
through the function, which has seen the token and runs with the service role.
The linter reports this as `rls_enabled_no_policy`, which here is the design
rather than an oversight.

Both prune functions are `SECURITY DEFINER`, which on Supabase makes them
callable at `/rest/v1/rpc` with that same public key unless `execute` is
revoked. Without the revoke, anyone holding a key out of the APK could delete
every call in flight. The migration revokes it.

## What it costs

Nothing. Free tier: $0/month, 500 MB of database against two tables that hold
rows for five minutes, and 500K edge function invocations a month against a
poll that holds the line for 25 seconds, which is about 100K a month if a PC
sits there all day every day.

A free project pauses after a week with no activity. The PC's poll is also the
heartbeat, so a project that is being used does not pause, and one that has
not been used for a week is one with no PC to reach anyway.

## The PC's end

`desktop/focus/relay.py`, started by the daemon beside the HTTP server and
the mDNS advertisement. It registers, polls, and answers each call through
`SessionServer.respond_to`, which is the same method the socket uses, so
there is one place that decides what the API does and the relay is not a
second one.

Off unless `/etc/focus/relay.json` says otherwise:

```json
{ "url": "https://cldgjoksfrezetafghct.functions.supabase.co/relay" }
```

A plain `http://` address is refused: this is the path that leaves the
building and the token travels on it.

Relayed calls arrive as the client `relay`, which is not a loopback address,
so they get none of the things this machine only lets itself do, and they are
one witness rather than many, which is what stops a sender posing as several
and raising the effort it can credit.

What it does about each failure is in `core/relay.py` as values, tested
without a network: a poll that worked goes straight back round, a pairing the
relay has forgotten is registered again, a refused token waits for a person,
and anything else doubles from a second to a minute.

## The phone's end

`core/Endpoints.kt` takes the relay as a whole URL, because that is what a
person is handed to paste and because a host and a port cannot say which path
on that host the PC's API is mounted under. `Endpoint` grew a prefix and a
scheme derived from the rung, so there is no way to write down a cloud
endpoint that is reached in the clear: an `http://` relay is treated as no
relay at all rather than as a worse one.

It is stored beside the pairing rather than inside it, and emptying the field
is how it is turned off, so there is no switch saying the same thing twice.
Forgetting a PC forgets the relay too: a phone told to let go should not be
left holding an address on the internet.

Mostly the field is not used at all, because the PC says where its own
rendezvous is in every answer about the session, and the phone takes its
word for it. That is the whole point: the address is typed into the machine
that has a keyboard, and the phone learns it the first time they are on the
same network. Four things the PC can be saying, and they are not the same:

| it said | the phone does |
| --- | --- |
| nothing, being older than the relay | nothing |
| the same address again | nothing, and no write to the store |
| it has none | clears what it had, since a stale address is worse than none |
| a usable address | takes it, over anything typed here, because it is its relay |

An address that cannot be used is treated as nothing said rather than as a
clearing, so a typo at the PC cannot leave the phone reachable from nowhere.

`FocusApi` used to build its own URL from a host and a port, which meant two
places knew how and only one of them could be taught about a prefix. It takes
`Endpoint.baseUrl` now.

## Who pays for it

The relay is the only part of this that costs anything to run, so it is the
only part with a gate. Everything local stays free and account free: the
cable and your own wifi have to work with no internet and no Google.

The phone sends two things. The pairing token says **which PC**; a Google
backed token says **who is paying**. Separate on purpose, because folding
them together would mean a laptop you could not reach because you had not
signed in to anything.

`subscriptions` has one row per account and is written by nothing the apps
can reach: a webhook from the payment processor will own it, and until
there is one it is written by hand. A person may read their own row and no
other. `entitled(owner)` is the single answer to whether the relay should
carry an account's calls, so the function and the page cannot come to
different conclusions about the same row; it is callable by nobody but the
service role, because it takes any uuid and would otherwise let one signed
in person ask whether another is paying.

## Signing in

Google sign in is set up and live. The pieces, so they can be checked or
rebuilt:

| What | Value |
| --- | --- |
| Google project | `focus-517823`, OAuth client **Focus web** |
| Google redirect | `https://cldgjoksfrezetafghct.supabase.co/auth/v1/callback` |
| Site URL | `https://hunter2106.github.io/Focus/` |
| Allowed returns | `https://hunter2106.github.io/Focus/**`, `http://localhost:8731/**`, `focus://auth` |

The page and the phone use the same redirect flow and no library: it is
four HTTP calls, and a bundle to make four calls costs more than it saves.

- The **page** sends you to `/auth/v1/authorize?provider=google` and reads
  the tokens out of the fragment it comes back to, which is the part of an
  address that never reaches a server.
- The **phone** does the same thing to `focus://auth`, a scheme of its own
  so the browser hands the answer straight to the app and nothing has to
  be hosted to catch it. The manifest registers that door, `Account.kt`
  builds the address and reads what comes back, and a test holds those two
  to each other.

Changing `ACCOUNT_REDIRECT` means changing the manifest and the allow list
above. Two of those three are checked by `AccountTest`; the third is in a
dashboard and is on you.

## Paying for it

Nothing here names a payment processor in a column, a constraint or the
entitlement rule. That is not foresight for its own sake: Lemon Squeezy
stopped taking new sellers in November 2026 and stops processing
payments entirely on 31 March 2027, and anybody who welded their schema
to it is rewriting it under time pressure while customers cannot pay.
The processor is a value in a text column. The column costs nothing.

**What is on sale** is a row in `plans`: minor units, a currency and a
term. Nine thousand nine hundred, INR, month. A price written into a
page is a price that gets changed in the database and not in the page,
so the page, the phone and the window all read this and a test holds
their figures to it.

**Who is paying** is a row in `subscriptions`, with the processor's own
ids kept beside it so a support question can be answered without
guessing, and so a second processor can run alongside the first during
a move.

**What arrived** is `billing_events`, keyed on `(provider, event_id)`.

### The three defences, in order

Razorpay's own documentation says the two hard parts out loud:
"There could be scenarios where your endpoint might receive the same
webhook event multiple times. This is an expected behaviour based on
the webhook design." And: "Ideally, you should receive a webhook in the
order in which the webhook events occur. However, you may not always
receive the webhooks in the order."

1. **The signature, over the raw body.** Parsing first and verifying
   the re-serialised object verifies something the processor never
   sent: `JSON.stringify` does not reproduce bytes.
2. **The event id, as a primary key insert.** Not select-then-decide.
   Two deliveries of one payment arriving together is precisely when
   that window gets hit, and a duplicated charge extends a period
   twice. The id is in the `x-razorpay-event-id` header, not the body.
3. **The processor's timestamp against the last one applied.** A retry
   of Tuesday's failure arriving after Wednesday's success must not
   cancel somebody who is paid up.

Only then is a row written, and 200 goes back as soon as the event is
recorded: a processor that does not hear 200 retries, and a slow
receiver turns one event into a pile of them.

### Entitlement, said once

`is_entitled(row)` is the rule, and it takes a row rather than reading a
table, so it needs no privilege and can be called from an ordinary
`SECURITY INVOKER` function. The relay asks `entitled(uuid)`, which is
`SECURITY DEFINER` and revoked because it takes anybody's id. A person
asks `my_billing()`, which takes no argument and can only answer about
whoever is asking.

Four ways to be entitled, and the last three are the ones that get
forgotten:

- `active` or `trialing`, and the period has not run out
- `past_due` inside the grace window, because a failed renewal is a
  dunning problem and the processor is still retrying
- `cancelled` or `paused`, up to the end of the period already bought

Nothing stores an `is_paid` boolean. The day it disagrees with the
subscription row is the day somebody is locked out of something they
paid for, with nothing in any log.

### Where the decisions live

`decide.ts` holds every decision and needs no network, database or
Deno; `index.ts` is the shell around it. `decide.test.mjs` runs the lot
in a second, including the sequence that single-event tests miss:
create, charge, fail, retry, replay, recover, cancel.

```bash
node --test cloud/functions/billing/
```

### Still to do

A processor. Razorpay is the likely one for INR, and the adapter for it
is written and tested; what is missing is an account, the webhook
secret in `BILLING_SECRET_RAZORPAY`, and a checkout link in the three
clients. India's e-mandate framework, which took effect in April 2026,
is the processor's problem rather than this code's: it requires an
additional factor to register a mandate, caps later debits at ₹15,000
without one, and requires a pre-debit notice 24 hours before each
charge.

## The gate, which is open

`/relay/pc/*` reads the `Authorization` header, resolves it to an account,
and asks `entitled(owner)`. The answer comes back on every reply as
`x-focus-relay: paid | unpaid | anonymous`.

Nothing is refused yet, because nothing can be bought yet. `REFUSE_UNPAID`
in `index.ts` is `false`, and the 402 it guards is already written. That is
deliberate: a gate added on the day there is something to sell is a new
feature with its own bugs, and a gate that has been running open for
months is a flag.

## Not done yet

- Encrypting the call bodies between the devices.
