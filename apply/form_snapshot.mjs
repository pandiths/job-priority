// Reads every question and its current answer on one open application tab, with the same form code the fillers use
// (extension/filler.js). Used to learn from Skanda's review: what Radar filled vs what he left on the form.
// usage: node form_snapshot.mjs <url key> [port]                -> { url, fields: [{ id, label, type, value, options }] }
//        node form_snapshot.mjs <url key> [port] --apply < answers.json   ([{ id, label, answer, replace }])
//                                                               -> { filled, failed, skipped }
// Snapshot mode only reads. Apply mode fills the listed fields (checking each id still has the same label first);
// like every filler here it never clicks Submit or Next.
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { expectedAnswer } from "./visa_check.mjs";

const FILLER = fs.readFileSync(new URL("../extension/filler.js", import.meta.url), "utf8");

async function main(key, port = "9333", applyMode = false) {
  const out = (o) => { process.stdout.write(JSON.stringify(o)); process.exit(0); };
  setTimeout(() => out({ error: "The tab didn't answer in time." }), applyMode ? 90000 : 20000);
  let list;
  try { list = await (await fetch(`http://localhost:${port}/json/list`)).json(); } catch { out({ error: "The job-search Chrome isn't open." }); }
  // "tid:<id>" names the tab itself: general-filler forms often live at a different address from the posting.
  const tab = list.find((t) => t.type === "page" && (key.startsWith("tid:") ? t.id === key.slice(4) : t.url.includes(key)));
  if (!tab) out({ error: "No open tab for this job." });
  const answers = applyMode ? JSON.parse(fs.readFileSync(0, "utf8") || "[]") : null;
  const ws = new WebSocket(tab.webSocketDebuggerUrl);
  ws.onerror = () => out({ error: "Couldn't reach the tab." });
  let id = 0;
  const send = (expression) => new Promise((resolve) => {
    const i = ++id;
    const h = (m) => { const d = JSON.parse(m.data); if (d.id === i) { ws.removeEventListener("message", h); resolve(d.result?.result?.value); } };
    ws.addEventListener("message", h);
    ws.send(JSON.stringify({ id: i, method: "Runtime.evaluate", params: { returnByValue: true, awaitPromise: true, expression } }));
  });
  ws.onopen = async () => {
    await send(FILLER);
    if (!applyMode) {
      const r = await send(`(() => { const s = window.__jr.scan(); return { url: location.href, password: s.password,
        fields: s.fields.filter((f) => f.type !== "file").map(({ id, label, type, value, options }) => ({ id, label, type, value, options })) }; })()`);
      // expected: the standing answer when the field is a visa / work-authorization question, else null
      out(r && !r.password ? { url: r.url, fields: r.fields.map((f) => ({ ...f, expected: expectedAnswer(f.label) })) } : { url: r?.url || "", fields: [] });
    }
    const r = await send(`(async (want) => {
      const now = new Map(window.__jr.scan().fields.map((f) => [f.id, f.label]));
      const ok = want.filter((a) => now.get(a.id) === a.label);
      const res = await window.__jr.apply(ok.map(({ id, answer, choices, replace, standing }) => ({ id, answer, choices, replace, standing })), {});
      return { filled: res.filled, failed: res.failed, skipped: want.length - ok.length };
    })(${JSON.stringify(answers)})`);
    out(r || { error: "The page didn't answer." });
  };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) main(process.argv[2], process.argv[3] && !process.argv[3].startsWith("--") ? process.argv[3] : "9333", process.argv.includes("--apply"));
