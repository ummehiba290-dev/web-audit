import unittest
from unittest.mock import patch

import discovery_fallback
import scraper
import ai_os


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.body.encode("utf-8")


class TestScraperResilience(unittest.TestCase):
    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    # Regression coverage for challenge rotation and strict lead qualification.
    @patch.object(discovery_fallback, "safe_urlopen")
    def test_http_202_challenge_is_not_parsed_as_search_results(self, mocked):
        mocked.return_value = FakeResponse(202, "<html>captcha verify you are human</html>")
        results = discovery_fallback._fetch(
            "ddg-html", "https://html.duckduckgo.com/html/?q=dentist", 5
        )
        self.assertEqual(results, [])

    @patch.object(discovery_fallback.time, "sleep")
    @patch.object(discovery_fallback, "_fetch")
    def test_empty_or_challenge_provider_rotates_with_bounded_backoff(self, mocked_fetch, mocked_sleep):
        mocked_fetch.side_effect = [[], [], [{"link": "https://example.com", "title": "Local dentist"}]]
        result = discovery_fallback.duckduckgo_search_payload("dentist Houston TX")
        self.assertEqual(result["provider"], "bing")
        self.assertEqual(len(result["organic_results"]), 1)
        self.assertEqual([call.args[0] for call in mocked_sleep.call_args_list], [1, 2])

    def test_free_mailbox_never_qualifies_as_business_domain_contact(self):
        self.assertFalse(scraper.is_business_email_for_domain("clinic@gmail.com", "clinic.example"))
        self.assertTrue(scraper.is_business_email_for_domain("office@clinic.example", "www.clinic.example"))

    @patch.object(scraper, "is_valid_email_and_mx", return_value=False)
    def test_mx_failure_blocks_email_verification(self, mocked_mx):
        self.assertFalse(scraper.verify_lead_email("office@clinic.example", check_mx=True))
        mocked_mx.assert_called_once_with("office@clinic.example", check_dns=True)

    @patch.object(scraper, "_email_sources_from_site", return_value=[
        {"email": "office@houstondental.example", "source_url": "https://houstondental.example/contact",
         "source_type": "public_contact_page"}
    ])
    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "US", "country_name": "United States", "country_verified": True,
        "country_source": "openstreetmap_nominatim_business_address",
        "country_tld_hint": "", "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_public_postal_address_from_site", return_value="1200 Main St, Houston, TX 77002, US")
    @patch.object(scraper, "_country_and_subscriber_type_from_site", return_value=("US", "corporate"))
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_verified_us_candidate_is_reported_and_returned_as_verified_ready(
        self, search, _site_type, _address, _country, _mx, _emails
    ):
        search.return_value = {"organic_results": [{
            "link": "https://houstondental.example", "title": "Houston Dental Clinic",
            "snippet": "Independent dentist",
        }]}
        results = scraper.discover_verified_leads(
            query="dentist Houston TX", limit=5, use_serpapi=False
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "VERIFIED_READY")
        self.assertEqual(results[0]["candidate_outcome"], "VERIFIED_READY")
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["verified_ready"], 0)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["outcomes"]["VERIFIED_READY"], 0)
        queue = ai_os.merge_discovered_prospects([], results)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["status"], "VERIFIED_READY")
        known_domains = set()
        newly_discovered = [
            item["domain"] for item in queue
            if item["domain"] not in known_domains
        ]
        self.assertEqual(len(newly_discovered), 1)


    def test_unwrap_bing_and_duckduckgo_search_redirects(self):
        import base64
        from urllib.parse import quote
        target = "https://www.exampledentist.com/contact"
        encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        bing = "https://www.bing.com/ck/a?u=a1" + encoded
        ddg = "https://duckduckgo.com/l/?uddg=" + quote(target, safe="")
        self.assertEqual(scraper.extract_actual_domain(bing), "exampledentist.com")
        self.assertEqual(scraper.extract_actual_domain(ddg), "exampledentist.com")
        self.assertEqual(scraper.extract_actual_domain("/l/?uddg=" + quote(target, safe="")), "exampledentist.com")

    def test_search_redirects_filter_platform_domains(self):
        self.assertFalse(scraper.is_local_smb_result("yelp.com", "Houston dentist", "local dentist"))
        self.assertFalse(scraper.is_local_smb_result("facebook.com", "Houston dentist", "local dentist"))
        self.assertFalse(scraper.is_local_smb_result("mapquest.com", "Houston dentist", "local dentist"))

    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "_email_sources_from_site", return_value=[
        {"email": "office@houstondental.example", "source_url": "https://houstondental.example/contact",
         "source_type": "public_contact_page"}
    ])
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "US", "country_name": "United States", "country_verified": True,
        "country_source": "public_postal_address", "country_tld_hint": "",
        "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_public_postal_address_from_site", return_value="1200 Main St, Houston, TX 77002, US")
    @patch.object(scraper, "_country_and_subscriber_type_from_site", return_value=("US", "corporate"))
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_redirected_search_result_flows_through_crawler_to_verified_ready(
        self, search, _site_type, _address, _country, _mx, _contacts
    ):
        from urllib.parse import quote
        target = "https://www.houstondental.example/contact"
        ddg = "https://duckduckgo.com/l/?uddg=" + quote(target, safe="")
        search.return_value = {"organic_results": [{
            "link": ddg, "title": "Houston Dental Clinic", "snippet": "Independent dentist"
        }]}
        scraper.LAST_CANDIDATE_FUNNEL.clear()
        results = scraper.discover_verified_leads(
            query="dentist Houston TX", limit=5, use_serpapi=False
        )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["domain"], "houstondental.example")
        self.assertEqual(results[0]["status"], "VERIFIED_READY")
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["domains_crawled"], 1)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["emails_found"], 1)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["mx_passed"], 1)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["verified_ready"], 0)
        scraper.LAST_CANDIDATE_FUNNEL.clear()


    @patch.dict("os.environ", {"GITHUB_RUN_NUMBER": "0"})
    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "crawl_domain_contacts", return_value=[
        {"email": "office@dcdentalclinic.com", "source_url": "https://dcdentalclinic.com/contact",
         "source_type": "public_contact_page"}
    ])
    @patch.object(scraper, "_fetch_text", return_value="<html>Dental clinic</html>")
    @patch.object(scraper, "_country_and_subscriber_type_from_site", return_value=("US", "corporate"))
    @patch.object(scraper, "safe_urlopen")
    @patch.object(scraper, "_discover_overpass_website_leads", return_value=[])
    def test_osm_direct_website_tag_enters_us_verified_crawler_candidate(
        self, _overpass, mocked_open, _site_type, _page, mocked_contacts, _mx
    ):
        class OSMResponse:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1):
                import json
                return json.dumps([{
                    "name": "DC Dental Clinic",
                    "address": {
                        "house_number": "1200", "road": "Main St",
                        "city": "Houston", "state": "Texas",
                        "postcode": "77002", "country_code": "us"
                    },
                    "extratags": {"website": "https://dcdentalclinic.com"},
                    "osm_type": "node", "osm_id": 12345
                }]).encode()
        mocked_open.return_value = OSMResponse()
        leads = scraper.discover_osm_b2b_leads(limit=2)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["domain"], "dcdentalclinic.com")
        self.assertTrue(leads[0]["country_verified"])
        self.assertEqual(leads[0]["country_code"], "us")
        self.assertEqual(leads[0]["country_source"], "openstreetmap_nominatim_poi_address")
        self.assertTrue(leads[0]["postal_verified"])
        self.assertEqual(leads[0]["discovery_source"], "openstreetmap_nominatim_search_api")
        mocked_contacts.assert_called_once_with("https://dcdentalclinic.com")


    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "crawl_domain_contacts", return_value=[
        {"email": "office@houstondental.example", "source_url": "https://houstondental.example/contact",
         "source_type": "public_contact_page"}
    ])
    @patch.object(scraper, "verify_business_country", return_value={
        "country": "US", "country_name": "United States", "country_verified": True,
        "country_source": "public_postal_address", "country_tld_hint": "",
        "country_tld_hint_only": False,
    })
    @patch.object(scraper, "_public_postal_address_from_site",
                  return_value="1200 Main St, Houston, TX 77002, US")
    @patch.object(scraper, "_country_and_subscriber_type_from_site",
                  return_value=("US", "corporate"))
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_bing_live_result_html_link_parsing_reaches_canonical_domain_crawler(
        self, search, _site_type, _address, _country, contacts, _mx
    ):
        import base64
        target = "https://www.houstondental.example/contact?utm_source=bing"
        encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
        bing_link = "https://www.bing.com/ck/a?u=a1" + encoded
        search.return_value = {"provider": "bing", "organic_results": [{
            "link": bing_link, "title": "Houston Dental Clinic",
            "snippet": "Independent dentist"
        }]}
        scraper.LAST_CANDIDATE_FUNNEL.clear()
        leads = scraper.discover_verified_leads(
            "dentist Houston TX", limit=2, use_serpapi=False
        )
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["domain"], "houstondental.example")
        self.assertEqual(leads[0]["status"], "VERIFIED_READY")
        contacts.assert_called_once_with("https://houstondental.example")
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["domains_crawled"], 1)
        scraper.LAST_CANDIDATE_FUNNEL.clear()

    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "crawl_domain_contacts", return_value=[{
        "email": "office@houstonclinic.com", "source_url": "https://houstonclinic.com/contact",
        "source_type": "public_contact_page", "address": "1200 Main St", "city": "Houston",
        "state": "TX", "postcode": "77002", "country_code": "us"
    }])
    @patch.object(scraper, "_fetch_text", return_value="<html>Medical clinic</html>")
    @patch.object(scraper, "_public_postal_address_from_site", return_value="")
    @patch.object(scraper, "verify_business_country", return_value={"country": "", "country_name": "", "country_verified": False, "country_source": "", "country_tld_hint": "", "country_tld_hint_only": False})
    @patch.object(scraper, "_country_and_subscriber_type_from_site", return_value=("", "corporate"))
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_crawled_postal_evidence_plus_mx_promotes_real_us_clinic(self, search, _site_type, _geo, _jsonld, _page, _crawl, _mx):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()
        scraper.LAST_CANDIDATE_FUNNEL.clear()
        search.return_value = {"organic_results": [{
            "link": "https://houstonclinic.com", "title": "Houston Medical Clinic",
            "snippet": "Independent medical clinic"
        }]}
        leads = scraper.discover_verified_leads("medical clinic Houston TX", limit=2, use_serpapi=False)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["status"], "VERIFIED_READY")
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["country_verified"], 1)
        self.assertEqual(scraper.LAST_CANDIDATE_FUNNEL["verified_ready"], 0)
        self.assertEqual(leads[0]["public_business_address"], "1200 Main St, Houston, TX 77002")
        scraper._CYCLE_CRAWLED_DOMAINS.clear()
        scraper.LAST_CANDIDATE_FUNNEL.clear()



    def test_overpass_crawls_before_contact_page_postal_qualification(self):
        import json
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1):
                return json.dumps({"elements": [{
                    "type": "node", "id": 88002,
                    "tags": {"name": "Houston Roofer", "craft": "roofer",
                             "website": "https://houstonroofer.test"}
                }]}).encode()
        contacts = [{
            "email": "office@houstonroofer.test",
            "source_url": "https://houstonroofer.test/contact",
            "source_type": "public_contact_page",
            "address": "44 Oak St", "city": "Houston", "state": "TX", "postcode": "77002"
        }]
        with patch.object(scraper, "safe_urlopen", return_value=Response()) as mocked_open, \
             patch.object(scraper, "_fetch_text", return_value="<html>Roofing company</html>"), \
             patch.object(scraper, "crawl_domain_contacts", return_value=contacts) as crawl, \
             patch.object(scraper, "is_valid_email_and_mx", return_value=True), \
             patch.object(scraper, "verify_us_secondary_evidence", return_value={
                 "country_verified": True, "country_source": "verified_us_postal_address"
             }):
            leads = scraper._discover_overpass_website_leads("Houston, Texas", "roofer", 1)
        crawl.assert_called_once_with("https://houstonroofer.test")
        self.assertEqual(leads[0]["status"], "VERIFIED_READY")

if __name__ == "__main__":
    unittest.main()


class TestRun163Regressions(unittest.TestCase):
    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    def test_reference_publishers_and_national_bank_are_rejected(self):
        for domain in ("independent.co.uk", "merriam-webster.com", "britannica.com", "usbank.com"):
            with self.subTest(domain=domain):
                self.assertFalse(scraper.is_local_smb_result(domain, "Houston dentist", "local dental clinic"))

    @patch.object(scraper, "is_valid_email_and_mx", return_value=False)
    @patch.object(scraper, "crawl_domain_contacts", return_value=[])
    @patch.object(scraper, "duckduckgo_search_payload")
    def test_duplicate_domains_are_crawled_once_across_search_iterations(self, search, crawl, _mx):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()
        search.return_value = {"organic_results": [
            {"link": "https://houstonfamilydentist.com", "title": "Houston family dentist", "snippet": "Dental clinic"},
            {"link": "https://www.houstonfamilydentist.com/about", "title": "Houston family dentist", "snippet": "Dental clinic"},
        ]}
        scraper.discover_verified_leads("dentist Houston TX||family dentist Houston TX", limit=5, use_serpapi=False)
        crawl.assert_called_once_with("https://houstonfamilydentist.com")
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    @patch.object(scraper, "is_valid_email_and_mx", return_value=True)
    @patch.object(scraper, "_fetch_text", return_value='<html>Dental clinic<br>1200 Main St, Houston, TX 77002</html>')
    def test_crawl_attaches_first_party_us_postal_evidence_to_contacts(self, _page, _mx):
        with patch.object(scraper, "EMAIL_RE") as email_re:
            email_re.findall.return_value = ["office@houstondental.com"]
            contacts = scraper._email_sources_from_site("https://houstondental.com")
        self.assertTrue(contacts)
        self.assertEqual(contacts[0]["address"], "1200 Main St")
        self.assertEqual(contacts[0]["city"], "Houston")
        self.assertEqual(contacts[0]["state"], "TX")
        self.assertEqual(contacts[0]["postcode"], "77002")
        self.assertEqual(contacts[0]["country_code"], "us")


class TestOverpassWebsiteFirst(unittest.TestCase):
    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()
        scraper.LAST_CANDIDATE_FUNNEL.clear()

    def test_bing_parser_only_accepts_organic_b_algo_heading_links(self):
        from discovery_fallback import _Parser
        parser = _Parser("bing")
        parser.feed('<ul><li class="b_algo"><h2><a href="https://localdentist.test">Local Dentist</a></h2></li><li><h2><a href="https://dictionary.test">Dictionary result</a></h2></li></ul>')
        self.assertEqual([item["link"] for item in parser.results], ["https://localdentist.test"])

    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    def test_overpass_json_website_to_crawl_mx_postal_verified_ready(self):
        import json
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1):
                return json.dumps({"elements": [{
                    "type": "node", "id": 88001,
                    "tags": {
                        "name": "Houston Family Dental",
                        "amenity": "dentist",
                        "website": "https://houstonfamilydental.test",
                        "addr:housenumber": "1200", "addr:street": "Main St",
                        "addr:city": "Houston", "addr:state": "Texas",
                        "addr:postcode": "77002"
                    }
                }]}).encode()
        with patch.object(scraper, "safe_urlopen", return_value=Response()) as mocked_open, \
             patch.object(scraper, "_fetch_text", return_value='<script type="application/ld+json">{"@type":"Dentist","address":{"@type":"PostalAddress","streetAddress":"1200 Main St","addressLocality":"Houston","addressRegion":"TX","postalCode":"77002","addressCountry":"US"}}</script>'), \
             patch.object(scraper, "crawl_domain_contacts", return_value=[{
                 "email": "office@houstonfamilydental.test",
                 "source_url": "https://houstonfamilydental.test/contact",
                 "source_type": "public_contact_page"
             }]) as crawl, \
             patch.object(scraper, "is_valid_email_and_mx", return_value=True) as mx, \
             patch.object(scraper, "verify_us_secondary_evidence", return_value={
                 "country_verified": True, "country_source": "verified_us_postal_address"
             }):
            leads = scraper._discover_overpass_website_leads("Houston, Texas", "dentist", 2)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["domain"], "houstonfamilydental.test")
        self.assertEqual(leads[0]["status"], "VERIFIED_READY")
        self.assertTrue(leads[0]["country_verified"])
        self.assertTrue(leads[0]["postal_verified"])
        self.assertTrue(leads[0]["mx_verified"])
        self.assertTrue(leads[0]["email_mx_verified"])
        funnel = scraper.LAST_CANDIDATE_FUNNEL
        self.assertEqual(funnel["domains_crawled"], 1)
        self.assertEqual(funnel["emails_found"], 1)
        self.assertEqual(funnel["mx_passed"], 1)
        self.assertEqual(funnel["country_verified"], 1)
        self.assertEqual(funnel["verified_ready"], 1)
        from urllib.parse import parse_qs
        query = parse_qs(mocked_open.call_args.args[0].data.decode("utf-8"))["data"][0]
        self.assertIn("[out:json][timeout:25];", query)
        self.assertTrue(query.endswith("out tags center 40;"))
        self.assertNotIn("out body", query)
        crawl.assert_called_once_with("https://houstonfamilydental.test")
        mx.assert_called_once_with("office@houstonfamilydental.test", check_dns=True)

    def test_overpass_parser_requires_website_and_business_name(self):
        parsed = scraper._overpass_elements({"elements": [
            {"tags": {"name": "Dental Office", "website": "https://dental.test"}},
            {"tags": {"name": "No website"}},
            {"tags": {"website": "https://noname.test"}},
        ]})
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][2], "https://dental.test")


class TestOverpassMirrorRotation(unittest.TestCase):
    def setUp(self):
        scraper._CYCLE_CRAWLED_DOMAINS.clear()

    @patch.object(scraper, "safe_urlopen")
    def test_overpass_rotates_immediately_after_502_and_504(self, mocked_open):
        import json
        from urllib.error import HTTPError

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1):
                return json.dumps({"elements": []}).encode()

        mocked_open.side_effect = [
            HTTPError(scraper.OVERPASS_ENDPOINTS[0], 502, "bad gateway", {}, None),
            HTTPError(scraper.OVERPASS_ENDPOINTS[1], 504, "gateway timeout", {}, None),
            Response(),
        ]
        self.assertEqual(
            scraper._discover_overpass_website_leads("Houston, Texas", "dentist", 1),
            [],
        )
        self.assertEqual(mocked_open.call_count, 3)
        self.assertEqual(
            [call.args[0].full_url for call in mocked_open.call_args_list],
            list(scraper.OVERPASS_ENDPOINTS[:3]),
        )
        self.assertTrue(all(call.kwargs["timeout"] == 30 for call in mocked_open.call_args_list))

    @patch.object(scraper, "safe_urlopen")
    def test_overpass_timeout_rotates_to_next_mirror(self, mocked_open):
        import json
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return json.dumps({"elements": []}).encode()

        mocked_open.side_effect = [TimeoutError("mirror timed out"), Response()]
        self.assertEqual(
            scraper._discover_overpass_website_leads("Houston, Texas", "dentist", 1),
            [],
        )
        self.assertEqual(mocked_open.call_count, 2)
        self.assertEqual(mocked_open.call_args_list[0].kwargs["timeout"], 30)
        self.assertEqual(mocked_open.call_args_list[1].kwargs["timeout"], 30)


class TestOverpassProductionRegressions(unittest.TestCase):
    def test_overpass_timeout_and_tag_only_query_contract(self):
        self.assertGreaterEqual(scraper.OVERPASS_TIMEOUT_SECONDS, 30)
        query = scraper._overpass_query_for_bbox(scraper._US_CITY_BBOX['Las Vegas, Nevada'])
        self.assertIn('[out:json][timeout:25];', query)
        self.assertTrue(query.endswith('out tags center 40;'))
        self.assertNotIn('out body', query)

    def test_overpass_rotates_after_502_and_504_with_30_second_timeout(self):
        import json
        import urllib.error

        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size=-1): return json.dumps({'elements': []}).encode()

        failures = [
            urllib.error.HTTPError(scraper.OVERPASS_ENDPOINTS[0], 502, 'bad gateway', {}, None),
            urllib.error.HTTPError(scraper.OVERPASS_ENDPOINTS[1], 504, 'gateway timeout', {}, None),
        ]
        with patch.object(scraper, 'safe_urlopen', side_effect=failures + [Response()]) as mocked:
            result = scraper._discover_overpass_website_leads('Las Vegas, Nevada', 'dentist', 1)
        self.assertEqual(result, [])
        self.assertEqual(mocked.call_count, 3)
        self.assertTrue(all(call.kwargs.get('timeout') == 30 for call in mocked.call_args_list))
        self.assertEqual([call.args[0].full_url for call in mocked.call_args_list], list(scraper.OVERPASS_ENDPOINTS[:3]))
