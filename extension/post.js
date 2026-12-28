// Saves the one hiring post you are looking at to Job Radar. Runs only when you click the toolbar icon on LinkedIn.
// It reads that single post from the page you already have open; it never scrolls, clicks, searches or loads anything.
window.__jrPost = window.__jrPost || (() => {
  const POST = '[data-urn*="urn:li:activity"],[data-urn*="urn:li:ugcPost"],[data-urn*="urn:li:share"],[data-id*="urn:li:activity"],[role="article"],article';
  const BODY = '.update-components-text,.feed-shared-update-v2__description,.feed-shared-inline-show-more-text,[data-test-id="main-feed-activity-card__commentary"]';
  const clean = (t) => (t || "").replace(/ /g, " ").replace(/[ \t]+/g, " ").replace(/\n\s*\n\s*\n+/g, "\n\n").trim();
  const firstLine = (e) => clean(e && e.innerText).split("\n")[0] || "";

  function find() {
    const sel = String(getSelection() || "").trim();
    if (sel.length > 20) {
      const n = getSelection().anchorNode, el = n && (n.nodeType === 1 ? n : n.parentElement);
      return { el: el && el.closest(POST), selected: sel };
    }
    // The post under the middle of the window, else the one showing the most.
    for (const y of [0.5, 0.35, 0.65]) {
      const e = document.elementFromPoint(innerWidth / 2, innerHeight * y), p = e && e.closest(POST);
      if (p) return { el: p };
    }
    let best = null, most = 0;
    for (const p of document.querySelectorAll(POST)) {
      const r = p.getBoundingClientRect(), seen = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
      if (seen > most) { most = seen; best = p; }
    }
    return { el: best };
  }

  function grab() {
    const { el, selected } = find();
    if (!el && !selected) return null;
    let text = selected || "";
    if (!text && el) {
      const body = el.querySelector(BODY);
      if (body) text = body.innerText;
      else { const c = el.cloneNode(true); c.querySelectorAll('[class*="comments"],[class*="social-action"],button,form').forEach((x) => x.remove()); text = c.innerText; }
    }
    const urnEl = el && (el.matches("[data-urn],[data-id]") ? el : el.querySelector('[data-urn*="urn:li:"],[data-id*="urn:li:activity"]'));
    const urn = urnEl && ((urnEl.getAttribute("data-urn") || urnEl.getAttribute("data-id") || "").match(/urn:li:(?:activity|ugcPost|share):\d+/) || [])[0];
    const single = /^\/(posts|feed\/update)\//.test(location.pathname);
    const url = urn ? `https://www.linkedin.com/feed/update/${urn}/` : single ? location.origin + location.pathname : "";
    const who = el && (el.querySelector(".update-components-actor__title,.update-components-actor__name") || [...el.querySelectorAll('a[href*="/in/"],a[href*="/company/"]')].find((a) => clean(a.innerText)));
    const links = [];
    for (const a of (el ? el.querySelectorAll("a[href]") : [])) {
      let h = a.href;
      try {
        const u = new URL(h);
        if (/linkedin\.com$/.test(u.hostname)) {
          if (u.pathname.startsWith("/redir/") && u.searchParams.get("url")) h = u.searchParams.get("url");
          else if (!u.pathname.startsWith("/jobs/")) continue;
        }
        if (/^https?:/.test(h)) links.push(h);
      } catch {}
    }
    if (el) { const o = el.style.outline; el.style.outline = "3px solid #4b3fe0"; setTimeout(() => (el.style.outline = o), 1800); }
    return { text: clean(text).slice(0, 8000), author: firstLine(who).slice(0, 120), headline: firstLine(el && el.querySelector(".update-components-actor__description")).slice(0, 300),
             url, links: [...new Set(links)].slice(0, 20), selected: !!selected };
  }

  // The result card.
  const host = document.createElement("div");
  host.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `<style>
    .c{width:340px;max-height:70vh;overflow:auto;font:13px/1.45 -apple-system,system-ui,sans-serif;color:#1c1b2e;background:#fff;border:1px solid #d9d7ee;border-radius:14px;box-shadow:0 10px 30px rgba(30,20,90,.18);padding:14px}
    .h{display:flex;align-items:center;justify-content:space-between;font-weight:700;color:#3d32c4;margin-bottom:8px}
    .x{border:0;background:none;font-size:18px;cursor:pointer;color:#666}
    .e{color:#b42318}.m{color:#666;font-size:12px;margin-top:8px}
    ul{margin:4px 0 0 18px;padding:0}li{margin:3px 0}a{color:#3d32c4}
    .q{margin:6px 0;padding:6px 8px;background:#f5f4fc;border-radius:8px;max-height:64px;overflow:hidden;color:#444}
  </style><div class="c"><div class="h">Job Radar<button class="x" title="Close">×</button></div><div class="b"></div></div>`;
  root.querySelector(".x").onclick = () => host.remove();
  const el = (tag, t, cls) => { const e = document.createElement(tag); if (t) e.textContent = t; if (cls) e.className = cls; return e; };

  function show(r, server) {
    if (!host.isConnected) document.documentElement.appendChild(host);
    const b = root.querySelector(".b");
    b.replaceChildren();
    if (r.error) return b.append(el("div", r.error, "e"));
    b.append(el("div", (r.again ? "Updated" : "Saved") + (r.author ? ` · ${r.author}` : "")));
    b.append(el("div", r.text.slice(0, 160) + (r.text.length > 160 ? "…" : ""), "q"));
    b.append(el("div", r.company ? `Company: ${r.company}` : "Company not recognised. Set it on the saved posts page."));
    if (r.matches && r.matches.length) {
      b.append(el("div", `Open ${r.company} jobs in Radar:`, "m"));
      const ul = el("ul");
      for (const m of r.matches) {
        const li = el("li"), a = el("a", m.title);
        if (/^https?:/.test(m.url)) { a.href = m.url; a.target = "_blank"; a.rel = "noopener"; }
        li.append(a, document.createTextNode(m.bucket === "applied" ? " (applied)" : m.bucket === "filled" ? " (form filled)" : ""));
        ul.append(li);
      }
      b.append(ul);
    } else if (r.company) b.append(el("div", "No open jobs for this company in Radar yet.", "m"));
    const all = el("a", "All saved posts");
    all.href = server + "/posts"; all.target = "_blank"; all.rel = "noopener";
    const foot = el("div", "", "m");
    foot.append(all);
    b.append(foot);
  }
  return { grab, show };
})();
