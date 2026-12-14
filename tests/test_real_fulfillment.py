import io, tempfile, unittest, zipfile
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch, MagicMock
from fulfillment.worker import Page, minify_css, build_optimization_zip, _supabase_rpc, _normalise_supabase_base, execute_fulfillment_queue
from crypto_checkout import validate_finished_payment

class RealFulfillmentTests(unittest.TestCase):
    def test_html_metadata_and_assets(self):
        p=Page(); p.feed('<title>Example</title><meta name="description" content="Desc"><link rel="stylesheet" href="/x.css">')
        self.assertEqual(p.title,"Example"); self.assertEqual(p.css,["/x.css"])
    def test_finished_payment_requires_exact_usd_and_bep20_asset(self):
        order = {"id": "order-1", "amount_usd": "199.00"}
        payment = {"payment_status": "finished", "order_id": "order-1",
                   "pay_currency": "usdtbsc", "price_currency": "usd",
                   "price_amount": "199.00", "pay_amount": "100",
                   "actually_paid": "100", "payment_id": "12345"}
        self.assertEqual(validate_finished_payment(order, payment), (True, "verified_finished_payment"))
        payment["actually_paid"] = "99"
        self.assertEqual(validate_finished_payment(order, payment), (False, "underpaid"))
        payment["actually_paid"] = "100"
        payment["pay_currency"] = "usdt"
        self.assertEqual(validate_finished_payment(order, payment), (False, "wrong_asset_or_network"))

    @patch('urllib.request.urlopen')
    def test_rpc_http_error_includes_postgrest_diagnostic(self, urlopen):
        body = b'{"code":"PGRST202","message":"function not found in schema cache"}'
        error = HTTPError('https://project.supabase.co/rest/v1/rpc/claim_next_client_order', 404, 'Not Found', {}, io.BytesIO(body))
        urlopen.side_effect = error
        with self.assertRaisesRegex(RuntimeError, 'PGRST202'):
            _supabase_rpc('https://project.supabase.co', 'service-key', 'claim_next_client_order')

    def test_supabase_url_normalizes_optional_rest_suffix(self):
        self.assertEqual(_normalise_supabase_base('https://project.supabase.co/rest/v1/'), 'https://project.supabase.co')
        self.assertEqual(_normalise_supabase_base('https://project.supabase.co'), 'https://project.supabase.co')
        self.assertTrue(callable(execute_fulfillment_queue))

    @patch('urllib.request.urlopen')
    def test_rpc_does_not_duplicate_rest_v1_path(self, urlopen):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'[]'
        urlopen.return_value = response
        _supabase_rpc('https://project.supabase.co/rest/v1', 'service-key', 'claim_next_client_order')
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, 'https://project.supabase.co/rest/v1/rpc/claim_next_client_order')

    def test_css_minification(self):
        self.assertEqual(minify_css("/*x*/ .a { color: red; }"),".a{color:red;}")
    @patch("fulfillment.worker.read_public")
    def test_zip_has_real_report_schema_and_minified_asset(self, read):
        read.side_effect=[b'<title>Site</title><link rel="stylesheet" href="/x.css">',b'.a { color: red; }']
        with tempfile.TemporaryDirectory() as d:
            out=str(Path(d)/"a.zip")
            result=build_optimization_zip("https://example.com/",{"performance_score":72},out)
            self.assertEqual(result["assets_optimized"],1)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(
                    set(z.namelist()),
                    {
                        "audit_report.json",
                        "audit_summary.html",
                        "optimized_styles.css",
                        "schema_structured_data.json",
                        "implementation_guide.txt",
                    },
                )
                self.assertIn(".a{color:red;}", z.read("optimized_styles.css").decode())
                self.assertIn('"@type": "WebSite"', z.read("schema_structured_data.json").decode())
                self.assertNotIn("javascript", " ".join(z.namelist()).lower())
if __name__=="__main__": unittest.main()
