import { test } from "node:test";
import assert from "node:assert/strict";
import { expectedAnswer } from "../visa_check.mjs";

// Real question wordings from Intel, Salesforce, Snap, Equifax and others (2026-11), with Skanda's standing answers.
// null = not a visa question, or one left for him on purpose (clearance, embargoed countries, attestations).
const CASES = [
 [
  "Do you have the unrestricted right to work in the country to which you're applying? (You must answer “No” if you are on any visa or possess any government issued work authorization document that has an expiration date; you should answer “Yes” if you have DACA or TPS authorization in the US)*",
  "No"
 ],
 [
  "Will you now or could you in the future require sponsorship to obtain work authorization or to transfer or extend your current visa? (You must answer “Yes” if your current visa is tied to your spouse or partner’s visa.)*",
  "Yes"
 ],
 [
  "Are you currently or have you in the past been debarred, suspended, proposed for debarment or declared ineligible for award of a contract by any federal agency?*",
  null
 ],
 [
  "As a U.S. company that exports software ... Are you a citizen, national or permanent resident of Iran, Cuba, North Korea or Syria?*",
  null
 ],
 [
  "I attest/confirm that I have no post-government employment restrictions currently applicable to me",
  null
 ],
 [
  "I acknowledge that I have read, reviewed and answered the above questions truthfully and accurately.",
  null
 ],
 [
  "Are you currently on an H-4, L-2 or other spousal / dependent visa?",
  "No"
 ],
 [
  "Is your work authorization tied to your spouse's visa (H-4 EAD)?",
  "No"
 ],
 [
  "Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)?",
  "Yes"
 ],
 [
  "Are you legally authorized to work in the United States?",
  "Yes"
 ],
 [
  "Are you able to work in the US without the need for visa sponsorship?",
  "No"
 ],
 [
  "9)* Export Control: Are you a U.S. citizen or national, lawful permanent resident, or have been approved for refugee or asylee status by the U.S. Government?",
  "No"
 ],
 [
  "11a)* Are you now, or have you in the past, been on a J-1 or J-2 exchange visitor’s visa?",
  "No"
 ],
 [
  "11b)* Was your I-140 approved more than 180 days ago?",
  "No"
 ],
 [
  "Are you a citizen of India?",
  null
 ],
 [
  "A “U.S. person” is a citizen, legal permanent resident, or legal temporary resident (i.e., a refugee or asylee) of the United States. Which of the following best describes your “U.S. person” status?",
  null
 ],
 [
  "Are you a citizen of the country where this job is located?",
  null
 ],
 [
  "Are you a US citizen?",
  "No"
 ],
 [
  "Are you able to obtain a U.S. security clearance? Are you a U.S. citizen?",
  null
 ],
 [
  "Are you a citizen of India?",
  null
 ]
];

for (const [q, want] of CASES) test(`visa read-back: ${q.slice(0, 70)}`, () => assert.equal(expectedAnswer(q), want));

import { answerStatus } from "../visa_check.mjs";

test("a Yes that claims citizenship or a green card is wrong for an F-1 OPT holder", () => {
  assert.equal(answerStatus("Yes - I have US work authorization as a Citizen or US Permanent Resident / Green Card Holder", "Yes"), "wrong");
  assert.equal(answerStatus("Yes - I have US work authorization via a non-immigrant visa (e.g. F-1, H-1B, L-1, TN)", "Yes"), "ok");
  assert.equal(answerStatus("Yes", "Yes"), "ok");
  assert.equal(answerStatus("Yes, I am not a citizen or permanent resident and will need sponsorship", "Yes"), "ok");
  assert.equal(answerStatus("No", "Yes"), "wrong");
  assert.equal(answerStatus("", "Yes"), "blank");
});

test("an answer that says no sponsorship is needed is wrong even when it starts with Yes (Temporal, 2026-12-13)", () => {
  assert.equal(answerStatus("Yes, and I will not require sponsorship now or in the future", "Yes"), "wrong");
  assert.equal(answerStatus("Yes, I am authorized to work without sponsorship", "Yes"), "wrong");
  assert.equal(answerStatus("Yes - I don't need sponsorship", "Yes"), "wrong");
  assert.equal(answerStatus("Yes, but I will require sponsorship now or in the future to maintain work authorization", "Yes"), "ok");
  assert.equal(answerStatus("Yes, I will require H-1B visa sponsorship.", "Yes"), "ok");
  assert.equal(answerStatus("Yes, I am not a citizen or permanent resident and will need sponsorship", "Yes"), "ok");
});

test("a sponsorship question that mentions green card sponsorship still expects Yes (Numeric, 2026-12-13)", () => {
  assert.equal(expectedAnswer("Will you now or in the future require US visa sponsorship (H1B Visa, etc.) Please note we will provide green card sponsorship to any eligible engineer"), "Yes");
  assert.equal(expectedAnswer("Are you a U.S. citizen or green card holder?"), "No");
});

test("a named visa that is not his is wrong, F-1 OPT is ok", () => {
  assert.equal(answerStatus("Yes, Netherlands Highly Skilled Migrant Visa", "Yes"), "wrong");
  assert.equal(answerStatus("Yes, USMCA Professional (TN) Visa (USA)", "Yes"), "wrong");
  assert.equal(answerStatus("Yes, F-1 Visa OPT (USA)", "Yes"), "ok");
  assert.equal(answerStatus("Yes, but I may require employer sponsorship in the future.", "Yes"), "ok");
  assert.equal(answerStatus("Yes", "Yes"), "ok");
});

test("a sponsorship question that lists I-140 as an example still expects Yes (Ingram Micro, 2026-12-17)", () => {
  assert.equal(expectedAnswer("Will you now or in the future require sponsorship for an immigration-related employment benefit (i.e.: H-1B visa, F-1 CPT/STEM OPT, O-1 visa petition, an E-3 visa petition, TN visa, I-140 portability or adjustment of status portability)?*"), "Yes");
  assert.equal(expectedAnswer("11b)* Was your I-140 approved more than 180 days ago?"), "No");
});
