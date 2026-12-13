import unittest
from pipeline_watchdog import discover_with_fallback, summarize_repairs, recover_until_compliant

class PipelineWatchdogTests(unittest.TestCase):
    def test_fallback_runs_when_primary_is_empty(self):
        events=[]; result=discover_with_fallback(lambda:[],lambda:[{"domain":"example.com"}],events,"Hunter")
        self.assertEqual(len(result),1); self.assertIn("fallback activated",events[0])
    def test_fallback_runs_after_primary_timeout(self):
        events=[]
        def timeout(): raise TimeoutError()
        result=discover_with_fallback(timeout,lambda:[{"domain":"example.org"}],events,"OSM")
        self.assertEqual(result[0]["domain"],"example.org"); self.assertIn("TimeoutError",events[0])
    def test_fallback_failure_is_reported_without_fabricating_leads(self):
        events=[]
        def fail(): raise OSError()
        self.assertEqual(discover_with_fallback(fail,fail,events,"Hunter"),[]); self.assertIn("fallback failed",events[0])
    def test_summary_reports_verified_counts(self):
        value=summarize_repairs(["provider rotated"],archived_count=2,ready_count=1)
        self.assertIn("Archived stale/non-target records: 2",value); self.assertIn("dispatch-ready leads after all gates: 1",value)
    def test_recovery_rotates_until_two_compliant_candidates(self):
        events=[]; calls=[]
        def discover(q):
            calls.append(q); return [{"domain":q,"email":q+"@example.com","ok":len(calls)>1}]
        result=recover_until_compliant(["q1","q2","q3"],discover,lambda x:x.get("ok"),2,3,events,"Hunter")
        self.assertEqual(len(result),3); self.assertEqual(calls,["q1","q2","q3"])
        self.assertTrue(any("target 2 reached" in e for e in events))
    def test_recovery_deduplicates_and_is_bounded(self):
        events=[]
        result=recover_until_compliant(["q1","q2","q3"],lambda q:[{"domain":"same.com","email":"a@same.com"}],lambda x:True,2,2,events,"Hunter")
        self.assertEqual(len(result),1); self.assertIn("2 query attempt(s)",events[-1])

if __name__=="__main__": unittest.main()
