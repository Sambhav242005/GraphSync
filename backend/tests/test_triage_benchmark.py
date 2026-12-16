import sys
import unittest
import json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from benchmark_ci_triage import CASES, grade

class GradingTests(unittest.TestCase):
    def test_cases_accept_correct_answers_and_reject_wrong_actions(self):
        for case,expected in CASES.items():
            answer={"unit_action":expected["unit"],"integration_action":expected["integration"],
                    "correction":expected["correction"],"evidence":[expected["data"][k].splitlines()[-1] for k in expected["sources"]]}
            self.assertTrue(grade(json.dumps(answer),case)["passed"],case)
            answer["unit_action"]="rerun"
            self.assertFalse(grade(json.dumps(answer),case)["passed"],case)
    def test_invented_citation_and_invalid_json_fail(self):
        answer={"unit_action":"fix","integration_action":"rerun","correction":"min(cap,base+jitter)","evidence":["invented"]}
        result=grade(json.dumps(answer))
        self.assertTrue(result["diagnosis_passed"])
        self.assertFalse(result["passed"])
        self.assertFalse(grade("not JSON")["passed"])

    def test_exact_subspan_with_artifact_label_is_valid(self):
        expected=CASES["regression"]
        answer={"unit_action":"fix","integration_action":"rerun","correction":"min(cap,base+jitter)",
                "evidence":[k+": "+expected["data"][k].splitlines()[-1] for k in expected["sources"]]}
        self.assertTrue(grade(json.dumps(answer))["passed"])

    def test_source_locations_and_comments_are_metadata(self):
        expected=CASES["regression"]
        answer={"unit_action":"fix","integration_action":"rerun","correction":"retry.js:19: min(cap,base+jitter) // restore cap", "evidence":[k+":1 "+expected["data"][k].splitlines()[-1] for k in expected["sources"]]}
        self.assertTrue(grade(json.dumps(answer))["passed"])
        answer["correction"]="min(cap,base+jitter)+5000"
        self.assertFalse(grade(json.dumps(answer))["passed"])
