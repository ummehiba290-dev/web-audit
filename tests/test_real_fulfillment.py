import tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from fulfillment.worker import Page, minify_css, build_optimization_zip

class RealFulfillmentTests(unittest.TestCase):
    def test_html_metadata_and_assets(self):
        p=Page(); p.feed('<title>Example</title><meta name="description" content="Desc"><link rel="stylesheet" href="/x.css">')
        self.assertEqual(p.title,"Example"); self.assertEqual(p.css,["/x.css"])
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
                self.assertIn("audit/report.json",z.namelist())
                self.assertIn("schema/website.jsonld",z.namelist())
                self.assertEqual(z.read("optimized/css/0-x.css").decode(),".a{color:red;}")
if __name__=="__main__": unittest.main()
