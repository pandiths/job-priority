import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { pickCode, pickRows, isHumanCheck, isCodeLabel } = createRequire(import.meta.url)('../mail_code.cjs');

test('reads the digits after the word code', () => {
  assert.equal(pickCode('Please confirm your identity using this one-time pass code: 288763 Note: This code will expire in 10 minutes. 1725 3rd St., San Francisco, CA 94158'), '288763');
  assert.equal(pickCode('Your verification code is 4821. It expires soon.'), '4821');
});
test('a year or a zip code alone is not a code', () => {
  assert.equal(pickCode('Thank you for applying in 2026. Our office: CA 94158.', ['2026']), '');
});
test('a token standing alone is used when no digits follow the word code', () => {
  assert.equal(pickCode('Use the value below to continue.', ['Hello', 'aB3x9Q2k']), 'aB3x9Q2k');
});
test('only recent code emails count, the company first, never a password reset or the keys note', () => {
  const now = Date.parse('29 Nov 2026 20:30');
  const rows = [
    { i: 0, from: 'Oracle Talent', subject: 'Your Oracle identity verification', date: 'Sun, 29 Nov 2026, 20:28' },
    { i: 1, from: 'Uber Talent', subject: 'Confirm your identity', date: 'Sun, 29 Nov 2026, 20:25' },
    { i: 2, from: 'Uber', subject: 'Reset your password code', date: 'Sun, 29 Nov 2026, 20:29' },
    { i: 3, from: 'Ford', subject: 'Confirm your identity', date: 'Sun, 29 Nov 2026, 19:00' },
    { i: 4, from: 'me', subject: 'keys', date: 'Sun, 29 Nov 2026, 20:29' },
  ];
  assert.deepEqual(pickRows(rows, { minutes: 15, now }).map((r) => r.i), [0, 1]);
  assert.deepEqual(pickRows(rows, { minutes: 15, company: 'Uber Technologies', now }).map((r) => r.i), [1]);
});
test('a human check is recognised and a code box is recognised', () => {
  assert.ok(isHumanCheck("enter the 8-character code to confirm you're a human."));
  assert.ok(!isHumanCheck('Enter the one-time pass code we emailed you.'));
  assert.ok(isCodeLabel('One-time pass code') && isCodeLabel('Verification code *') && !isCodeLabel('Zip code') && !isCodeLabel('Country code'));
});
