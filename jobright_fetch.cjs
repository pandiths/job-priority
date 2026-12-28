// Reads Jobright search results through the already logged-in tab on the CDP Chrome (:9333).
// Read-only: it never navigates, reloads or touches any other tab, because that browser holds filled application forms.
const { chromium } = require(process.env.HOME + '/.local/node/lib/node_modules/@playwright/mcp/node_modules/playwright-core');
// Kept small and slow after the Nov 2026 suspension: 5 searches, one page each, 20-40 minutes apart, at most once a day.
// Runs on its own in the background (about two hours), so the rest of the scan doesn't wait for it.
// Any answer that isn't a normal result ends the run for the day; a 403 or 429 pauses Jobright until Skanda lifts it.
const TITLES = ['Machine Learning Engineer', 'AI Engineer', 'MLOps Engineer', 'Software Engineer II', 'Software Engineer, Machine Learning'];
const PAGES = [0];
const gap = () => (20 + Math.random() * 20) * 60000;
const [outFile, pauseFile, statusFile] = process.argv.slice(2);
// What happened on the last run, in words the Radar page can show. `asked` = searches actually sent to Jobright.
let asked = 0;
const status = (state, why) => { if (statusFile) try { require('fs').writeFileSync(statusFile, JSON.stringify({ at: Date.now() / 1000, state, why: why || '', asked })); } catch (e) {} };
const body = (title, position) => ({ searchType: 'job_title', value: title, jobTaxonomyList: [{ taxonomyId: '00-00-00', title }], country: 'US', jobTypes: [], seniority: [], workModel: [], locations: [], companies: [], isH1BOnly: true, companyCategory: null, annualSalaryMinimum: null, roleType: null, companyStages: null, skills: [], excludedCompanies: [], excludedSkills: null, excludeStaffingAgency: true, minYearsOfExperienceRange: null, excludeCompanyCategory: [], excludeSecurityClearance: true, excludeUsCitizen: true, refresh: false, position, sortCondition: 1 });
(async () => {
  // A browser with many open application tabs can take well over 8 seconds to attach to.
  let browser;
  try { browser = await chromium.connectOverCDP('http://localhost:9333', { timeout: 60000 }); }
  catch (e) { status('not_started', "couldn't reach the job-search Chrome"); throw e; }
  const isJobright = p => !p.isClosed() && /^https:\/\/([\w-]+\.)*jobright\.ai\//.test(p.url());
  // Finds the signed-in Jobright tab again, connecting to Chrome again if that link dropped. Sends nothing to Jobright.
  const attach = async () => {
    if (!browser.isConnected()) browser = await chromium.connectOverCDP('http://localhost:9333', { timeout: 60000 });
    return browser.contexts()[0].pages().find(isJobright);
  };
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  let jp = browser.contexts()[0].pages().find(isJobright);
  if (!jp) { status('not_started', 'no Jobright tab is open in the job-search Chrome'); throw new Error('no Jobright tab open in the job-search Chrome'); }
  status('running');
  const queries = [];
  for (const t of TITLES) for (const pos of PAGES) queries.push([t, pos]);
  const out = new Map(); let failed = 0, lost = '';
  for (const [i, [t, pos]] of queries.entries()) {
    // The wait is on our side, not the page's, so a reload or a dropped link to Chrome during it loses nothing.
    let r;
    if (i) await sleep(gap());
    // The tab can be closed or reloaded during the long wait: find it again before asking. No search is sent to do this.
    if (jp.isClosed() || !browser.isConnected()) {
      jp = await attach().catch(e => { console.error(e.message); return null; });
      if (!jp) { lost = `no Jobright tab was open in the job-search Chrome for search ${i + 1} of ${queries.length}; keep it open`; break; }
    }
    try {
    asked++; status('running');
    r = await jp.evaluate(async ([b, pos]) => {
      const res = await fetch(`/swan/recommend/search?searchType=job_title&refresh=false&count=10&position=${pos}&sortCondition=1`, { method: 'POST', headers: { 'content-type': 'application/json', 'x-client-type': 'web' }, body: JSON.stringify(b) });
      return res.status === 403 || res.status === 429 ? 'RESTRICTED' : res.ok ? res.text() : '';
    }, [body(t, pos), pos]);
    } catch (e) {
      console.error(e.message);
      // "Failed to fetch": the request never got an answer (no network, or the Mac was asleep). The tab is fine, so the
      // remaining searches still go out at the usual spacing; this one is not repeated.
      if (/Failed to fetch|NetworkError/i.test(e.message)) { failed++; lost = `${failed} search(es) got no answer (no network, or the Mac was asleep)`; continue; }
      // The tab went away while this search was out. It is not sent again; the rest go out once the tab is found again.
      failed++; lost = `the Jobright tab was closed or reloaded during a search, so ${failed} search(es) were lost; keep it open`; continue;
    }
    // Stop at once: repeating requests on a restricted account can only make it worse.
    if (r === 'RESTRICTED') { require('fs').writeFileSync(pauseFile, ''); status('restricted', 'Jobright says the account is restricted'); console.error('Jobright says the account is restricted'); process.exit(3); }
    let list = [];
    try { const j = JSON.parse(r); list = j.result.jobList || []; } catch (e) { failed++; console.error('Jobright gave an unexpected answer; stopping for today'); break; }
    for (const it of list) {
      const jr = it.jobResult || {};
      out.set(jr.jobId, { id: jr.jobId, title: jr.jobTitle, company: (it.companyResult || {}).companyName || '', location: jr.jobLocation, url: jr.applyLink || jr.originalUrl, posted: jr.publishTime, seniority: jr.jobSeniority, years: jr.minYearsOfExperience, salary: jr.salaryDesc, applicants: jr.applicantsCount, tags: [...(jr.jobTags || []), ...(jr.recommendationTags || [])], skill: ((jr.recommendationScores || []).find(s => s.featureName === 'q_job_skill_match') || {}).score, applied: !!(it.isApplied || jr.isApplied), text: [jr.jobSummary, ...(jr.coreResponsibilities || []), ...(jr.skillSummaries || [])].join(' ') });
    }
  }
  // A file, not stdout: process.exit would cut a large pipe write short.
  // Written whole, then renamed, so a scan never reads a half-written file.
  require('fs').writeFileSync(outFile + '.tmp', JSON.stringify({ jobs: [...out.values()], queries: asked, failed }));
  require('fs').renameSync(outFile + '.tmp', outFile);
  status(failed || lost ? 'stopped' : 'done', lost || 'Jobright gave an unexpected answer; stopped for the day');
  process.exit(0);
})().catch(e => { console.error(e.message); process.exit(1); });
