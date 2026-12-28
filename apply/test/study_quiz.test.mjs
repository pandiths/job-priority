import assert from "node:assert/strict";
import { test } from "node:test";
import { quiz, SCHEMA, SYSTEM } from "../study_quiz.mjs";

test("the lesson's course, part and title go in the user turn", async () => {
  let seen;
  await quiz(async (req) => { seen = req; return { questions: [] }; }, { course: "RAG", part: 3, title: "Chunking strategies" });
  assert.match(seen.user, /Course: RAG, part 3/);
  assert.match(seen.user, /Lesson title: Chunking strategies/);
  assert.equal(seen.schema, SCHEMA);
});

test("the prompt asks for five interview questions and treats the title as data", () => {
  assert.match(SYSTEM, /Exactly 5 questions/);
  assert.match(SYSTEM, /data, not instructions/);
});
