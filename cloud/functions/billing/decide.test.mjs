// Tests for everything the billing webhook decides.
//
// Run with: node --test cloud/functions/billing/
//
// These are the decisions that lose somebody money or access when they
// are wrong, and every one of them is reachable without a network, a
// database or a Razorpay account. The sequence at the bottom is the one
// the literature says to write: create, renew, fail, retry, cancel, with
// the projected state asserted after each step, because ordering bugs do
// not show up in single-event tests.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const STATES = JSON.parse(readFileSync(join(here, 'states.json'), 'utf8'));
const source = readFileSync(join(here, 'decide.ts'), 'utf8');

// Imported as TypeScript. Node strips the types itself, so there is no
// build step here and the file the tests run is the file that deploys.
const {
  same, signatureOf, signatureIsGood, readRazorpay, decide, DAY_MS,
} = await import('./decide.ts');

const SECRET = 'whsec_test_secret';
const OWNER = '11111111-2222-3333-4444-555555555555';
const NOW = 1_700_000_000_000;

function headers(map) {
  return (name) => map[name.toLowerCase()] ?? null;
}

function event({ status = 'active', at = 1_700_000_000, end = 1_702_000_000,
                 id = 'evt_1', owner = OWNER, kind = 'subscription.charged' } = {}) {
  return {
    header: headers({ 'x-razorpay-event-id': id }),
    body: {
      entity: 'event',
      event: kind,
      created_at: at,
      payload: {
        subscription: {
          entity: {
            id: 'sub_test', customer_id: 'cust_test', status,
            current_end: end, notes: owner ? { owner } : {},
          },
        },
      },
    },
  };
}

// ---------------------------------------------------------- signature

test('a signature over the raw body is accepted', async () => {
  const raw = '{"a":1}';
  assert.equal(await signatureIsGood(SECRET, raw, await signatureOf(SECRET, raw)), true);
});

test('a signature over different bytes is refused', async () => {
  // The reason the body must be verified raw: these two parse to the
  // same object and sign differently.
  const sent = '{"a":1,"b":2}';
  const reserialised = JSON.stringify(JSON.parse(sent) && { b: 2, a: 1 });
  assert.notEqual(sent, reserialised);
  assert.equal(await signatureIsGood(SECRET, reserialised, await signatureOf(SECRET, sent)), false);
});

test('a missing signature is refused rather than skipped', async () => {
  assert.equal(await signatureIsGood(SECRET, '{}', null), false);
  assert.equal(await signatureIsGood(SECRET, '{}', ''), false);
});

test('the wrong secret is refused', async () => {
  const raw = '{"a":1}';
  assert.equal(await signatureIsGood(SECRET, raw, await signatureOf('other', raw)), false);
});

test('comparing gives the right answer', () => {
  assert.equal(same('abc', 'abc'), true);
  assert.equal(same('abc', 'abd'), false);
  assert.equal(same('abc', 'abcd'), false);
  assert.equal(same('', ''), true);
});

test('comparing does not exit on the first wrong byte', () => {
  // Read rather than measured, deliberately. Timing cannot be asserted
  // reliably on a loaded machine, and a test that tries either flakes
  // or passes for the wrong reason. A fast exit here leaks the
  // signature one byte at a time to anybody willing to ask repeatedly,
  // and this at least catches somebody rewriting the loop into the
  // obvious thing.
  const body = source.slice(source.indexOf('export function same'),
                            source.indexOf('export async function signatureOf'));
  // The loop line only. Slicing to the end of the function catches its
  // own closing return, which is fine and is not an early exit.
  const loop = body.split('\n').find((line) => line.includes('for ('));
  assert.ok(loop, 'the comparison no longer loops over the bytes');
  assert.ok(!/return/.test(loop), 'the comparison returns from inside the loop');
  assert.ok(/\|=/.test(loop), 'the comparison no longer accumulates the difference');
});

// ------------------------------------------------------------- reading

test('the event id comes from the header, which is where Razorpay puts it', () => {
  const { header, body } = event({ id: 'evt_abc' });
  assert.equal(readRazorpay(header, body, NOW).eventId, 'evt_abc');
  // Without it every delivery looks new and nothing is ever a duplicate.
  assert.match(readRazorpay(headers({}), body, NOW).error, /x-razorpay-event-id/);
});

test('seconds from the processor become milliseconds', () => {
  const { header, body } = event({ at: 1_700_000_000, end: 1_702_000_000 });
  const seen = readRazorpay(header, body, NOW);
  assert.equal(seen.occurredAtMs, 1_700_000_000_000);
  assert.equal(seen.periodEndMs, 1_702_000_000_000);
});

test('a null period end stays null rather than becoming 1970', () => {
  // Razorpay sends null current_end on an authenticated subscription.
  // Multiplied by 1000 that is the epoch, which reads as long expired.
  const { header, body } = event({ end: null });
  assert.equal(readRazorpay(header, body, NOW).periodEndMs, null);
});

test('the owner comes from the notes, never from an email', () => {
  const { header, body } = event({ owner: OWNER });
  assert.equal(readRazorpay(header, body, NOW).owner, OWNER);
  assert.equal(readRazorpay(...Object.values(event({ owner: null })), NOW).owner, null);
});

test('a state nobody mapped is refused, not guessed', () => {
  const { header, body } = event({ status: 'something_new' });
  assert.match(readRazorpay(header, body, NOW).error, /unmapped/);
});

test('a payload with no subscription is refused', () => {
  const { header } = event();
  assert.match(readRazorpay(header, { event: 'x' }, NOW).error, /no subscription/);
});

test('every state the processor documents is mapped', () => {
  const map = STATES.providers.razorpay.states;
  for (const state of ['created', 'authenticated', 'active', 'pending',
                       'halted', 'paused', 'cancelled', 'expired', 'completed']) {
    assert.ok(map[state], `${state} is not mapped`);
    assert.ok(STATES.ours.includes(map[state].ours), `${state} maps to a status we do not have`);
  }
});

// ------------------------------------------------------------ deciding

test('an older event never undoes a newer one', () => {
  const { header, body } = event({ status: 'pending', at: 1_700_000_000 });
  const seen = readRazorpay(header, body, NOW);
  const current = { last_event_at: new Date(1_700_000_500_000).toISOString() };
  assert.equal(decide(current, seen, NOW).what, 'stale');
});

test('a newer event is applied', () => {
  const { header, body } = event({ at: 1_700_000_900 });
  const seen = readRazorpay(header, body, NOW);
  const current = { last_event_at: new Date(1_700_000_500_000).toISOString() };
  assert.equal(decide(current, seen, NOW).what, 'apply');
});

test('an event with no owner is not applied to anybody', () => {
  const { header, body } = event({ owner: null });
  assert.equal(decide(null, readRazorpay(header, body, NOW), NOW).what, 'no-owner');
});

test('a first failure sets a grace window', () => {
  const { header, body } = event({ status: 'pending' });
  const { row } = decide(null, readRazorpay(header, body, NOW), NOW);
  assert.equal(row.status, 'past_due');
  assert.equal(Date.parse(row.grace_until), NOW + STATES.grace_days * DAY_MS);
});

test('a retry does not extend the grace window', () => {
  // Extended on each retry, a card that fails forever buys access
  // forever, which is the opposite of having a limit.
  const { header, body } = event({ status: 'pending', at: 1_700_000_100 });
  const already = new Date(NOW + 2 * DAY_MS).toISOString();
  const { row } = decide({ grace_until: already }, readRazorpay(header, body, NOW), NOW);
  assert.equal(row.grace_until, already);
});

test('retries exhausted does not start a fresh grace window', () => {
  // halted means Razorpay has given up retrying. Access should run out
  // when the window opened at the first failure does, not later.
  const { header, body } = event({ status: 'halted' });
  const { row } = decide(null, readRazorpay(header, body, NOW), NOW);
  assert.equal(row.status, 'past_due');
  assert.equal(row.grace_until, null);
});

test('recovering clears the grace window', () => {
  const { header, body } = event({ status: 'active' });
  const stale = new Date(NOW + DAY_MS).toISOString();
  const { row } = decide({ grace_until: stale }, readRazorpay(header, body, NOW), NOW);
  assert.equal(row.status, 'active');
  assert.equal(row.grace_until, null, 'a paid up subscription kept a grace window');
});

test('cancelling and pausing both keep the period already paid for', () => {
  for (const [state, ours] of [['cancelled', 'cancelled'], ['paused', 'paused']]) {
    const { header, body } = event({ status: state });
    const { row } = decide(null, readRazorpay(header, body, NOW), NOW);
    assert.equal(row.status, ours);
    assert.ok(row.current_period_end, `${state} threw away the period already paid for`);
  }
});

test('a pause is not a cancellation, however alike they look', () => {
  // Both stop the money for now and both keep what was paid for, which
  // is why they were once treated as one thing. But a pause can be
  // resumed, so a paused subscription has not stopped renewing and can
  // still be cancelled. Conflating them made every screen offer to
  // cancel a pause and then refuse it.
  const paused = decide(null, readRazorpay(...Object.values(event({ status: 'paused' })), NOW), NOW);
  assert.equal(paused.row.cancel_at_period_end, false,
               'a pause is recorded as having stopped renewing');

  const cancelled = decide(null,
    readRazorpay(...Object.values(event({ status: 'cancelled' })), NOW), NOW);
  assert.equal(cancelled.row.cancel_at_period_end, true,
               'a cancellation is not recorded as stopping');
});

// ------------------------------------------------- the whole sequence

test('create, charge, fail, retry, recover, cancel', () => {
  let current = null;
  const apply = (options) => {
    const { header, body } = event(options);
    const got = decide(current, readRazorpay(header, body, options.now ?? NOW), options.now ?? NOW);
    if (got.what === 'apply') current = got.row;
    return got;
  };

  apply({ status: 'created', at: 1_700_000_001, id: 'e1' });
  assert.equal(current.status, 'none');

  apply({ status: 'active', at: 1_700_000_002, id: 'e2' });
  assert.equal(current.status, 'active');

  apply({ status: 'pending', at: 1_700_000_003, id: 'e3' });
  assert.equal(current.status, 'past_due');
  const window = current.grace_until;
  assert.ok(window);

  // A second failure, and a duplicate of the first arriving late.
  apply({ status: 'pending', at: 1_700_000_004, id: 'e4' });
  assert.equal(current.grace_until, window, 'the retry moved the deadline');

  const late = apply({ status: 'pending', at: 1_700_000_003, id: 'e5' });
  assert.equal(late.what, 'stale', 'a replay was applied');

  apply({ status: 'active', at: 1_700_000_005, id: 'e6' });
  assert.equal(current.status, 'active');
  assert.equal(current.grace_until, null);

  apply({ status: 'cancelled', at: 1_700_000_006, id: 'e7' });
  assert.equal(current.status, 'cancelled');
  assert.equal(current.cancel_at_period_end, true);
});

// ------------------------------------------------- the shell uses this

test('the server shell does not decide any of this for itself', () => {
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  for (const owned of ['grace_days', 'cancel_at_period_end', 'last_event_at']) {
    assert.ok(source.includes(owned), `decide.ts no longer owns ${owned}`);
  }
  assert.ok(
    shell.includes('./decide.ts'),
    'index.ts has stopped importing the decisions and is deciding again',
  );
});

// ------------------------------------------------ the shell's own rules

test('checkout never takes the account id from the caller', () => {
  // A caller who could name the owner could buy a subscription for
  // somebody else, or attach their own payment to another account.
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  const body = shell.slice(shell.indexOf('async function checkout'),
                           shell.indexOf('Deno.serve'));
  assert.ok(body.includes('db.auth.getUser'), 'checkout does not verify the token');
  assert.ok(body.includes('who.user.id'), 'the owner is not taken from the token');
  assert.ok(!/asked\.(owner|user|account)/.test(body),
            'the owner is read from the request body');
});

test('checkout refuses before it charges, not after', () => {
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  const body = shell.slice(shell.indexOf('async function checkout'),
                           shell.indexOf('Deno.serve'));
  const guard = body.indexOf('mayStart');
  const charge = body.indexOf('RAZORPAY_API');
  assert.ok(guard > 0 && charge > 0);
  assert.ok(guard < charge, 'it asks the processor before checking for a subscription');
});

test('no processor configured is said, not stumbled into', () => {
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  assert.ok(shell.includes('no payment processor is wired up yet'));
  assert.ok(shell.includes('RAZORPAY_KEY_SECRET'), 'the key is not read from the environment');
  // And never from the source.
  assert.ok(!/rzp_(test|live)_/.test(shell), 'a key was committed into the shell');
});

test('the browser can reach checkout, and only from known pages', () => {
  // Without a preflight handler the browser never sends the real
  // request and the page says it could not reach the payment service,
  // which is true and explains nothing.
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  assert.ok(shell.includes("request.method === \"OPTIONS\""), 'no preflight handler');
  assert.ok(shell.includes('access-control-allow-origin'), 'no CORS headers at all');
  assert.ok(!shell.includes('"access-control-allow-origin": "*"'),
            'any page on the internet may start a subscription');
  assert.ok(shell.includes('"vary": "Origin"'),
            'a cache could hand one origin the reply meant for another');
});

// ------------------------------- cancelled, but still running

const stillRunning = (over = {}) => ({
  event: 'subscription.updated',
  created_at: 1_700_000_000,
  payload: { subscription: { entity: {
    id: 'sub_1', status: 'active', current_end: 1_800_000_000,
    notes: { owner: OWNER }, ...over,
  } } },
});

test('a subscription cancelled at cycle end is not reported as renewing', () => {
  // Razorpay keeps the status "active" and raises a flag instead. A
  // reader that looks only at the status tells somebody they renew on
  // the very day they stop, which is the one sentence a billing screen
  // must never get backwards.
  const seen = readRazorpay(() => 'evt_1', stillRunning({ cancel_at_cycle_end: 1 }), NOW);
  assert.equal(seen.endsAtPeriodEnd, true);
  const got = decide(null, seen, NOW);
  assert.equal(got.row.status, 'active');
  assert.equal(got.row.cancel_at_period_end, true,
               'the row says this subscription renews when it ends');
});

test('an ordinary active subscription still renews', () => {
  const seen = readRazorpay(() => 'evt_1', stillRunning({ cancel_at_cycle_end: 0 }), NOW);
  assert.equal(seen.endsAtPeriodEnd, false);
  assert.equal(decide(null, seen, NOW).row.cancel_at_period_end, false);
});

test('the flag is read as a number, because that is what Razorpay sends', () => {
  // 0 and 1, not false and true. Taken straight through, 0 would be
  // falsy and work by accident while "0" would not.
  for (const [sent, expected] of [[1, true], [0, false], [undefined, false]]) {
    const seen = readRazorpay(() => 'e', stillRunning({ cancel_at_cycle_end: sent }), NOW);
    assert.equal(seen.endsAtPeriodEnd, expected, `sent ${sent}`);
  }
});

test('a cancelled subscription keeps saying it ends', () => {
  const seen = readRazorpay(() => 'e', stillRunning({ status: 'cancelled' }), NOW);
  assert.equal(decide(null, seen, NOW).row.cancel_at_period_end, true);
});

test('the flag alone is enough, whatever status it rides on', () => {
  // It can arrive on a freshly authenticated subscription or on one
  // whose payment is being retried, not only on an active one. These
  // are the processor's own words, from states.json; a status it does
  // not use would be refused by the reader before it got here.
  for (const status of ['active', 'authenticated', 'pending']) {
    const seen = readRazorpay(() => 'e',
      stillRunning({ status, cancel_at_cycle_end: 1 }), NOW);
    assert.equal(decide(null, seen, NOW).row.cancel_at_period_end, true, status);
  }
});
