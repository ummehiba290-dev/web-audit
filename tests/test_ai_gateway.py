import io, json, os, unittest, urllib.error
from unittest.mock import patch
import ai_gateway

class FakeResponse:
    def __init__(self, text): self.text = text
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return json.dumps({"candidates":[{"content":{"parts":[{"text":self.text}]}}]}).encode()

def http_error(status, body=b'{"error":{"message":"model unavailable"}}'):
    return urllib.error.HTTPError("https://generativelanguage.googleapis.com/test",status,"mock",None,io.BytesIO(body))

class TestGeminiGatewayRecovery(unittest.TestCase):
    @patch.dict(os.environ, {"GEMINI_API_KEY":"test-key","GEMINI_MODEL":"gemini-1.5-flash"})
    @patch("ai_gateway.urllib.request.urlopen", return_value=FakeResponse('{"subject":"Subject","body":"Email body","tier":"Custom"}'))
    def test_uses_requested_gemini_15_flash_and_strict_system_json_mode(self, mocked):
        self.assertEqual(json.loads(ai_gateway.generate_text("test",system_prompt="JSON only"))["subject"],"Subject")
        request=mocked.call_args.args[0]
        payload=json.loads(request.data.decode())
        self.assertTrue(request.full_url.endswith("/models/gemini-1.5-flash:generateContent"))
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(payload["generationConfig"]["responseSchema"]["required"], ["subject", "body", "tier"])
        self.assertEqual(payload["system_instruction"]["parts"][0]["text"],"JSON only")
        self.assertEqual(payload["generationConfig"]["temperature"],0.2)
        self.assertEqual(payload["generationConfig"]["maxOutputTokens"],8192)

    @patch.dict(os.environ, {"GEMINI_API_KEY":"test-key","GEMINI_MODEL":"gemini-1.5-flash","GEMINI_FALLBACK_MODELS":"gemini-3.8-flash"})
    @patch("ai_gateway.urllib.request.urlopen")
    def test_retired_primary_falls_back_to_current_flash_model(self,mocked):
        mocked.side_effect=[http_error(404),FakeResponse('{"subject":"Backup","body":"Valid body","tier":"Custom"}')]
        self.assertEqual(json.loads(ai_gateway.generate_text("test",system_prompt="JSON only"))["subject"],"Backup")
        self.assertEqual(mocked.call_count,2)
        self.assertIn("/models/gemini-3.8-flash:generateContent",mocked.call_args.args[0].full_url)

    @patch.dict(os.environ,{},clear=True)
    @patch("ai_gateway.urllib.request.urlopen")
    def test_missing_key_raises_visible_configuration_error(self,mocked):
        with self.assertRaisesRegex(RuntimeError,"GEMINI_API_KEY is missing"):
            ai_gateway.generate_text("test",system_prompt="JSON only")
        mocked.assert_not_called()


    @patch.dict(os.environ, {"GEMINI_API_KEY":"test-key","GEMINI_MODEL":"gemini-3.8-flash","GEMINI_FALLBACK_MODELS":"gemini-3.5-flash-lite"})
    @patch("ai_gateway.urllib.request.urlopen")
    def test_invalid_json_from_primary_retries_fallback(self, mocked):
        mocked.side_effect=[FakeResponse("not json"), FakeResponse('{"subject":"Backup","body":"Valid body","tier":"Custom"}')]
        result=ai_gateway.generate_text("test",system_prompt="JSON only")
        self.assertEqual(json.loads(result)["subject"],"Backup")
        self.assertEqual(mocked.call_count,2)


    @patch.dict(os.environ, {"GEMINI_API_KEY":"test-key","GEMINI_MODEL":"gemini-3.8-flash","GEMINI_FALLBACK_MODELS":"gemini-3.5-flash-lite"})
    @patch("ai_gateway.urllib.request.urlopen")
    def test_429_switches_immediately_to_fallback(self, mocked):
        mocked.side_effect=[http_error(429),FakeResponse('{"subject":"Backup","body":"Valid body","tier":"Custom"}')]
        with patch("ai_gateway.time.sleep") as sleep:
            result=ai_gateway.generate_text("test",timeout=999,system_prompt="JSON only")
        self.assertEqual(json.loads(result)["subject"],"Backup")
        self.assertEqual(mocked.call_count,2)
        sleep.assert_not_called()
        self.assertIn("/models/gemini-3.5-flash-lite:generateContent",mocked.call_args.args[0].full_url)
        self.assertLessEqual(mocked.call_args.kwargs.get("timeout", 20),20)

    @patch.dict(os.environ, {"GEMINI_API_KEY":"test-key","GEMINI_MODEL":"gemini-3.8-flash","GEMINI_FALLBACK_MODELS":"gemini-3.5-flash-lite"})
    @patch("ai_gateway.urllib.request.urlopen")
    def test_503_switches_immediately_to_fallback(self, mocked):
        mocked.side_effect=[http_error(503),FakeResponse('{"subject":"Backup","body":"Valid body","tier":"Custom"}')]
        with patch("ai_gateway.time.sleep") as sleep:
            result=ai_gateway.generate_text("test",system_prompt="JSON only")
        self.assertEqual(json.loads(result)["subject"],"Backup")
        self.assertEqual(mocked.call_count,2)
        sleep.assert_not_called()

if __name__ == "__main__": unittest.main()
