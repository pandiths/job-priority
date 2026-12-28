// Prints the Workday step the application tab is on, e.g. "current step 3 of 6 Application Questions".
// Talks to that one tab only (not the whole browser), so a frozen tab elsewhere can't block it.
// usage: node wd_step.mjs <job key from the posting URL> [cdp port]. Prints NO_TAB when no tab has that job open.
const [, , key, port = "9333"] = process.argv;
const done = (s) => { console.log(s); process.exit(0); };
setTimeout(() => done("TIMEOUT"), 10000);
let list;
try {
  list = await (await fetch(`http://localhost:${port}/json/list`)).json();
} catch {
  done("NO_BROWSER");
}
const tab = list.find((t) => t.type === "page" && t.url.includes(key) && /myworkdayjobs\.com/.test(t.url));
if (!tab) done("NO_TAB");
const ws = new WebSocket(tab.webSocketDebuggerUrl);
ws.onerror = () => done("TIMEOUT");
ws.onopen = () =>
  ws.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { returnByValue: true,
    expression: `(document.querySelector('[data-automation-id="progressBarActiveStep"]')?.innerText || '').replace(/\\s+/g, ' ').trim()` } }));
ws.onmessage = (m) => {
  const d = JSON.parse(m.data);
  if (d.id === 1) done(d.result?.result?.value || "NO_STEP");
};
