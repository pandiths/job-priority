// Turns off the fillers' "don't submit" guard (window.__claudeFill) on every open tab, then checks that a click on a
// submit button really gets through on each tab that ever had a guard. The guard is only meant to hold while a filler
// is working; left on, it swallows Skanda's own click on Submit. Run through cdp_run.js after every fill.
// It never clicks a real button: the check uses a hidden button of its own that belongs to no form.
async (page) => {
  let released = 0; const blocked = [];
  for (const p of page.context().pages()) {
    try {
      const r = await Promise.race([p.evaluate(() => {
        const was = window.__claudeFill === true; if (was) window.__claudeFill = false;
        if (!(window.__guard || window.__guardInstalled || '__claudeFill' in window)) return { was, blocked: false };
        const b = document.createElement('button'); b.type = 'submit'; b.textContent = 'Submit application'; b.style.display = 'none';
        b.addEventListener('click', e => e.stopPropagation());  // the page's own click handlers never see this test
        document.body.appendChild(b);
        const e = new MouseEvent('click', { bubbles: true, cancelable: true }); b.dispatchEvent(e); b.remove();
        return { was, blocked: e.defaultPrevented };
      }), new Promise(r => setTimeout(() => r(null), 3000))]);
      if (r && r.was) released++;
      if (r && r.blocked) blocked.push(p.url());
    } catch (e) {}
  }
  return 'GUARD ' + JSON.stringify({ released, blocked });
}
