// General form filler behind the app's Fill button, for sites without a dedicated filler. Run through cdp_run.js.
// It drives the job-search Chrome: opens the posting, presses its Apply button, signs in with the Keychain login,
// then on each page injects extension/filler.js (the same form code as the extension), asks Claude for answers
// (apply/answer_form.mjs) and fills them. DOM events are used throughout, so it works while the window is hidden.
// It never presses Submit. Env: GF_URL, GF_RES, GF_COVER, GF_HTML, GF_COMPANY, GF_TITLE, GF_PROFILE.
async (page) => {
  const fs = require('fs'), cp = require('child_process'), path = require('path');
  const RADAR = path.resolve(process.env.GF_RADAR || process.cwd());
  const URL0 = process.env.GF_URL, STATE = path.join(RADAR, 'data', 'fill_tabs.json');
  const FILLER = fs.readFileSync(path.join(RADAR, 'extension', 'filler.js'), 'utf8');
  // Sponsorship and visa questions are answered from the profile only when the applicant opted in (FILL_SPONSOR=1).
  const MC = require(path.join(RADAR, 'apply', 'mail_code.cjs'));
  const UG = require(path.join(RADAR, 'apply', 'upload_guard.cjs'));
  const NEVER = process.env.FILL_SPONSOR === '1' ? /export control|clearance|salary|compensation/i : /sponsor|visa|immigration|work permit|citizen|export control|clearance|salary|compensation/i;
  const NEXT = /^(next|next step|continue|save (and|&) continue|save (and|&) next|proceed)$/i;
  const APPLY = /^(apply|apply now|apply for this (job|position|role)|apply to this (job|position)|start (your )?application|apply online|i'?m interested|apply manually)$/i;
  const LOGIN_URL = /\/(login|signin|sign-in|sign_in|auth)\b/i;
  const out = [], say = (s) => out.push(s);
  const ctx = page.context();
  const W = (ms) => new Promise((r) => setTimeout(r, ms));
  const within = (pr, ms, fallback) => Promise.race([pr, W(ms).then(() => fallback)]);

  // Tabs are remembered by Chrome's target id, which survives sign-in redirects.
  const tid = (x) => within((async () => { try { const c = await ctx.newCDPSession(x); const r = await c.send('Target.getTargetInfo'); await c.detach(); return r.targetInfo.targetId; } catch { return ''; } })(), 3000, '');
  let tabs = {};
  try { tabs = JSON.parse(fs.readFileSync(STATE, 'utf8')); } catch {}
  let p = null;
  if (tabs[URL0]) for (const x of ctx.pages()) if ((await tid(x)) === tabs[URL0]) { p = x; break; }
  p = p || ctx.pages().find((x) => x.url().split('#')[0] === URL0.split('#')[0]);
  // Inside an application (a tab Radar filled before, or after the first form page), later pages are forms
  // even when they hold only questions: SmartRecruiters' "Preliminary questions" has no name, email or resume field.
  let inForm = !!p;
  if (p) say('Reusing the open application tab.');
// The new tab's blank first page is replaced, not navigated away from, so Back can never return the form to about:blank.
  else { p = await ctx.newPage(); await p.evaluate(u => location.replace(u), URL0).catch(() => {}); await p.waitForURL(u => u.href !== 'about:blank', { timeout: 60000 }); await p.waitForLoadState('domcontentloaded'); await W(6000); }

  const profile = fs.readFileSync(process.env.GF_PROFILE, 'utf8') + (process.env.GF_LEARNED || ''); // + answers learned from the reviews
  const resume = fs.readFileSync(process.env.GF_HTML, 'utf8').replace(/<style[\s\S]*?<\/style>/gi, '').replace(/<\/(p|li|h\d|div)>/gi, '\n').replace(/<[^>]+>/g, ' ').replace(/&amp;/g, '&').replace(/[ \t]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  const pdf = (f) => (f && fs.existsSync(f) ? { name: path.basename(f), b64: fs.readFileSync(f).toString('base64') } : null);
  const files = { resume: pdf(process.env.GF_RES), cover: pdf(process.env.GF_COVER) };
  // Some career sites refuse a long file name ("file name is too long" on HPE's Phenom site, 61 characters).
  // The resume goes up under a short, plain name; the file itself is the tailored one.
  if (files.resume && files.resume.name.length > 40) files.resume.name = `${process.env.JR_NAME || 'Applicant'}_Resume.pdf`;
  // A pop-up message from the page (alert) is closed by the browser driver without a trace. Keep what it said:
  // a refused upload or a validation error shows up only there.
  const popups = [];
  const watchDialogs = (pg) => pg.on('dialog', (d) => { popups.push(d.message().replace(/\s+/g, ' ').slice(0, 200)); (d.type() === 'alert' ? d.accept() : d.dismiss()).catch(() => {}); });
  watchDialogs(p);

  // Reads every frame with the extension's form code. Fields get page-wide ids; `where` maps them back.
  const scan = async () => {
    const fields = [], where = [];
    let password = false, embedded = null, loginFrame = null;
    for (const f of p.frames()) {
      // Injected as a CDP expression, which page Content-Security-Policies don't block.
      if (!(await within(f.evaluate(FILLER).then(() => true).catch(() => false), 10000, false))) continue;
      const r = await within(f.evaluate(async () => {
        const s = window.__jr.scan();
        if (!s.password) s.fields = await window.__jr.comboOptions(s.fields);
        return { ...s, href: location.href };
      }).catch(() => null), 30000, null);
      if (!r) continue;
      if (r.password) { password = true; loginFrame = loginFrame || f; }
      if (f !== p.mainFrame() && r.fields.length > 2 && /^https?:/.test(r.href)) embedded = r.href;
      for (const x of r.fields) { where.push({ f, id: x.id }); fields.push({ ...x, id: fields.length }); }
    }
    const captcha = await p.evaluate(() => [...document.querySelectorAll('iframe')].some((f) => /recaptcha|hcaptcha|turnstile|challenges\.cloudflare/.test(f.src))).catch(() => false);
    return { fields, where, password, embedded, loginFrame, captcha };
  };

  // Presses the most specific Apply link or button on a posting page, never menu links or a filled form's button.
  // linksOnly: press only a link that leads to another address, never a button (on a short page a button that
  // says "Apply" could be the form's own submit).
  const openForm = async (linksOnly = false) => {
    const before = p.url(), had = new Set(ctx.pages());
    const label = await p.evaluate(([src, linksOnly]) => {
      const re = new RegExp(src, 'i'), t = (e) => e.innerText.replace(/\s+/g, ' ').trim();
      const c = [...document.querySelectorAll(linksOnly ? 'a[href]' : 'a, button, [role=button]')].filter((e) => {
        if (linksOnly && (!/^https?:/.test(e.href) || e.href.split('#')[0] === location.href.split('#')[0])) return false;
        if (!e.getBoundingClientRect().height || !re.test(t(e)) || e.closest('nav, header, footer, [role=navigation], [role=menu]')) return false;
        const form = e.closest('form');
        return !(form && form.querySelectorAll('input:not([type=hidden]), textarea').length > 2);
      });
      c.sort((a, b) => t(b).length - t(a).length);
      if (!c[0]) return null;
      c[0].click();
      return t(c[0]);
    }, [APPLY.source, linksOnly]).catch(() => null);
    if (!label) return false;
    // The form may open in a new tab, sometimes several seconds later.
    for (let i = 0; i < 12; i++) { await W(1000); const np = ctx.pages().find((x) => !had.has(x)); if (np) { p = np; watchDialogs(p); break; } if (p.url() !== before) break; }
    await p.waitForLoadState('domcontentloaded').catch(() => {}); await W(4000);
    say(`Opened the application from "${label}"${p.url() !== before ? ' (' + p.url().slice(0, 90) + ')' : ''}.`);
    return true;
  };

  const login = async (f) => {
    const raw = cp.execFileSync('security', ['find-generic-password', '-s', 'jobsearch-apply', '-g'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
    const email = (raw.match(/"acct"<blob>="([^"]+)"/) || [])[1];
    const password = cp.execFileSync('security', ['find-generic-password', '-s', 'jobsearch-apply', '-w'], { encoding: 'utf8' }).replace(/\n$/, '');
    return f.evaluate((c) => window.__jr.login(c), { email, password });
  };

  const pressNext = () => p.evaluate((src) => {
    const re = new RegExp(src, 'i');
    const b = [...document.querySelectorAll('button, [role=button], input[type=button]')].reverse().find((e) => e.getBoundingClientRect().height > 0 && !e.disabled && re.test((e.innerText || e.value || '').replace(/\s+/g, ' ').trim()));
    if (b) b.click();
    return !!b;
  }, NEXT.source).catch(() => false);
  const hasNext = () => p.evaluate((src) => { const re = new RegExp(src, 'i'); return [...document.querySelectorAll('button, [role=button], input[type=button]')].some((e) => e.getBoundingClientRect().height > 0 && re.test((e.innerText || e.value || '').replace(/\s+/g, ' ').trim())); }, NEXT.source).catch(() => false);

  let filledTotal = 0, applyClicks = 0, logins = 0, lastSig = '', embeddedOpened = false;
  for (let pg = 0; pg < 10; pg++) {
    const s = await scan();
    // A page counts as an application form when it asks for a resume, name, email or phone.
    const isForm = s.fields.some((x) => x.type === 'file' || /e-?mail|first name|last name|full name|legal name|phone/i.test(x.label)) || (inForm && !s.password && s.fields.length >= 2);
    if (isForm) inForm = true;
    const onLogin = s.password || LOGIN_URL.test(p.url());
    if (onLogin && s.fields.length < 6) {
      if (logins++ || !s.loginFrame) { say('!! This site wants you to sign in or create an account. Do that in the open tab, then press Continue filling.'); break; }
      const msg = await login(s.loginFrame).catch((e) => 'Could not use the saved login: ' + e.message.split('\n')[0]);
      say(msg);
      if (!/^Signed in/.test(msg)) { say('!! Finish signing in or creating the account in the open tab, then press Continue filling.'); break; }
      await W(8000); continue;
    }
    if (!isForm && applyClicks < 2 && (await openForm())) { applyClicks++; continue; }
    // A posting page can carry one stray box (a job-alert email sign-up) that looks like a form. With nothing empty
    // to answer and an Apply link to another address on the page, the real form is behind that link.
    if (isForm && applyClicks < 2 && s.fields.length < 3 && !s.fields.some((x) => !x.value || x.type === 'file') && (await openForm(true))) { applyClicks++; inForm = false; continue; }
    if (!isForm) { say('!! No application form found on the page. Open the form in the tab, then press Continue filling.'); break; }
    // Forms inside another site's frame are opened in this tab directly, so later pages and Next work normally.
    if (s.embedded && !embeddedOpened) { embeddedOpened = true; say('The form is embedded from ' + new URL(s.embedded).host + '; opened it directly.'); await p.goto(s.embedded, { waitUntil: 'domcontentloaded', timeout: 60000 }); await W(5000); continue; }
    const sig = s.fields.map((x) => x.label).join('|');
    if (sig === lastSig) { say('?? The page did not move on after Next. Check the messages on the form.'); break; }
    lastSig = sig;

    const res = cp.spawnSync(process.execPath, [path.join(RADAR, 'apply', 'answer_form.mjs')], { input: JSON.stringify({ fields: s.fields, profile, resume, company: process.env.GF_COMPANY, title: process.env.GF_TITLE }), encoding: 'utf8', timeout: 300000, cwd: RADAR });
    let ans;
    try { ans = JSON.parse(res.stdout); } catch { ans = { error: (res.stderr || '').slice(-300) || 'no answer' }; }
    if (ans.error) { say('!! Claude could not answer the form: ' + ans.error); break; }

    // The resume never goes into a "import your profile from resume" box when the page has its own upload (upload_guard.cjs).
    const guarded = UG.guardUploads(s.fields, ans.answers);
    ans.answers = guarded.answers;
    const left = [...guarded.left], perFrame = new Map();
    // A box for a one-time code the site emailed (an identity / email check). Claude has no answer for it; see below.
    const codeIdx = s.fields.map((x, k) => k).filter((k) => !s.fields[k].value && /^(text|number|tel)$/.test(s.fields[k].type) && MC.isCodeLabel(s.fields[k].label));
    for (const a of ans.answers) {
      const fld = s.fields[a.id];
      if (!fld || fld.value || codeIdx.includes(a.id)) continue;
      if (NEVER.test(fld.label) || a.leave || (!a.answer && !(a.choices || []).length)) { if (fld.required || NEVER.test(fld.label)) left.push(`${fld.label || fld.type}${a.reason ? ' (' + a.reason + ')' : ''}`); continue; }
      const w = s.where[a.id];
      if (!perFrame.has(w.f)) perFrame.set(w.f, []);
      perFrame.get(w.f).push({ ...a, id: w.id });
    }
    let filled = 0;
    if (codeIdx.length) {
      // The code is read from his own Gmail (signed in in this Chrome) and typed with real keystrokes. A code that a
      // site asks for "to confirm you're a human" (Greenhouse) is a check on automation: Radar never answers that one.
      const lab = s.fields[codeIdx[0]].label || 'Code', pageText = await p.evaluate(() => document.body.innerText.slice(0, 30000)).catch(() => '');
      if (MC.isHumanCheck(pageText) || MC.isHumanCheck(lab)) left.push(`${lab} (this code is the site's check that a person is applying, so Radar does not enter it; copy it from the email yourself)`);
      else {
        let got = null;
        for (let i = 0; i < 7 && !(got && got.code); i++) { if (i) await W(12000); got = await MC.readCode(p.context(), { minutes: 10, company: process.env.GF_COMPANY }); if (got.error && !/^No code email/.test(got.error)) break; }
        const w = s.where[codeIdx[0]];
        if (got && got.code && (await w.f.evaluate((id) => { const e = document.querySelector('[data-jr="' + id + '"]'); if (e) { e.scrollIntoView({ block: 'center' }); e.focus(); } return !!e; }, w.id).catch(() => false))) {
          await p.keyboard.type(got.code, { delay: 90 }); await W(400); filled++;
          say(`Typed the code from the email "${got.subject.slice(0, 80)}".`);
        } else left.push(`${lab} (${got && got.error === 'human-check' ? 'the email says this code confirms a person is applying, so Radar does not enter it' : (got && got.error) || 'the box could not be reached'}; type the code yourself)`);
      }
    }
    // A resume goes up before anything else. Many sites read the file and write their own guesses into the form;
    // doing it first means Radar's answers land last, and anything the site changed is put back.
    const ups = [];
    for (const [f, list] of perFrame) { const fl = list.filter((a) => a.answer === 'RESUME' || a.answer === 'COVER'); if (fl.length) { ups.push([f, fl]); perFrame.set(f, list.filter((a) => !fl.includes(a))); } }
    if (ups.some(([, l]) => l.some((a) => a.answer === 'RESUME'))) {
      for (const [f, list] of ups) { const r = await within(f.evaluate(([l, fl]) => window.__jr.apply(l, fl), [list, files]), 120000, { filled: 0, failed: ['The page stopped responding while uploading.'], keys: [] }); filled += r.filled; left.push(...r.failed); }
      await W(7000);
      const now = await scan().catch(() => null);
      if (now) {
        // The page may have been redrawn: find each field again by its label, in order.
        const used = new Set(), find = (x) => { const i = now.fields.findIndex((y, k) => !used.has(k) && y.label === x.label && y.type === x.type); if (i >= 0) used.add(i); return i; };
        const again = new Map(), put = (i, a) => { const w = now.where[i]; if (!again.has(w.f)) again.set(w.f, []); again.get(w.f).push({ ...a, id: w.id }); };
        const answered = new Map([...perFrame.values()].flat().map((a) => [a.id, a]));
        let changed = 0;
        s.fields.forEach((x, k) => {
          if (x.type === 'file') return;
          const i = find(x); if (i < 0) return;
          const a = [...answered.values()].find((v) => v.id === s.where[k].id && perFrame.get(s.where[k].f)?.includes(v)), nowVal = now.fields[i].value;
          if (a) put(i, { ...a, replace: !!nowVal });
          else if (x.value && nowVal !== x.value && !NEVER.test(x.label) && /^(text|textarea|email|tel|url|number|select)$/.test(x.type)) { changed++; put(i, { answer: x.value, replace: true }); }
        });
        if (changed) say(`The site rewrote ${changed} field${changed === 1 ? '' : 's'} from the resume; put back what was there.`);
        perFrame.clear(); for (const [f, l] of again) perFrame.set(f, l);
      }
    } else for (const [f, list] of ups) perFrame.set(f, [...list, ...(perFrame.get(f) || [])]);
    for (const [f, list] of perFrame) {
      if (!list.length) continue;
      const r = await within(f.evaluate(([l, fl]) => window.__jr.apply(l, fl), [list, files]), 120000, { filled: 0, failed: ['The page stopped responding while filling.'], keys: [] });
      filled += r.filled; left.push(...r.failed);
      // Date boxes need real keystrokes, typed from the first part (month) on.
      for (const k of r.keys || []) {
        if (!(await f.evaluate((id) => { const e = document.getElementById(id); if (e) { e.scrollIntoView({ block: 'center' }); e.focus(); } return !!e; }, k.id).catch(() => false))) continue;
        await p.keyboard.type(k.text, { delay: 80 }); await p.keyboard.press('Tab'); await W(200); filled++;
      }
    }
    // Read the page back. A required field that is still empty is never silent: one that had an answer is typed once
    // more (some sites wipe a field while their own scripts settle), and whatever stays empty is listed for him.
    const stillEmpty = async () => { await W(1500); const now = await scan(); return { now, idx: now.fields.map((x, i) => i).filter((i) => { const x = now.fields[i]; return x.required && !x.value && x.type !== 'file' && !NEVER.test(x.label) && !left.some((l) => l.startsWith(x.label || x.type)); }) }; };
    const answerFor = (x) => ans.answers.find((a) => s.fields[a.id] && s.fields[a.id].label === x.label && s.fields[a.id].type === x.type && !a.leave && (a.answer || (a.choices || []).length));
    let back = await stillEmpty().catch(() => null);
    if (back && back.idx.some((i) => answerFor(back.now.fields[i]))) {
      for (const i of back.idx) {
        const a = answerFor(back.now.fields[i]), w = back.now.where[i];
        if (!a || !w) continue;
        const r = await within(w.f.evaluate(([l, fl]) => window.__jr.apply(l, fl), [[{ ...a, id: w.id }], files]), 60000, { filled: 0, failed: [], keys: [] }).catch(() => ({ filled: 0 }));
        filled += r.filled || 0;
      }
      back = await stillEmpty().catch(() => null);
    }
    for (const i of back ? back.idx : []) { const x = back.now.fields[i]; left.push(`${x.label || x.type} (${answerFor(x) ? 'the page did not keep the answer Radar typed' : 'required, and no answer was given'}; fill it yourself)`); }
    filledTotal += filled;
    say(`Page ${pg + 1}: filled ${filled} of ${s.fields.filter((x) => !x.value).length} empty fields.`);
    for (const l of left) say('?? ' + l.slice(0, 220));
    if (s.captcha) say('?? The page has a CAPTCHA. Solve it before you submit.');
    if (!(await hasNext())) break;
    if (left.length) { say('Stopped before Next: answer the fields above, then press Continue filling.'); break; }
    // Some sites take ten seconds or more to show the next step. Wait until the address or the questions change.
    const urlBefore = p.url();
    await pressNext(); await p.waitForLoadState('domcontentloaded').catch(() => {}); await W(4000);
    for (let i = 0; i < 6 && p.url() === urlBefore; i++) { const s2 = await scan().catch(() => null); if (s2 && s2.fields.map((x) => x.label).join('|') !== sig) break; await W(3000); }
    if (p.url() !== urlBefore) await W(2500);
  }
  tabs[URL0] = await tid(p);
  try { fs.writeFileSync(STATE, JSON.stringify(tabs, null, 1)); } catch {}
  if (!filledTotal && !out.some((l) => l.startsWith('!!'))) say('!! Nothing was filled. Check the open tab.');
  for (const m of [...new Set(popups)]) if (!/success/i.test(m)) say(`?? The page showed this message: "${m}"`);
  say(`Filled ${filledTotal} fields in total. Nothing was submitted.`);
  // With nothing filled, the first "!!" line becomes the app's error message.
  if (filledTotal || !out.some((l) => l.startsWith('!!'))) say('LEFT OPEN FOR REVIEW');
  return out.join('\n');
}
