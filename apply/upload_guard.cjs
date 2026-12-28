// Keeps the resume out of a site's "import your profile from resume" box.
// That box is not where the application's resume goes: the site reads the file, rebuilds the page and writes its own
// guesses into the form. On Uber's Oracle form (2026-12-13) each fill added parsed job entries to the saved profile
// and the page rebuilt under the filler, while the application's own resume slot kept an old file.
// Pure: takes the scanned fields and Claude's answers, returns the answers to use and lines for "needs you".
const IMPORT = /import (your |my )?(profile|resume|cv|information|details)|profile from (your |a )?(resume|cv)|auto-?fill|pre-?fill|apply with|easy apply|parse (your |my )?(resume|cv)|upload (a |your )?resume to (auto|pre)/i;
const RESUME_SLOT = /resume|\bcv\b|curriculum|attach|document|upload|file/i;

const isImportBox = (label) => IMPORT.test(label || '');

function guardUploads(fields, answers) {
  const out = answers.map((a) => ({ ...a })), left = [];
  const files = fields.map((f, i) => i).filter((i) => fields[i] && fields[i].type === 'file');
  for (const a of out) {
    const f = fields[a.id];
    if (!f || f.type !== 'file' || a.answer !== 'RESUME' || !isImportBox(f.label)) continue;
    const others = files.filter((i) => i !== a.id);
    if (!others.length) continue; // the only place on the page to give a resume: it goes with the application
    a.answer = ''; a.leave = true; a.reason = 'profile-import box: the resume goes in the application\'s own upload';
    const taken = (i) => out.some((b) => b.id === i && (b.answer === 'RESUME' || b.answer === 'COVER'));
    if (others.some((i) => out.some((b) => b.id === i && b.answer === 'RESUME'))) continue; // already going to the right slot
    const slot = others.find((i) => !taken(i) && !isImportBox(fields[i].label) && (!fields[i].label || RESUME_SLOT.test(fields[i].label)));
    if (slot === undefined) { left.push('Resume (this page only offered a profile-import upload that Radar may use; attach the tailored resume yourself)'); continue; }
    const b = out.find((x) => x.id === slot);
    if (b) { b.answer = 'RESUME'; b.leave = false; b.reason = ''; } else out.push({ id: slot, answer: 'RESUME', leave: false });
  }
  return { answers: out, left };
}

module.exports = { guardUploads, isImportBox };
