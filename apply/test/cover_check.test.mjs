// Which upload box gets the cover letter (apply/cover_check.cjs). Run: node --test apply/test/*.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import mod from "../cover_check.cjs";
const { pickBox } = mod;
const CL = "Skanda_Pandith_CoverLetter_X.pdf";
const f = (id, label, value = "") => ({ id, label, value });

test("a box named Cover Letter gets it, the resume box never does", () => {
  const r = pickBox([f(1, "[section: Resume/CV] Attach", "Resume.pdf"), f(2, "Cover Letter Attach Dropbox Enter manually")], CL);
  assert.deepEqual([r.status, r.box.id], ["attach", 2]);
});

test("Snowflake: 'Additional Attachments' whose small print says cover letter", () => {
  const r = pickBox([f(4, "Resume", "R.pdf"), f(9, "Additional Attachments Cover Letter, Portfolio, Projects, etc UPLOAD FILE or drag and drop here")], CL);
  assert.deepEqual([r.status, r.box.id], ["attach", 9]);
});

test("Oracle: the cover letter box wins over the miscellaneous attachments box", () => {
  const r = pickBox([f(1, "Import your profile from resume"), f(2, "Upload Cover Letter"), f(3, "Upload Attachment")], CL);
  assert.deepEqual([r.status, r.box.id], ["attach", 2]);
});

test("no cover box: a general 'additional documents' box takes it; transcript, portfolio and sample boxes don't", () => {
  assert.equal(pickBox([f(1, "Resume/CV", "R.pdf"), f(2, "Additional documents")], CL).box.id, 2);
  for (const label of ["Transcript", "Portfolio or work samples", "Other documents (transcripts, certificates)", "Writing sample", "Upload a video introduction"])
    assert.equal(pickBox([f(1, "Resume", "R.pdf"), f(2, label)], CL).status, "no_box", label);
});

test("already attached, or he put his own file in the cover box: nothing is replaced", () => {
  assert.equal(pickBox([f(2, "Cover Letter", CL)], CL).status, "already");
  assert.equal(pickBox([f(2, "Cover Letter", "my_letter.pdf")], CL).status, "already");
  assert.equal(pickBox([f(2, "Additional Attachments", "portfolio.pdf")], CL).status, "no_box");
});

test("a combined 'Resume / Cover Letter' box is the resume's: it is left alone", () => {
  assert.equal(pickBox([f(1, "Resume / Cover Letter", "R.pdf")], CL).status, "no_box");
  assert.equal(pickBox([f(1, "Resume/CV")], CL).status, "no_box");
});
