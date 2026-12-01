import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from benchmark_real_pr import EvidenceTools, score

class RealPRTests(unittest.TestCase):
    def test_unknown_tools_and_revision_escape_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/"pr.json").write_text("{}")
            tools=EvidenceTools(root,root/"out","all_llm")
            with self.assertRaisesRegex(ValueError,"Tool denied"):tools.dispatch("shell",{"command":"whoami"})
            with self.assertRaisesRegex(ValueError,"Revision denied"):tools.dispatch("run_check",{"revision":"../parent","check":"regression"})
            self.assertEqual(tools.commands,[])
    def test_equivalent_source_evidence_and_invented_quotes(self):
        names=["git_diff","git_history","base_regression","head_regression","head_suite","head_types","base_full","head_full","base_source_index.js","head_source_index.js"]
        records={name:{"text":"exact line"} for name in names}
        answer={"decision":"fix_verified","citations":[{"artifact":name,"quote":"exact line"} for name in names if name!="git_diff"]}
        self.assertTrue(score(json.dumps(answer),records,{"decision":"fix_verified"})["passed"])
        answer["citations"][0]["quote"]="invented"
        self.assertFalse(score(json.dumps(answer),records,{"decision":"fix_verified"})["passed"])
