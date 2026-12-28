// Reads back every visa / work-authorization answer on one open application tab and compares it with Skanda's
// standing answers (F-1 OPT, needs sponsorship, not a citizen or permanent resident). Read-only: never clicks or types.
// usage: node visa_check.mjs <url key> [port]  -> { checked: [{ question, answer, expected, status }] }
//   status: ok | wrong | blank

// Pure, so it can be tested. Uses the first sentence: notes after it ("answer Yes if your visa is tied to a spouse")
// caused wrong answers before (mistakes #40).
// blank | ok | wrong. A "Yes" that goes on to claim citizenship or a green card is wrong for an F-1 OPT holder,
// even though it starts with the expected word.
const NO_SPONSOR = /\b(not|never|won['’]?t|don['’]?t|doesn['’]?t)\s+(currently\s+|ever\s+|now\s+)?(require|need)\b[^.;]*\bsponsor|\bwithout\b[^.;,]{0,40}\bsponsor|\bno\s+(visa\s+|employer\s+)?sponsorship\b/i;

const OTHER_VISA = /\b(netherlands|ireland|irish|blue card|usmca|TN|L-?1[AB]?|E-?3|O-?1|H-?4|J-?1|skilled (migrant|worker)|tier 2)\b/i;

export function answerStatus(answer, expected) {
  const a = (answer || "").trim();
  if (!a) return "blank";
  if (!a.toLowerCase().startsWith(expected.toLowerCase())) return "wrong";
  if (/^yes\b/i.test(a) && /\b(citizen|permanent resident|green card)\b/i.test(a) && !/\b(not|non)\b[^.]*\b(citizen|permanent resident|green card)/i.test(a)) return "wrong";
  // An option that says no sponsorship is needed is wrong for him whatever word it starts with: "Yes, and I will not
  // require sponsorship now or in the future" passed as "Yes" on Temporal's form (2026-12-13).
  if (NO_SPONSOR.test(a)) return "wrong";
  // An option naming a visa that is not his is wrong: GitLab's list starts "Yes, Netherlands Highly Skilled Migrant
  // Visa" and the filler took the first "Yes" (2026-12-13). He is on F-1 OPT.
  if (OTHER_VISA.test(a) && !/\bF-?1\b|\bOPT\b/i.test(a)) return "wrong";
  return "ok";
}

export function expectedAnswer(label) {
  const q = (label || "").replace(/\s+/g, " ").trim().split(/(?<=\?)\s|(?<=[a-z]{2}\.)\s/)[0]; // not at "U.S." or "e.g."
  if (!/sponsor|visa|\bH-?4\b|work authori[sz]ation|authori[sz]ed to work|eligib\w* to work|legally (able|permitted|allowed) to work|right to work|citizen|permanent resident|green card|\bJ-?1\b|\bI-?140\b|\bH-?1B\b|\bOPT\b/i.test(q)) return null;
  if (/clearance|\bITAR\b|\bEAR\b|iran|cuba|north korea|syria|u\.?s\.? person/i.test(q)) return null; // export control: left for Skanda by design
  if (/unrestricted/i.test(q)) return "No";
  // "…require US visa sponsorship (H1B Visa, etc.) Please note we will provide green card sponsorship…" (Numeric,
  // 2026-12-13) asks about sponsorship, not whether he holds a green card: sponsorship phrases don't count here.
  const status = q.replace(/\b(green card|permanent residen\w+|citizenship)\s+sponsor\w*/gi, " ");
  if (/\b(citizen|permanent resident|green card|lawful permanent)\b/i.test(status) && /(^|[^a-z])(u\.?s\.?a?|united states|american)(?![a-z])/i.test(status)) return "No";
  // "Will you … require sponsorship for an immigration-related employment benefit (i.e.: H-1B visa, … I-140 portability …)?"
  // (Ingram Micro, 2026-12-17) only lists I-140 as an example of sponsorship: it is a sponsorship question, answer Yes.
  if (!/(require|need)s?\b.*sponsor/i.test(q) && /\bJ-?1\b|\bJ-?2\b|exchange visitor|\bI-?140\b/i.test(q)) return "No";
  if (!/(require|need)s?\b.*sponsor/i.test(q) && /\bH-?4\b|\bL-?2\b|spous|dependent visa/i.test(q)) return "No";
  if (/without (the need for |requiring |any )?(visa |employer |immigration )?sponsor/i.test(q)) return "No";
  if (/(require|need)s?\b.*sponsor|sponsor\w*.*\b(require|need)|will you .*sponsor|sponsorship (now|in the future)/i.test(q)) return "Yes";
  if (/authori[sz]ed to work|eligib\w* to work|legally (able|permitted|allowed) to work|right to work/i.test(q)) return "Yes";
  return null;
}

const PAGE = () => {
  const SEL = '[data-automation-id^="formField-"], fieldset, .field, [class*="_fieldEntry"], .application-question, .select__container, [role="radiogroup"], [role="group"]';
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const labelOf = (c) => clean(c.querySelector("label, legend, .application-label, [class*='label']")?.innerText || c.innerText).slice(0, 400);
  const answerOf = (c) => {
    const wdBtn = c.querySelector('button[aria-haspopup="listbox"]');
    if (wdBtn) return clean(wdBtn.innerText);
    const radio = c.querySelector('input[type="radio"]:checked, input[type="checkbox"]:checked');
    // Ashby's Yes/No buttons keep a hidden, unlabelled checkbox that is ticked for "Yes" and reads "on":
    // an answer with no label of its own is read from the pressed button further down instead.
    const named = radio && clean(radio.closest("label")?.innerText || (radio.id && document.querySelector(`label[for="${CSS.escape(radio.id)}"]`)?.innerText) || (radio.value === "on" ? "" : radio.value));
    if (named) return named;
    const rs = c.querySelector(".select__single-value, [class*='singleValue']");
    if (rs) return clean(rs.innerText);
    const sel = c.querySelector("select");
    if (sel) return clean(sel.selectedOptions[0]?.innerText);
    const pressed = c.querySelector('[aria-pressed="true"], [aria-checked="true"]');
    if (pressed) return clean(pressed.innerText || pressed.getAttribute("aria-label"));
    return "";
  };
  const all = [...document.querySelectorAll(SEL)].filter((c) => c.querySelector('button[aria-haspopup="listbox"], input[type="radio"], input[type="checkbox"], select, .select__control, [role="radio"], [role="option"]'));
  // Keep the innermost question box when boxes nest.
  const leaf = all.filter((c) => !all.some((o) => o !== c && c.contains(o)));
  return leaf.map((c) => ({ label: labelOf(c), answer: answerOf(c) }));
};

async function main(key, port = "9333") {
  const out = (o) => { process.stdout.write(JSON.stringify(o)); process.exit(0); };
  setTimeout(() => out({ error: "The tab didn't answer in time." }), 15000);
  let list;
  try { list = await (await fetch(`http://localhost:${port}/json/list`)).json(); } catch { out({ error: "The job-search Chrome isn't open." }); }
  // "tid:<id>" names the tab itself: general-filler forms often live at a different address from the posting.
  const tab = list.find((t) => t.type === "page" && (key.startsWith("tid:") ? t.id === key.slice(4) : t.url.includes(key)));
  if (!tab) out({ error: "No open tab for this job." });
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  ws.onerror = () => out({ error: "Couldn't reach the tab." });
  ws.onopen = () => ws.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { returnByValue: true, expression: `(${PAGE.toString()})()` } }));
  ws.onmessage = (m) => {
    const r = JSON.parse(m.data);
    if (r.id !== 1 && r.id !== 2) return;
    const fields = r.result?.result?.value || [];
    // Forms built from web components (SmartRecruiters) hide their questions from the reader above. When it finds
    // no visa question, read once more with the fillers' own form scanner, which looks inside those components.
    if (r.id === 1 && !fields.some((f) => expectedAnswer(f.label))) {
      const filler = readFileSync(new URL("../extension/filler.js", import.meta.url), "utf8");
      ws.send(JSON.stringify({ id: 2, method: "Runtime.evaluate", params: { returnByValue: true, expression: `${filler}; window.__jr.scan().fields.filter((f) => f.type !== "file").map((f) => ({ label: f.label, answer: f.value }))` } }));
      return;
    }
    const checked = [];
    for (const f of fields) {
      const expected = expectedAnswer(f.label);
      if (!expected) continue;
      const a = /^(select one|select\.{0,3}|choose\.{0,3}|--|)$/i.test(f.answer) ? "" : f.answer;
      checked.push({ question: f.label.slice(0, 160), answer: a, expected, status: answerStatus(a, expected) });
    }
    out({ checked });
  };
}

import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
if (process.argv[1] === fileURLToPath(import.meta.url)) main(process.argv[2], process.argv[3]);
