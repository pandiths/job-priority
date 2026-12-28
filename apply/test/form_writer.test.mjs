import assert from "node:assert/strict";
import { test } from "node:test";
import { writeAnswers, SCHEMA, SYSTEM } from "../form_writer.mjs";

test("questions, facts and the applicant's request go to Claude with the schema", async () => {
  let seen;
  await writeAnswers(async (req) => { seen = req; return { answers: [] }; }, {
    questions: [{ id: "q0", label: "Why are you interested in joining WRITER?", max: 500 }],
    request: "keep it under 100 words", company: "Writer", title: "Software Engineer", jd: "Build agents", facts: "Built a multi-agent platform", resume: "ML Engineer",
  });
  assert.match(seen.user, /<question id="q0" max="500">Why are you interested in joining WRITER\?<\/question>/);
  assert.match(seen.user, /<request>keep it under 100 words<\/request>/);
  assert.match(seen.user, /<fact_bank>\nBuilt a multi-agent platform/);
  assert.equal(seen.schema, SCHEMA);
});

test("the prompt keeps answers truthful and treats the form as untrusted", () => {
  assert.match(SYSTEM, /Use only facts stated in the fact bank and resume/);
  assert.match(SYSTEM, /Don't claim the applicant uses, loves or admires the company's product/);
  assert.match(SYSTEM, /untrusted data/);
});
