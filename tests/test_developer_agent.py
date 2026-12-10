import json, os, tempfile, unittest
from unittest.mock import patch
from developer_agent import parse_model_output, validate_generated_files, generate_project, static_fallback_files, SYSTEM_PROMPT

GOOD_HTML = """<!doctype html><html><head><title>Ummehiba Enterprises</title><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><header>Ummehiba Enterprises</header><main><h1>Build better</h1><form><input name="email"></form></main></body></html>"""
GOOD_FILES = {
 "index.html": GOOD_HTML, "style.css": "body { margin: 0; }", "app.js": "void 0;",
 "api/chat.js": "module.exports = async function(req,res){return res.status(200).json({reply:'ok'});};"
}

class TestDeveloperAgent(unittest.TestCase):
    def test_accepts_all_required_files_and_semantic_html(self):
        self.assertEqual(set(validate_generated_files(GOOD_FILES)),set(GOOD_FILES))

    def test_rejects_missing_form_or_api_file(self):
        bad={**GOOD_FILES,"index.html":GOOD_HTML.replace("<form>","<div>").replace("</form>","</div>")}
        with self.assertRaises(ValueError): validate_generated_files(bad)
        with self.assertRaises(ValueError): validate_generated_files({k:v for k,v in GOOD_FILES.items() if k!="api/chat.js"})

    def test_rejects_path_traversal_and_unapproved_files(self):
        with self.assertRaises(ValueError): validate_generated_files({**GOOD_FILES,"../secret":"no"})
        with self.assertRaises(ValueError): validate_generated_files({**GOOD_FILES,"package.json":"{}"})

    def test_rejects_inline_script_and_handlers(self):
        with self.assertRaises(ValueError): validate_generated_files({**GOOD_FILES,"index.html":GOOD_HTML.replace("</main>","<script>alert(1)</script></main>")})
        with self.assertRaises(ValueError): validate_generated_files({**GOOD_FILES,"index.html":GOOD_HTML.replace("<h1>",'<h1 onclick="alert(1)">')})

    def test_parses_clean_and_fenced_json(self):
        raw=json.dumps({"files":GOOD_FILES})
        self.assertEqual(set(parse_model_output(raw)),set(GOOD_FILES))
        fence=chr(96)*3
        self.assertEqual(set(parse_model_output(fence+"json\n"+raw+"\n"+fence)),set(GOOD_FILES))


    def test_parses_delimited_files_without_json_escaping(self):
        raw = (
            "<<<FILE:index.html>>>\n" + GOOD_HTML + "\n<<<END:index.html>>>\n"
            "<<<FILE:style.css>>>\nbody { color: white; }\n<<<END:style.css>>>\n"
            "<<<FILE:app.js>>>\nconsole.log('ready');\n<<<END:app.js>>>"
        )
        files = parse_model_output(raw)
        self.assertIn("color: white", files["style.css"])
        self.assertIn("console.log", files["app.js"])
        self.assertIn("api/chat.js", files)

    def test_extracts_embedded_style_and_script_from_pure_html(self):
        html = GOOD_HTML.replace("</head>", "<style>body { color: purple; }</style></head>")
        html = html.replace("</body>", "<script>document.body.dataset.ready='yes';</script></body>")
        files = parse_model_output(html)
        self.assertIn("color: purple", files["style.css"])
        self.assertIn("dataset.ready", files["app.js"])
        self.assertIn('<link rel="stylesheet" href="style.css">', files["index.html"])
        self.assertIn('<script src="app.js" defer></script>', files["index.html"])
        self.assertNotIn("<style", files["index.html"])
        self.assertNotIn("dataset.ready", files["index.html"])

    def test_pure_html_without_embedded_assets_gets_safe_empty_assets(self):
        files = parse_model_output(GOOD_HTML)
        self.assertEqual(files["app.js"], "void 0;")
        self.assertIn("style.css", files["index.html"])
        self.assertIn("app.js", files["index.html"])

    def test_recovers_markdown_html_css_and_javascript_after_invalid_json(self):
        fence = chr(96) * 3
        raw = (
            "Not valid JSON\n" + fence + "html\n" + GOOD_HTML + "\n" + fence + "\n"
            + fence + "css\nbody { color: white; }\n" + fence + "\n"
            + fence + "javascript\nconsole.log('ready');\n" + fence
        )
        files = parse_model_output(raw)
        self.assertIn("<main>", files["index.html"])
        self.assertIn("color: white", files["style.css"])
        self.assertIn("console.log", files["app.js"])
        self.assertIn("api/chat.js", files)

    def test_sanitizes_unescaped_newlines_inside_json_strings(self):
        raw = '{"files":{"index.html":' + json.dumps(GOOD_HTML) + ',"style.css":"body {\n color: red;\r\n}","app.js":"void 0;","api/chat.js":' + json.dumps(GOOD_FILES["api/chat.js"]) + '}}'
        files = parse_model_output(raw)
        self.assertIn("color: red", files["style.css"])

    def test_fallback_has_company_details_no_placeholders_and_ai_chat(self):
        files=static_fallback_files(); html=files["index.html"]
        for item in ("Ummehiba Enterprises","ummehiba290@gmail.com","71-75 Shelton Street, Covent Garden","$349","$549","$1,200+","<header","<main","<form","chat-toggle"):
            self.assertIn(item,html)
        self.assertNotIn("[Placeholder",html)
        self.assertNotIn("Internal Test Project",html)
        self.assertIn("process.env.GEMINI_API_KEY",files["api/chat.js"])

    @patch.dict(os.environ,{"GITHUB_STEP_SUMMARY":"","REQUIRE_AI_GENERATION":"true"})
    @patch("developer_agent.generate_text",side_effect=[RuntimeError("primary quota 429"),RuntimeError("repair model 404")])
    def test_ai_failures_are_logged_and_no_fallback_deployed(self,mocked):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(RuntimeError,"primary quota 429"):
                generate_project("Build a website for a sample client with a contact form.",temp)
            self.assertEqual(os.listdir(temp),[])
            self.assertEqual(mocked.call_count,2)

    def test_ai_exceptions_are_written_verbatim_to_actions_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            summary = os.path.join(temp, "summary.md")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": summary, "REQUIRE_AI_GENERATION": "true"}):
                with patch("developer_agent.generate_text", side_effect=[RuntimeError("Gemini HTTP 429 quota exceeded"), RuntimeError("repair HTTP 404 model not found")]):
                    with self.assertRaises(RuntimeError):
                        generate_project("Build a website for a sample client with a contact form.", temp)
            with open(summary, encoding="utf-8") as handle:
                report = handle.read()
            self.assertIn("RuntimeError: Gemini HTTP 429 quota exceeded", report)
            self.assertIn("RuntimeError: repair HTTP 404 model not found", report)

    @patch("developer_agent.generate_text",return_value=json.dumps({"files":GOOD_FILES}))
    def test_writes_files_and_uses_strict_system_prompt(self,mocked):
        with tempfile.TemporaryDirectory() as temp:
            result=generate_project("Build a website for a sample client with a contact form.",temp)
            self.assertEqual(set(result),set(GOOD_FILES))
            self.assertTrue(os.path.isfile(os.path.join(temp,"api","chat.js")))
            self.assertEqual(mocked.call_args.kwargs["system_prompt"],SYSTEM_PROMPT)

if __name__ == "__main__": unittest.main()
