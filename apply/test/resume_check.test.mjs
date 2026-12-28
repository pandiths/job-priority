import test from "node:test";
import assert from "node:assert/strict";
process.env.JR_NAME = "Skanda_Pandith"; // the fixtures below use this applicant name
const { resumeStatus } = await import("../resume_check.mjs");

const PDF = "/x/output/UberSoftwareEngineerIIBack/Skanda_Pandith_Resume_UberSoftwareEngineerIIBack.pdf";

test("the tailored resume is recognised, whatever the case (Lever upper-cases names)", () => {
  assert.equal(resumeStatus(["SKANDA_PANDITH_RESUME_UBERSOFTWAREENGINEERIIBACK.PDF"], PDF).status, "ours");
  assert.equal(resumeStatus(["Skanda_Pandith_CoverLetter_X.pdf", "Skanda_Pandith_Resume_UberSoftwareEngineerIIBack.pdf"], PDF).status, "ours");
});

test("the short upload name counts as ours", () => {
  assert.equal(resumeStatus(["Skanda_Pandith_Resume.pdf"], PDF).status, "ours");
});

test("Uber, 2026-12-13: an old resume on the form is not ours", () => {
  const r = resumeStatus(["8294749_Skanda_Pandith_Mysore_Girish_Pandith_4969363_202604180148_Resume.pdf"], PDF);
  assert.equal(r.status, "other");
  assert.equal(r.found.length, 1);
});

test("another job's tailored resume is not ours", () => {
  assert.equal(resumeStatus(["Skanda_Pandith_Resume_StripeDesignEngineer.pdf"], PDF).status, "other");
});

test("no resume file on the page, or only a cover letter", () => {
  assert.equal(resumeStatus([], PDF).status, "none");
  assert.equal(resumeStatus(["Skanda_Pandith_CoverLetter_Uber.pdf", "privacy_policy.pdf"], PDF).status, "none");
});
