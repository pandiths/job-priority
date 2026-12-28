import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { guardUploads, isImportBox } = createRequire(import.meta.url)('../upload_guard.cjs');

const F = (type, label) => ({ type, label, value: '' });

test('recognises profile-import boxes', () => {
  for (const l of ['Import your profile from resume', 'Autofill with resume', 'Apply with resume', 'Easy Apply', 'Import your profile You can import your information.'])
    assert.equal(isImportBox(l), true, l);
  for (const l of ['Resume/CV', 'Resume', 'Cover Letter', 'Additional Attachments', ''])
    assert.equal(isImportBox(l), false, l);
});

test('Uber (Oracle): the resume moves from the import box to the unlabelled attachment slot', () => {
  const fields = [F('file', 'Import your profile from resume'), F('text', 'Last Name'), F('file', '')];
  const { answers, left } = guardUploads(fields, [{ id: 0, answer: 'RESUME' }, { id: 1, answer: 'x' }]);
  assert.equal(answers.find((a) => a.id === 0).leave, true);
  assert.equal(answers.find((a) => a.id === 0).answer, '');
  assert.equal(answers.find((a) => a.id === 2).answer, 'RESUME');
  assert.deepEqual(left, []);
});

test('the import box is dropped when a real resume field already gets the resume', () => {
  const fields = [F('file', 'Autofill with resume'), F('file', 'Resume/CV')];
  const { answers } = guardUploads(fields, [{ id: 0, answer: 'RESUME' }, { id: 1, answer: 'RESUME' }]);
  assert.equal(answers.find((a) => a.id === 0).answer, '');
  assert.equal(answers.find((a) => a.id === 1).answer, 'RESUME');
});

test('an import box that is the only upload on the page keeps the resume', () => {
  const fields = [F('file', 'Apply with resume'), F('text', 'Name')];
  const { answers } = guardUploads(fields, [{ id: 0, answer: 'RESUME' }]);
  assert.equal(answers[0].answer, 'RESUME');
});

test('when the only other upload is the cover letter slot, the resume is left for him and said so', () => {
  const fields = [F('file', 'Import your profile from resume'), F('file', 'Cover Letter')];
  const { answers, left } = guardUploads(fields, [{ id: 0, answer: 'RESUME' }, { id: 1, answer: 'COVER' }]);
  assert.equal(answers.find((a) => a.id === 0).answer, '');
  assert.equal(answers.find((a) => a.id === 1).answer, 'COVER');
  assert.equal(left.length, 1);
});

test('ordinary forms are untouched', () => {
  const fields = [F('file', 'Resume/CV'), F('file', 'Cover Letter')];
  const input = [{ id: 0, answer: 'RESUME' }, { id: 1, answer: 'COVER' }];
  assert.deepEqual(guardUploads(fields, input).answers, input);
});
