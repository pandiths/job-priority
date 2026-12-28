"""The general careers-site reader: robots.txt -> sitemap -> job pages. Run: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sitemap_jobs as sm  # noqa: E402

LD = lambda title, town="Austin", region="TX", country="US", **more: '<html><script type="application/ld+json">' + json.dumps(
    {"@context": "https://schema.org", "@type": "JobPosting", "title": title, "datePosted": "2026-11-10", "description": "<p>Build models</p>",
     "hiringOrganization": {"@type": "Organization", "name": "Acme"},
     "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": town, "addressRegion": region, "addressCountry": country}}, **more}) + "</script></html>"
MICRO = '''<div itemscope itemtype="http://schema.org/JobPosting"><span itemprop="jobLocation" itemscope itemtype="http://schema.org/Place">
<span itemprop="address" itemscope itemtype="http://schema.org/PostalAddress"><meta itemprop="addressLocality" content="LAKE FOREST"><meta itemprop="addressRegion" content="IL">
<meta itemprop="addressCountry" content="US"></span></span><meta itemprop="datePosted" content="Mon Nov 16 00:00:00 UTC 2026"><meta itemprop="hiringOrganization" content="Grainger">
<h1 id="job-title" itemprop="title">Software Engineer II - 336936 <a href="#">share</a></h1><span itemprop="description"><p>Write <b>services</b>.</p><ul><li>Python</li></ul></span></div>'''


def site(pages, robots="User-agent: *\nAllow: /\nSitemap: https://jobs.acme.com/sitemap.xml\n", sitemap=None):
    """A fake site: get(url) answers from `pages`; counts every request."""
    urls = "".join(f"<url><loc>{u}</loc><lastmod>2026-11-1{i}</lastmod></url>" for i, u in enumerate(pages))
    files = {"https://jobs.acme.com/robots.txt": robots, "https://jobs.acme.com/sitemap.xml": sitemap or f"<urlset>{urls}</urlset>", **pages}
    asked = []

    def get(url, data=None, headers=None, timeout=30, final_url=False, raw=False):
        asked.append(url)
        if url not in files:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(files[url], Exception):
            raise files[url]
        return files[url].encode() if raw else files[url]
    return get, asked


class Addresses(unittest.TestCase):
    def test_job_pages_give_their_words(self):
        for url, words in (("https://careers.x.com/us/en/job/263328/Software-Engineer-Java-backend", "Software Engineer Java backend"),
                           ("https://jobs.x.com/job/LAKE-FOREST-Software-Engineer-II-336936-IL-60045/1450981300/", "LAKE FOREST Software Engineer II IL"),
                           ("https://www.x.com/job/newark/software-development-engineer/27552/103126128144", "newark software development engineer"),
                           ("https://x.com/careers/JobDetail/Machine-Learning-Engineer/4471", "Machine Learning Engineer")):
            self.assertEqual(sm.slug_title(url), words)

    def test_more_job_address_shapes(self):
        for url, words in (("https://jobs.publix.com/job-opening/pharmacist-full-time-floater-123/", "pharmacist full time floater"),
                           ("https://careers.umich.edu/job_detail/284024/software-developer", "software developer"),
                           ("https://careers.fastenal.com/details/467871", ""),              # a jobs site: /details/ is a job
                           ("https://www.mutualofomaha.com/careers/jobs/detail/505356", "")):
            self.assertEqual(sm.slug_title(url), words, url)
        self.assertIsNone(sm.slug_title("https://www.shop.com/details/467871"))            # not a jobs site
        self.assertIsNone(sm.slug_title("https://jobs.publix.com/jobs/"))                  # the list itself

    def test_a_job_page_with_only_a_number_has_no_words(self):
        self.assertEqual(sm.slug_title("https://careers.x.com/careers-home/jobs/12345"), "")
        self.assertEqual(sm.slug_title("https://x.com/en-us/job/12345"), "")

    def test_a_title_before_the_job_marker_is_read(self):
        self.assertEqual(sm.slug_title("https://careers.nationwide.com/senior-software-engineer/job/1C2B3"), "senior software engineer")
        self.assertEqual(sm.slug_title("https://careers.nike.com/pl/lead-data-engineer-platform/job/R-98654"), "lead data engineer platform")

    def test_lists_and_other_pages_are_not_job_pages(self):
        for url in ("https://x.com/about", "https://x.com/jobs/search/engineering", "https://x.com/us/en/c/technology-jobs", "https://x.com/blog/job-hunting-tips", "https://x.com/search-jobs/austin"):
            self.assertIsNone(sm.slug_title(url), url)

    def test_only_wanted_us_titles_are_opened(self):
        urls = {"https://x.com/job/1001/Machine-Learning-Engineer": "2026-11-02", "https://x.com/job/1002/Senior-Software-Engineer": "", "https://x.com/job/1003/Store-Manager": "",
                "https://x.com/job/1004/Software-Engineer-Bangalore": "", "https://x.com/job/1005/Software-Engineer-II": "2026-11-09", "https://x.com/about": ""}
        self.assertEqual([u.rsplit("/", 1)[-1] for u, _, _ in sm.candidates(urls)], ["Software-Engineer-II", "Machine-Learning-Engineer"])  # newest first


class Pages(unittest.TestCase):
    def test_json_job_data(self):
        p = sm.posting(LD("Machine Learning Engineer", baseSalary={"value": {"minValue": "98,900", "maxValue": 150000, "unitText": "YEAR"}}))
        self.assertEqual((p["title"], p["company"], p["posted"], sm.us_place(p)), ("Machine Learning Engineer", "Acme", "2026-11-10", "Austin, TX"))
        self.assertEqual(p["salary"], "$98,900 - $150,000 per year")
        self.assertIn("Build models", p["text"])

    def test_job_data_inside_a_graph(self):
        page = '<script type="application/ld+json">' + json.dumps({"@graph": [{"@type": "WebPage"}, {"@type": ["JobPosting"], "title": "AI Engineer", "jobLocation": [{"address": {"addressCountry": {"name": "United States"}, "addressLocality": "Reno"}}]}]}) + "</script>"
        p = sm.posting(page)
        self.assertEqual((p["title"], sm.us_place(p)), ("AI Engineer", "Reno"))

    def test_job_data_marked_on_the_page_itself(self):
        p = sm.posting(MICRO)
        self.assertEqual((p["title"], p["posted"], sm.us_place(p)), ("Software Engineer II - 336936", "2026-11-16", "Lake Forest, IL"))
        self.assertIn("Python", p["text"])

    def test_a_page_without_job_data_is_nothing(self):
        self.assertIsNone(sm.posting("<html><h1>Software Engineer</h1></html>"))

    def test_foreign_and_remote_places(self):
        self.assertEqual(sm.us_place(sm.posting(LD("Software Engineer", "Bengaluru", "KA", "IN"))), "")
        remote = sm.posting(LD("Software Engineer", "", "", "", jobLocationType="TELECOMMUTE", applicantLocationRequirements={"@type": "Country", "name": "USA"}, jobLocation=[]))
        self.assertEqual(sm.us_place(remote), "Remote, United States")


class Reading(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(sm, "CACHE", os.path.join(self.tmp.name, "sm.json")), mock.patch.object(sm.time, "sleep")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def read(self, get, **kw):
        with mock.patch.object(sm, "get", get):
            return sm.read("Acme@https://jobs.acme.com", **kw)

    PAGES = {"https://jobs.acme.com/job/1001/Machine-Learning-Engineer": LD("Machine Learning Engineer"),
             "https://jobs.acme.com/job/1002/Software-Engineer-II": LD("Software Engineer II", "Pune", "MH", "IN"),
             "https://jobs.acme.com/job/1003/Store-Manager": LD("Store Manager"),
             "https://jobs.acme.com/about": "<html></html>"}

    def test_lists_the_wanted_us_role_and_opens_no_other_page(self):
        get, asked = site(self.PAGES)
        jobs = self.read(get)
        self.assertEqual([(j["company"], j["title"], j["location"], j["ats"]) for j in jobs], [("Acme", "Machine Learning Engineer", "Austin, TX", "sm:jobs.acme.com:1001")])
        self.assertNotIn("https://jobs.acme.com/job/1003/Store-Manager", asked)
        self.assertNotIn("https://jobs.acme.com/about", asked)

    def test_each_job_page_is_read_once(self):
        get, asked = site(self.PAGES)
        self.read(get)
        first = len(asked)
        self.assertEqual(len(self.read(get)), 1)
        self.assertEqual(len(asked) - first, 2)  # second scan: robots.txt and the sitemap only

    def test_a_role_that_left_the_sitemap_is_no_longer_listed(self):
        get, _ = site(self.PAGES)
        self.read(get)
        get, _ = site({k: v for k, v in self.PAGES.items() if "1001" not in k})
        self.assertEqual(self.read(get), [])

    def test_only_a_few_new_pages_per_scan(self):
        pages = {f"https://jobs.acme.com/job/{n}/Software-Engineer-II": LD("Software Engineer II") for n in range(2000, 2010)}
        get, asked = site(pages)
        self.assertEqual(len(self.read(get, pages=3)), 3)
        self.assertEqual(sum("/job/" in u for u in asked), 3)
        self.assertEqual(len(self.read(get, pages=3)), 6)  # the next scan continues

    def test_robots_rules_are_obeyed(self):
        get, asked = site(self.PAGES, robots="User-agent: *\nDisallow: /job/\nSitemap: https://jobs.acme.com/sitemap.xml\n")
        self.assertEqual(self.read(get), [])
        self.assertFalse([u for u in asked if "/job/" in u])

    def test_a_long_crawl_delay_means_leave_it_to_a_person(self):
        get, _ = site(self.PAGES, robots="User-agent: *\nCrawl-delay: 120\n")
        with self.assertRaises(sm.Refused):
            self.read(get)

    def test_a_site_that_refuses_is_not_asked_again(self):
        get, asked = site(dict(self.PAGES, **{"https://jobs.acme.com/job/1001/Machine-Learning-Engineer": urllib.error.HTTPError("u", 403, "Forbidden", {}, None)}))
        with self.assertRaises(sm.Refused):
            self.read(get)
        self.assertEqual(asked[-1], "https://jobs.acme.com/job/1001/Machine-Learning-Engineer")  # nothing is asked after the refusal

    def test_sitemap_index_and_gzip(self):
        import gzip
        child = gzip.compress(b"<urlset><url><loc>https://jobs.acme.com/job/1001/Machine-Learning-Engineer</loc></url></urlset>")
        files = {"https://jobs.acme.com/robots.txt": "", "https://jobs.acme.com/sitemap.xml": "<sitemapindex><sitemap><loc>https://jobs.acme.com/sitemap-jobs.xml.gz</loc></sitemap></sitemapindex>",
                 "https://jobs.acme.com/sitemap-jobs.xml.gz": child, "https://jobs.acme.com/job/1001/Machine-Learning-Engineer": LD("Machine Learning Engineer")}

        def get(url, data=None, headers=None, timeout=30, final_url=False, raw=False):
            v = files[url]
            return v if isinstance(v, bytes) else (v.encode() if raw else v)
        self.assertEqual(len(self.read(get)), 1)

    def test_icims_job_data_is_read_from_the_inner_page(self):
        """iCIMS shows the job in an inner page; the outer page has no job data."""
        job = "https://careers-acme.icims.com/jobs/22619/machine-learning-engineer/job"
        files = {"https://careers-acme.icims.com/robots.txt": "", "https://careers-acme.icims.com/sitemap.xml": f"<urlset><url><loc>{job}</loc></url><url><loc>https://careers-acme.icims.com/jobs/intro</loc></url></urlset>",
                 job: "<html><iframe src='?in_iframe=1'></iframe></html>", job + "?in_iframe=1": LD("Machine Learning Engineer")}
        asked = []

        def get(url, data=None, headers=None, timeout=30, final_url=False, raw=False):
            asked.append(url)
            return files[url].encode() if raw else files[url]
        with mock.patch.object(sm, "get", get):
            jobs = sm.read("Acme@https://careers-acme.icims.com")
        self.assertEqual([j["title"] for j in jobs], ["Machine Learning Engineer"])
        self.assertEqual(jobs[0]["url"], job)  # the link shown is the normal page
        self.assertNotIn("https://careers-acme.icims.com/jobs/intro", asked)
        self.assertNotIn(job, asked)  # one request per job, not two

    def test_no_sitemap_is_an_error_not_an_empty_list(self):
        get, _ = site({}, robots="", sitemap=urllib.error.HTTPError("u", 404, "Not Found", {}, None))
        with self.assertRaisesRegex(RuntimeError, "no sitemap"):
            self.read(get)

    def test_probe_says_what_it_found(self):
        get, _ = site(self.PAGES)
        with mock.patch.object(sm, "get", get):
            self.assertEqual(sm.probe("Acme@https://jobs.acme.com")["status"], "ok")
        get, _ = site({"https://jobs.acme.com/job/1001/Machine-Learning-Engineer": "<html>no data</html>"})
        with mock.patch.object(sm, "get", get):
            self.assertEqual(sm.probe("Acme@https://jobs.acme.com")["status"], "no_job_data")
        get, _ = site({"https://jobs.acme.com/about": ""})
        with mock.patch.object(sm, "get", get):
            self.assertEqual(sm.probe("Acme@https://jobs.acme.com")["status"], "no_job_pages")


SF_PAGE = """<table><tr class="data-row"><td><span class="jobTitle hidden-phone"><a class="jobTitle-link" href="/Acme/job/Spring-AI-Engineer-TX-77389/1447/">AI Engineer</a></span>
<span class="jobLocation"> Spring, TX, US, 77389 </span></td><td class="colLocation hidden-phone"><span class="jobLocation">Spring, TX, US, 77389</span></td></tr>
<tr class="data-row"><td><a class="jobTitle-link" href="/Acme/job/Spring-AI-Engineer-TX-77389/1447/">AI Engineer</a></td></tr>
<tr class="data-row"><td><a class="jobTitle-link" href="/Acme/job/Pune-Software-Engineer-II/1500/">Software Engineer II</a><span class="jobLocation">Pune, MH, IN</span></td></tr>
<tr class="data-row"><td><a class="jobTitle-link" href="/Acme/job/Baytown-Instrumentation-&amp;-Controls-Engineer/1501/">Instrumentation &amp; Controls Engineer</a><span class="jobLocation">Baytown, TX, US</span></td></tr></table>"""


class SuccessFactorsSearch(unittest.TestCase):
    """SuccessFactors career sites publish no sitemap; their own job search page is read instead."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(sm, "CACHE", os.path.join(self.tmp.name, "sm.json")), mock.patch.object(sm.time, "sleep")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def site(self, robots=""):
        asked = []

        def get(url, data=None, headers=None, timeout=30, final_url=False, raw=False):
            asked.append(url)
            if url.endswith("/robots.txt"):
                return robots
            if "/search/" in url:
                return SF_PAGE
            return LD("AI Engineer", "Spring", "TX")
        return get, asked

    def test_rows_are_read_once_each(self):
        self.assertEqual(sm.sf_rows(SF_PAGE)[0], ("/Acme/job/Spring-AI-Engineer-TX-77389/1447/", "AI Engineer", "Spring, TX, US, 77389"))
        self.assertEqual(len(sm.sf_rows(SF_PAGE)), 3)
        self.assertEqual(sm.sf_place("Spring, TX, US, 77389"), "Spring, TX")

    def test_only_wanted_us_titles_and_only_their_pages(self):
        get, asked = self.site()
        with mock.patch.object(sm, "get", get):
            jobs = sm.read_sf("Acme", "jobs.acme.com")
        self.assertEqual([(j["title"], j["location"], j["url"]) for j in jobs], [("AI Engineer", "Spring, TX", "https://jobs.acme.com/Acme/job/Spring-AI-Engineer-TX-77389/1447/")])
        self.assertEqual([u for u in asked if "/job/" in u], ["https://jobs.acme.com/Acme/job/Spring-AI-Engineer-TX-77389/1447/"])
        self.assertTrue(all("locationsearch=United+States" in u for u in asked if "/search/" in u))

    def test_a_site_that_disallows_its_search_is_left_alone(self):
        get, asked = self.site(robots="User-agent: *\nDisallow: /search/\n")
        with mock.patch.object(sm, "get", get):
            with self.assertRaises(sm.Refused):
                sm.read_sf("Acme", "jobs.acme.com")
            self.assertEqual(sm.probe_sf("jobs.acme.com")["status"], "refused")
        self.assertFalse([u for u in asked if "/search/" in u or "/job/" in u])


if __name__ == "__main__":
    unittest.main()
