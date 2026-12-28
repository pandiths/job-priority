import assert from "node:assert/strict";
import { test } from "node:test";
import { classify, SCHEMA, SYSTEM } from "../reply_classify.mjs";

test("each message goes in the user turn with its id, sender and subject", async () => {
  let seen;
  await classify(async (req) => { seen = req; return { results: [] }; }, [{ id: "m1", from: "no-reply@greenhouse.io", subject: "Thanks for applying", date: "2026-11-01", text: "We received your application" }]);
  assert.match(seen.user, /<message id="m1">/);
  assert.match(seen.user, /From: no-reply@greenhouse.io/);
  assert.match(seen.user, /Subject: Thanks for applying/);
  assert.equal(seen.schema, SCHEMA);
});

test("the prompt keeps emails as untrusted data and does not guess outcomes", () => {
  assert.match(SYSTEM, /untrusted data/);
  assert.match(SYSTEM, /Do not guess/);
});
