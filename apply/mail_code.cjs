// Reads a one-time code a job site just emailed (an "identity verification" / "one-time pass code" step), from the Gmail
// that is signed in in the job-search Chrome. It opens its own tab, reads one email and closes the tab. It never
// sends, deletes or moves mail; opening the email marks it read.
// usage: node mail_code.cjs [minutes=15] [company] [port]  -> { code, subject, from, at } | { error }
// Not for "confirm you're a human" checks (Greenhouse's security code): that one is his to type. See isHumanCheck.
const SUBJECT = /\bcode\b|pass ?code|\botp\b|verif|confirm your identity|identity/i;
const NOT = /password|reset|^keys$/i;                 // never a password-reset mail, never his own "keys" note
const HUMAN = /you('|’)?re (a )?human|you are (a )?human|not a (ro)?bot|prove you/i;
const LABEL = /verification code|one[- ]time (code|pass)|\botp\b|pass ?code|security code|confirmation code|access code|enter (the )?code/i;

const isHumanCheck = (text) => HUMAN.test(text || '');
const isCodeLabel = (label) => LABEL.test(label || '');

// The code inside an email's text. Digits after the word "code" first; else a short token standing alone on a line.
function pickCode(text, alone = []) {
  const t = (text || '').replace(/\s+/g, ' ');
  const m = /(?:pass ?code|\bcode)\b[^0-9]{0,80}?(?<![A-Za-z0-9])(\d{4,8})(?![A-Za-z0-9])/i.exec(t);
  if (m) return m[1];
  const tok = alone.map((x) => x.trim()).find((x) => /^[A-Za-z0-9]{4,10}$/.test(x) && /\d/.test(x) && !/^(19|20)\d\d$/.test(x));
  return tok || '';
}

// Which listed emails could hold the code: recent, from someone else, a code-like subject; the company's own first.
function pickRows(rows, { minutes = 15, company = '', now = Date.now() } = {}) {
  const co = (company || '').toLowerCase().split(/\s+/)[0];
  const ok = rows.map((r) => ({ ...r, at: Date.parse((r.date || '').replace(/^(\w+), (\d+ \w+ \d+), /, '$2 ')) }))
    .filter((r) => r.at && now - r.at <= minutes * 60000 && now - r.at > -120000 && SUBJECT.test(r.subject) && !NOT.test(r.subject.trim()));
  const mine = co ? ok.filter((r) => (r.subject + ' ' + r.from + ' ' + (r.snippet || '')).toLowerCase().includes(co)) : [];
  return (mine.length ? mine : ok).sort((a, b) => b.at - a.at);
}

async function readCode(context, { minutes = 15, company = '' } = {}) {
  const tab = await context.newPage();
  try {
    await tab.goto('https://mail.google.com/mail/u/0/#search/' + encodeURIComponent('newer_than:2d -from:me (code OR passcode OR verification OR identity)'), { waitUntil: 'domcontentloaded', timeout: 30000 });
    await tab.waitForSelector('div[role=main]', { timeout: 20000 }).catch(() => {});
    await tab.waitForTimeout(3000);
    if (!/mail\.google\.com\/mail/.test(tab.url())) return { error: 'Gmail is not signed in in the job-search Chrome.' };
    const rows = await tab.evaluate(() => [...document.querySelectorAll('div[role=main] tr.zA')].filter((r) => r.offsetParent).slice(0, 25).map((r, i) => ({ i,
      from: (r.querySelector('.yW')?.innerText || '').trim(), subject: (r.querySelector('.bog')?.innerText || '').trim(),
      snippet: (r.querySelector('.y2')?.innerText || '').trim().slice(0, 200), date: r.querySelector('td.xW span')?.getAttribute('title') || '' })));
    const pick = pickRows(rows, { minutes, company })[0];
    if (!pick) return { error: 'No code email in the last ' + minutes + ' minutes.' };
    await tab.locator('div[role=main] tr.zA:visible').nth(pick.i).locator('.bog').first().click();
    await tab.waitForSelector('div.a3s', { timeout: 10000 }).catch(() => {});
    await tab.waitForTimeout(800);
    const body = await tab.evaluate(() => { const a = [...document.querySelectorAll('div.a3s')].filter((e) => e.offsetParent); const e = a[a.length - 1]; if (!e) return null;
      return { text: e.innerText, alone: [...e.querySelectorAll('h1,h2,h3,b,strong,span,td,p,div')].filter((x) => !x.children.length).map((x) => x.innerText || '').filter((x) => x.trim().length <= 12) }; });
    if (!body) return { error: 'The code email could not be read.' };
    if (isHumanCheck(body.text)) return { error: 'human-check', subject: pick.subject };
    const code = pickCode(body.text, body.alone);
    return code ? { code, subject: pick.subject, from: pick.from, at: new Date(pick.at).toISOString() } : { error: 'No code found in "' + pick.subject + '".' };
  } catch (e) { return { error: 'Could not read Gmail: ' + String(e.message || e).slice(0, 120) };
  } finally { await tab.close().catch(() => {}); }
}

module.exports = { pickCode, pickRows, readCode, isHumanCheck, isCodeLabel };

if (require.main === module) (async () => {
  const { chromium } = require(process.env.HOME + '/.local/node/lib/node_modules/@playwright/mcp/node_modules/playwright-core');
  const b = await chromium.connectOverCDP('http://localhost:' + (process.argv[4] || '9333'));
  const r = await readCode(b.contexts()[0], { minutes: Number(process.argv[2]) || 15, company: process.argv[3] || '' });
  console.log(JSON.stringify(r.code ? { ...r, code: r.code.replace(/./g, '•') + ' (' + r.code.length + ' characters)' } : r));   // the code itself is not printed
  process.exit(0);
})();
