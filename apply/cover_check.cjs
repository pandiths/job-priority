// Makes sure the cover letter is on the open application form (Skanda, 2026-11-17: on every form, never left out).
// Reads the tab's upload boxes with the fillers' own form scanner (extension/filler.js), in every frame. When a box
// takes a cover letter and holds no file, it attaches the prepared PDF there and reads the box back.
// usage: node cover_check.cjs <url piece | tid:<tab id>> <cover letter pdf> [port] [--dry]   (--dry only reports the box)
//   -> { status: attached | pasted | already | no_box | failed | no_file | error, box, file, boxes }
// A form with no such upload box but an empty text box that asks for a cover letter (Lever's "Additional information":
// "Add a cover letter or anything else you want to share") gets the letter's text instead.
// It sets one file input or one text box at most. It never clicks anything, so it cannot submit.
const fs = require('fs');
const path = require('path');

const RESUME = /\bresum[eé]s?\b|\bcv\b|curriculum vitae/i;
const COVER = /cover\s*-?\s*letter|\bcover\b|motivation(al)? letter|letter of (interest|motivation|intent)/i;
const EXTRA = /additional|other (document|file|attachment)|supporting|supplement|miscellaneous|anything else|\battachments?\b/i;
const NOT_EXTRA = /transcript|portfolio|work sample|writing sample|code sample|video|photo|headshot|certificat|licen[cs]e|passport|\bvisa\b|\bid\b|reference|recommendation|profile from|import/i;
const split = (label) => { const m = /^\[section:([^\]]*)\]\s*/.exec(label || ''); return { hint: m ? m[1] : '', own: (label || '').slice(m ? m[0].length : 0) }; };

// Which upload box gets the cover letter. Pure, so it can be tested.
//   files: [{ id, label, value }] (value = name of the file the box already holds, or "")
function pickBox(files, coverName) {
  const boxes = files.map((f) => {
    const { hint, own } = split(f.label);
    const cover = (COVER.test(own) && !(RESUME.test(own) && !/additional|attachment/i.test(own))) || (!RESUME.test(own) && COVER.test(hint) && !RESUME.test(hint));
    const extra = !cover && !RESUME.test(own) && EXTRA.test(own) && !NOT_EXTRA.test(own);
    return { ...f, cover, extra };
  });
  const holding = boxes.find((b) => (b.cover || b.extra) && b.value && b.value === coverName) || boxes.find((b) => b.cover && b.value);
  if (holding) return { status: 'already', box: holding };
  const target = boxes.find((b) => b.cover && !b.value) || boxes.find((b) => b.extra && !b.value);
  return target ? { status: 'attach', box: target } : { status: 'no_box' };
}

// The letter as plain text, from "Dear ..." to the signature (the PDF's name/contact header is dropped).
function letterText(coverPdf) {
  const m = new RegExp(`^${(process.env.JR_NAME || 'Applicant').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}_CoverLetter_(.+)\\.pdf$`).exec(path.basename(coverPdf));
  const html = m && path.join(path.dirname(coverPdf), `CoverLetter_${m[1]}.html`);
  if (!html || !fs.existsSync(html)) return '';
  const t = fs.readFileSync(html, 'utf8').replace(/<style[\s\S]*?<\/style>/gi, '').replace(/<head[\s\S]*?<\/head>/gi, '').replace(/<br\s*\/?>/gi, '\n').replace(/<\/(p|div|h\d|li)>/gi, '\n\n').replace(/<[^>]+>/g, '')
    .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;|&rsquo;/g, "'").replace(/&nbsp;/g, ' ')
    .split('\n').map((l) => l.replace(/[ \t]+/g, ' ').trim()).join('\n').replace(/\n{3,}/g, '\n\n').trim();
  const i = t.search(/^Dear\b/m);
  return i >= 0 ? t.slice(i) : t;
}

async function main(key, cover, port = '9333') {
  const out = (o) => { process.stdout.write(JSON.stringify(o)); process.exit(0); };
  if (!cover || !fs.existsSync(cover)) out({ status: 'no_file' });
  setTimeout(() => out({ status: 'error', error: "The tab didn't answer in time." }), 60000);
  const { chromium } = require(process.env.HOME + '/.local/node/lib/node_modules/@playwright/mcp/node_modules/playwright-core');
  const FILLER = fs.readFileSync(path.join(__dirname, '..', 'extension', 'filler.js'), 'utf8');
  let url = null;
  if (key.startsWith('tid:')) {
    const list = await (await fetch(`http://localhost:${port}/json/list`)).json().catch(() => []);
    url = (list.find((t) => t.id === key.slice(4)) || {}).url;
    if (!url) out({ status: 'error', error: 'No open tab for this job.' });
  }
  let browser;
  try { browser = await chromium.connectOverCDP(`http://localhost:${port}`, { timeout: 8000 }); } catch { out({ status: 'error', error: "The job-search Chrome isn't open." }); }
  const page = browser.contexts()[0].pages().find((p) => (url ? p.url() === url : p.url().includes(key)));
  if (!page) out({ status: 'error', error: 'No open tab for this job.' });
  const scan = async (frame) => (await frame.evaluate(`${FILLER}; window.__jr.scan().fields.filter((f) => f.type === "file").map(({ id, label, value }) => ({ id, label, value }))`).catch(() => [])) || [];
  const name = path.basename(cover);
  const seen = [];
  for (const frame of page.frames()) {
    const files = await scan(frame);
    if (!files.length) continue;
    seen.push(...files.map((f) => ({ label: f.label.slice(0, 90), value: f.value })));
    const pick = pickBox(files, name);
    if (pick.status === 'already') out({ status: 'already', box: pick.box.label.slice(0, 90), file: pick.box.value, boxes: seen });
    if (pick.status !== 'attach') continue;
    if (process.argv.includes('--dry')) out({ status: 'would_attach', box: pick.box.label.slice(0, 90), boxes: seen });  // reads only
    const input = frame.locator(`[data-jr="${pick.box.id}"]`).first();
    try { await input.setInputFiles(cover, { timeout: 15000 }); } catch (e) { out({ status: 'failed', box: pick.box.label.slice(0, 90), error: String(e.message || e).slice(0, 160), boxes: seen }); }
    let ok = false;
    for (let k = 0; k < 16 && !ok; k++) {
      await page.waitForTimeout(750);
      const now = await scan(frame);
      // the page may redraw the box, so find it again by its label; the file name must show in a box that takes it
      ok = now.some((f) => f.value === name && (f.id === pick.box.id || f.label.slice(0, 40) === pick.box.label.slice(0, 40))) || (await frame.evaluate((n) => document.body.innerText.includes(n), name).catch(() => false));
    }
    out({ status: ok ? 'attached' : 'failed', box: pick.box.label.slice(0, 90), file: name, boxes: seen });
  }
  // No upload box takes it: a text box that asks for a cover letter gets the letter's text.
  const text = letterText(cover);
  for (const frame of page.frames()) {
    const boxes = await frame.evaluate(() => [...document.querySelectorAll('textarea')].map((t, i) => {
      const lab = [t.placeholder, t.getAttribute('aria-label'), t.labels && t.labels[0] && t.labels[0].innerText, t.id && (document.querySelector(`label[for="${CSS.escape(t.id)}"]`) || {}).innerText].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
      t.setAttribute('data-jr-cl', i);
      return { i, lab, len: t.value.trim().length, vis: !!(t.offsetParent || t.getClientRects().length), max: t.maxLength };
    })).catch(() => []);
    const box = boxes.find((b) => b.vis && COVER.test(b.lab));
    if (!box) continue;
    if (box.len) out({ status: 'already', box: box.lab.slice(0, 90), file: 'text already in the box', boxes: seen });
    if (!text) out({ status: 'failed', box: box.lab.slice(0, 90), error: 'the cover letter text was not found next to the PDF', boxes: seen });
    if (box.max > 0 && text.length > box.max) out({ status: 'failed', box: box.lab.slice(0, 90), error: `the box takes ${box.max} characters and the letter has ${text.length}`, boxes: seen });
    if (process.argv.includes('--dry')) out({ status: 'would_paste', box: box.lab.slice(0, 90), chars: text.length, boxes: seen });
    const ta = frame.locator(`textarea[data-jr-cl="${box.i}"]`).first();
    try { await ta.fill(text, { timeout: 15000 }); } catch (e) { out({ status: 'failed', box: box.lab.slice(0, 90), error: String(e.message || e).slice(0, 160), boxes: seen }); }
    const kept = (await ta.inputValue().catch(() => '')).trim().length;
    out({ status: kept >= text.length - 5 ? 'pasted' : 'failed', box: box.lab.slice(0, 90), file: path.basename(cover), chars: kept, boxes: seen });
  }
  out({ status: 'no_box', boxes: seen });
}

module.exports = { pickBox, letterText };
if (require.main === module) main(process.argv[2], process.argv[3], process.argv[4] && !process.argv[4].startsWith('--') ? process.argv[4] : '9333').catch((e) => { process.stdout.write(JSON.stringify({ status: 'error', error: String(e.message || e).slice(0, 200) })); process.exit(0); });
