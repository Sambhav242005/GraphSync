import unittest
from types import SimpleNamespace
from app.knowledge.investigation import Investigation
from app.integrations.ollama import ModelUnavailable

class Provider:
    def choice(self, question, choices):
        return SimpleNamespace(value={"choice":"finish"},model="fake",input_tokens=1,output_tokens=1)
    def structured(self,*args,**kwargs):
        raise ModelUnavailable("offline")

class InvestigationTests(unittest.TestCase):
    def test_premature_finish_cannot_hide_sources_and_cache_is_shared(self):
        inv=Investigation({"a":"one","b":"two"},Provider(),scope="revision")
        result=inv.investigate("diagnose")
        self.assertTrue(result["coverage_complete"])
        self.assertEqual(len(result["evidence"]),2)
        self.assertNotIn("trace",result)
        self.assertIs(result,inv.investigate("diagnose"))
        with self.assertRaises(KeyError): inv.read("foreign")
    def test_failed_extraction_falls_back_and_retains_raw(self):
        raw="\n".join(["passed"]*30+["error: broken"])
        inv=Investigation({"log":raw},Provider())
        result=inv.investigate("diagnose")
        self.assertTrue(result["coverage_complete"])
        self.assertEqual(result["evidence"][0]["quotes"],["error: broken"])
        self.assertEqual(inv.read(result["evidence"][0]["evidence_id"])["text"],raw)
    def test_compact_filter_and_scope_identity(self):
        data={"log":"\n".join(["passed"]*30+["error: broken"])}
        one=Investigation(data,None,use_helpers=False,scope="one").investigate("diagnose")["evidence"][0]
        two=Investigation(data,None,use_helpers=False,scope="two").investigate("diagnose")["evidence"][0]
        self.assertEqual(one["quotes"],["error: broken"])
        self.assertEqual(one["lines"],[31])
        self.assertNotEqual(one["evidence_id"],two["evidence_id"])
    def test_source_budget_is_explicit(self):
        result=Investigation({"a":"x","b":"y"},None,max_sources=1,use_helpers=False).investigate("q")
        self.assertFalse(result["coverage_complete"])
        self.assertEqual(result["remaining_sources"],["b"])
