// Reads or fills the open text questions (textareas and long-question text boxes) in one application tab.
// Talks to that tab only over the DevTools protocol. Never clicks anything, so it cannot submit.
// usage: node tab_text.mjs read <url key> [port]            -> { questions: [{ id, label, max, value }] }
//        node tab_text.mjs fill <url key> [port] < answers  -> { filled: [{ id, value }] }   (answers: [{ id, answer }])
const [, , mode, key, port = "9333"] = process.argv;
const out = (o) => { process.stdout.write(JSON.stringify(o)); process.exit(0); };
setTimeout(() => out({ error: "The tab didn't answer in time." }), 20000);

let list;
try {
  list = await (await fetch(`http://localhost:${port}/json/list`)).json();
} catch {
  out({ error: "The job-search Chrome isn't open." });
}
// "tid:<id>" names the tab itself: general-filler forms often live at a different address from the posting.
const tab = list.find((t) => t.type === "page" && (key.startsWith("tid:") ? t.id === key.slice(4) : t.url.includes(key)));
if (!tab) out({ error: "No open tab for this job. Open the application form in the job-search Chrome first." });

let input = "";
if (mode === "fill") for await (const chunk of process.stdin) input += chunk;

// Runs inside the page. Questions get stable ids (data-jr-q) so a later fill finds the same boxes.
const PAGE = (mode, answers) => {
  const labelOf = (el) => {
    const byFor = el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
    const byAria = (el.getAttribute("aria-labelledby") || "").split(" ").map((i) => document.getElementById(i)?.innerText || "").join(" ");
    const wrap = el.closest('[data-automation-id^="formField-"], [class*="_fieldEntry"], .application-question, .field, fieldset, .select__container');
    const near = wrap?.querySelector("label, legend, .application-label, .text")?.innerText || "";
    const main = (byFor?.innerText || byAria || near || el.getAttribute("aria-label") || el.placeholder || "").replace(/\s+/g, " ").trim();
    // Hints under the question ("Our values are Connect, Challenge, Own") are part of what it asks.
    const all = (wrap?.innerText || "").replace(/\s+/g, " ").trim();
    return all.length > main.length && all.startsWith(main.slice(0, 20)) ? all : main;
  };
  const boxes = [...document.querySelectorAll("textarea, input[type=text], input:not([type])")].filter((el) => {
    if (!el.offsetParent || el.disabled || el.readOnly) return false;
    if (el.tagName === "TEXTAREA") return true;
    return labelOf(el).length > 60 || /\?\s*\*?$/.test(labelOf(el)); // long question asked in a one-line box
  });
  boxes.forEach((el, i) => el.dataset.jrQ || (el.dataset.jrQ = "q" + i + "-" + Math.random().toString(36).slice(2, 6)));
  if (mode === "read")
    return { questions: boxes.map((el) => ({ id: el.dataset.jrQ, label: labelOf(el).slice(0, 600), max: el.maxLength > 0 ? el.maxLength : 0, value: el.value })) };
  const filled = [];
  for (const a of answers) {
    const el = document.querySelector(`[data-jr-q="${CSS.escape(a.id)}"]`);
    if (!el || !a.answer) continue;
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, a.answer);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
    filled.push({ id: a.id, value: el.value });
  }
  return { filled };
};

const ws = new WebSocket(tab.webSocketDebuggerUrl);
ws.onerror = () => out({ error: "Couldn't reach the tab." });
ws.onopen = () =>
  ws.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { returnByValue: true,
    expression: `(${PAGE.toString()})(${JSON.stringify(mode)}, ${JSON.stringify(mode === "fill" ? JSON.parse(input || "[]") : [])})` } }));
ws.onmessage = (m) => {
  const d = JSON.parse(m.data);
  if (d.id !== 1) return;
  if (d.result?.exceptionDetails) out({ error: "The page script failed: " + (d.result.exceptionDetails.exception?.description || "").slice(0, 200) });
  out({ ...(d.result?.result?.value || {}), url: tab.url });
};
