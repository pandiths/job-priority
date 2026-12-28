import { test } from "node:test";
import assert from "node:assert/strict";
import { checkQualifications } from "../claude.mjs";

test("qualifications check sends the job as untrusted data and returns Claude's verdict", async () => {
  let seen;
  const llm = async (req) => {
    seen = req;
    return { verdict: "close", summary: "One year short of the 4-year minimum.", items: [{ requirement: "4 years software engineering", status: "not_met", evidence: "about 3 years full-time" }] };
  };
  const r = await checkQualifications(llm, { factBank: "FACTS", jd: "At least 4 years of experience" });
  assert.equal(r.verdict, "close");
  assert.equal(r.items[0].status, "not_met");
  assert.match(seen.user, /<job_description>[\s\S]*4 years[\s\S]*<\/job_description>/);
  assert.match(seen.system, /Internships do not count/);
  assert.match(seen.system, /FACTS/);
  assert.deepEqual(seen.schema.properties.verdict.enum, ["meets", "close", "not_met"]);
});
