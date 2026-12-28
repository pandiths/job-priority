// After a fill: is the resume on the form the one tailored for this job? Read-only: never clicks or types.
// usage: node resume_check.mjs <url key | tid:<id>> <resume.pdf> [port]  -> { status, found, expected }
//   status: ours | other | none      (other: a resume file is on the form, but not this job's)
// Uber's Oracle form (2026-12-13) was reported filled while it still held a resume uploaded in April.
import path from "node:path";
import { fileURLToPath } from "node:url";

const SHORT = `${process.env.JR_NAME || "Applicant"}_Resume.pdf`; // fill_any.js uploads under this name when the real one is over 40 characters
const norm = (s) => (s || "").toLowerCase().replace(/[^a-z0-9.]/g, "");

// Pure, so it can be tested. `names`: every file name seen on the page. `pdf`: the tailored resume's path.
export function resumeStatus(names, pdf) {
  const want = [norm(path.basename(pdf)), norm(SHORT)];
  const seen = [...new Set(names.map((n) => n.trim()).filter(Boolean))];
  if (seen.some((n) => want.includes(norm(n)))) return { status: "ours", found: seen };
  const resumes = seen.filter((n) => /resume|(^|[^a-z])cv([^a-z]|$)/i.test(n) && !/cover/i.test(n));
  return { status: resumes.length ? "other" : "none", found: resumes };
}

const PAGE = () => {
  const names = [];
  for (const i of document.querySelectorAll("input[type=file]")) for (const f of i.files || []) names.push(f.name);
  for (const m of (document.body.innerText || "").matchAll(/[^\s\/\\:*?"<>|][^\n\/\\:*?"<>|]{0,120}?\.(?:pdf|docx?|rtf)\b/gi)) names.push(m[0].split(/\s{2,}|\t/).pop());
  return names;
};

async function main(key, pdf, port = "9333") {
  const out = (o) => { process.stdout.write(JSON.stringify(o)); process.exit(0); };
  setTimeout(() => out({ error: "The tab didn't answer in time." }), 20000);
  let list;
  try { list = await (await fetch(`http://localhost:${port}/json/list`)).json(); } catch { out({ error: "The job-search Chrome isn't open." }); }
  const tab = list.find((t) => t.type === "page" && (key.startsWith("tid:") ? t.id === key.slice(4) : t.url.includes(key)));
  if (!tab) out({ error: "No open tab for this job." });
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  ws.onerror = () => out({ error: "Couldn't reach the tab." });
  ws.onopen = () => ws.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { returnByValue: true, expression: `(${PAGE})()` } }));
  ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id === 1) out({ ...resumeStatus(d.result?.result?.value || [], pdf), expected: path.basename(pdf) }); };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) main(process.argv[2], process.argv[3], process.argv[4]);
