// Tests for starting a subscription.
//
// Everything Razorpay is strict about is checked here, because the
// moment it refuses a request is the moment somebody is trying to pay.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, 'checkout.ts'), 'utf8');
const {
  RAZORPAY_API, YEARS, cyclesFor, subscriptionBody, basicAuth, readStart, mayStart,
} = await import('./checkout.ts');

const OWNER = '11111111-2222-3333-4444-555555555555';
const want = (period = 'month') => ({ providerPlanId: 'plan_abc', period, owner: OWNER });

// ------------------------------------------------------------- cycles

test('a monthly plan asks for ten years of months', () => {
  assert.equal(cyclesFor('month'), YEARS * 12);
});

test('a yearly plan asks for ten years', () => {
  assert.equal(cyclesFor('year'), YEARS);
});

test('an unknown term is billed monthly rather than refused', () => {
  // Erring towards the shorter commitment: the wrong guess costs a
  // renewal, the other way round it commits somebody for a decade.
  assert.equal(cyclesFor('fortnight'), YEARS * 12);
});

test('the count stays inside the lower of the two limits Razorpay documents', () => {
  // Its API reference says a hundred years, its integration guide says
  // ten. A request refused at creation is a sale that does not happen.
  assert.ok(YEARS <= 10, 'the count exceeds the limit the integration guide gives');
  assert.ok(cyclesFor('month') <= 10 * 12);
});

// --------------------------------------------------------------- body

test('the body carries exactly what Razorpay documents and nothing else', () => {
  // Razorpay rejects undocumented fields outright: "...is/are not
  // required and should not be sent."
  const body = subscriptionBody(want());
  assert.deepEqual(
    Object.keys(body).sort(),
    ['customer_notify', 'notes', 'plan_id', 'total_count'],
  );
});

test('the body is built field by field, never spread from a caller', () => {
  // A spread lets anything the caller attached ride along, and
  // Razorpay refuses the whole request when it does.
  const built = source.slice(source.indexOf('export function subscriptionBody'));
  assert.ok(!/\.\.\.wanted/.test(built), 'the request body spreads the caller object');
});

test('the account id travels in notes, which webhooks carry back', () => {
  assert.deepEqual(subscriptionBody(want()).notes, { owner: OWNER });
});

test('notes stays well inside the fifteen pairs Razorpay allows', () => {
  assert.ok(Object.keys(subscriptionBody(want()).notes).length <= 15);
});

test('the plan id is the processors own, not ours', () => {
  assert.equal(subscriptionBody(want()).plan_id, 'plan_abc');
});

// --------------------------------------------------------------- auth

test('the basic header is the exact shape Razorpay accepts', () => {
  const header = basicAuth('rzp_test_key', 'secret');
  assert.equal(header, 'Basic ' + btoa('rzp_test_key:secret'));
  // Its docs list BASIC, basic, quoted and $-prefixed forms as invalid.
  assert.ok(header.startsWith('Basic '), 'the scheme is not spelled the one way it accepts');
  assert.ok(!header.includes('"'));
});

test('the api base is the live one and carries no key', () => {
  assert.equal(RAZORPAY_API, 'https://api.razorpay.com/v1');
  assert.ok(!/rzp_(test|live)/.test(source), 'a key was committed into the source');
});

// ------------------------------------------------------------ answers

test('a payment link is what a success means', () => {
  const got = readStart(200, { id: 'sub_1', short_url: 'https://rzp.io/i/abc' });
  assert.equal(got.what, 'go');
  assert.equal(got.url, 'https://rzp.io/i/abc');
  assert.equal(got.subscription, 'sub_1');
});

test('a success with no link is a refusal, not a redirect to nowhere', () => {
  assert.equal(readStart(200, { id: 'sub_1' }).what, 'refused');
  assert.equal(readStart(200, { short_url: 42 }).what, 'refused');
});

test('the processors own sentence is passed on, not the status code', () => {
  // "The amount must be at least INR 1.00" tells somebody what to do.
  // "400" does not.
  const got = readStart(400, { error: { description: 'The amount must be at least INR 1.00' } });
  assert.equal(got.what, 'refused');
  assert.match(got.why, /at least INR 1\.00/);
});

test('a refusal with no sentence still says something', () => {
  const got = readStart(502, null);
  assert.equal(got.what, 'refused');
  assert.ok(got.why.trim().length > 0);
});

// --------------------------------------------------------- selling twice

test('somebody who already has a subscription is not sold another', () => {
  // Noticed on a bank statement rather than in a log, which is the
  // worst place to find a bug.
  const got = mayStart(true);
  assert.equal(got.what, 'refused');
  assert.match(got.why, /already has/);
});

test('somebody without one is let through', () => {
  assert.equal(mayStart(false), null);
});
