// Tests for stopping a subscription.
//
// The decision that matters here is "at the end of the cycle, not now".
// Getting it wrong takes back time somebody already paid for, and the
// only way they would find out is by opening the app and finding it
// gone.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, 'cancel.ts'), 'utf8');
const {
  AT_CYCLE_END, ALREADY_OVER, cancelUrl, cancelBody, mayStop, readStop,
} = await import('./cancel.ts');

const holding = (over) => ({
  status: 'active',
  provider_subscription: 'sub_1',
  cancel_at_period_end: false,
  ...over,
});

// ------------------------------------------------- when, not whether

test('a cancellation takes effect at the end of what was paid for', () => {
  // Immediately would take back time already bought and charge nothing
  // back for it. The database agrees: a cancelled row stays entitled
  // until current_period_end.
  assert.equal(AT_CYCLE_END, true);
  assert.deepEqual(cancelBody(), { cancel_at_cycle_end: true });
});

test('nothing in here ever cancels immediately', () => {
  assert.ok(!/cancel_at_cycle_end:\s*false/.test(source),
            'something cancels immediately, throwing away a paid period');
});

test('the body carries only the field Razorpay documents', () => {
  assert.deepEqual(Object.keys(cancelBody()), ['cancel_at_cycle_end']);
});

// ---------------------------------------------------------- the url

test('the subscription id goes in the path, escaped', () => {
  assert.equal(cancelUrl('sub_1'), 'https://api.razorpay.com/v1/subscriptions/sub_1/cancel');
});

test('an id with a slash in it cannot reach another endpoint', () => {
  // Not expected from Razorpay, but the id reaches this from a database
  // row, and a row is a thing that can be edited.
  const got = cancelUrl('sub_1/../../payments/pay_1');
  assert.ok(!got.includes('/payments/'), 'a crafted id escaped the subscriptions path');
  assert.ok(got.endsWith('/cancel'));
});

// ------------------------------------------------- what there is to stop

test('no row at all is said plainly', () => {
  for (const nothing of [null, {}, { status: null }]) {
    const got = mayStop(nothing);
    assert.equal(got.what, 'refused');
    assert.match(got.why, /no subscription/);
  }
});

test('an account that is already stopping is told so, not refused twice', () => {
  const got = mayStop(holding({ cancel_at_period_end: true }));
  assert.equal(got.what, 'refused');
  assert.match(got.why, /already set to stop/);
});

test('a subscription that has already ended is not cancelled again', () => {
  for (const status of ALREADY_OVER) {
    const got = mayStop(holding({ status }));
    assert.equal(got.what, 'refused', `${status} was sent to the processor`);
    assert.match(got.why, /already ended/);
  }
});

test('a row with no processor record does not become a request for null', () => {
  for (const missing of [null, '', undefined]) {
    const got = mayStop(holding({ provider_subscription: missing }));
    assert.equal(got.what, 'refused');
    assert.match(got.why, /no processor record/);
  }
});

test('a live subscription is the one that gets cancelled', () => {
  for (const status of ['active', 'trialing', 'past_due', 'paused']) {
    const got = mayStop(holding({ status }));
    assert.equal(got.what, 'ask', `${status} could not be cancelled`);
    assert.equal(got.subscription, 'sub_1');
  }
});

test('every status is either stoppable or explained, never ignored', () => {
  // The seven the database can hold, from states.json.
  const ours = ['none', 'trialing', 'active', 'past_due', 'paused', 'cancelled', 'expired'];
  for (const status of ours) {
    const got = mayStop(holding({ status }));
    assert.ok(['ask', 'refused'].includes(got.what));
    if (got.what === 'refused') assert.ok(got.why.trim().length > 0, status);
  }
});

// --------------------------------------------------------- the answer

test('a cancellation at cycle end is read as still running', () => {
  // Razorpay keeps the status "active" and raises the flag. A screen
  // that read only the status would say "renews on" a date somebody
  // actually stops on.
  const got = readStop(200, { status: 'active', cancel_at_cycle_end: 1 });
  assert.equal(got.what, 'stopped');
  assert.equal(got.endsAtPeriodEnd, true);
});

test('a cancellation that took effect now is read as over', () => {
  const got = readStop(200, { status: 'cancelled', cancel_at_cycle_end: 0 });
  assert.equal(got.what, 'stopped');
  assert.equal(got.endsAtPeriodEnd, false);
});

test('the processors own sentence is passed on', () => {
  const got = readStop(400, {
    error: { description: 'Subscription is not cancellable in cancelled status.' },
  });
  assert.equal(got.what, 'refused');
  assert.match(got.why, /not cancellable/);
});

test('a refusal with no sentence still says something', () => {
  const got = readStop(500, null);
  assert.equal(got.what, 'refused');
  assert.ok(got.why.trim().length > 0);
});

// ------------------------------------------------ the shell's own rules

test('cancel finds the subscription by the token, never by the body', () => {
  // A caller who could name the subscription could cancel somebody
  // else's.
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  const body = shell.slice(shell.indexOf('async function cancel'),
                           shell.indexOf('Deno.serve'));
  assert.ok(body.includes('db.auth.getUser'), 'cancel does not verify the token');
  assert.ok(body.includes('.eq("owner", owner)'), 'the row is not found by the token');
  assert.ok(!/request\.json\(\)/.test(body), 'cancel reads a request body at all');
});

test('cancel does not write the row itself', () => {
  // The webhook is the only writer. Two writers for one fact is how
  // they come to disagree.
  const shell = readFileSync(join(here, 'index.ts'), 'utf8');
  const body = shell.slice(shell.indexOf('async function cancel'),
                           shell.indexOf('Deno.serve'));
  for (const write of ['.upsert(', '.update(', '.insert(']) {
    assert.ok(!body.includes(write), `cancel writes the row with ${write}`);
  }
});
