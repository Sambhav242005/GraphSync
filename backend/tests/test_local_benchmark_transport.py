import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from benchmark_local_minicpm import LocalChat

class LocalTransportTests(unittest.TestCase):
    def test_native_tool_roundtrip_preserves_names_arguments_and_usage(self):
        native={"message":{"role":"assistant","content":"","tool_calls":[{"function":{"name":"read_artifact","arguments":{"artifact":"diff"}}}]},"prompt_eval_count":20,"eval_count":5}
        client=LocalChat()
        body={"model":"local","messages":[{"role":"user","content":"test"}],"tools":[]}
        with patch("benchmark_local_minicpm.post",return_value=native) as send:
            result=client("local-url",body)
            self.assertEqual(result["usage"]["total_tokens"],25)
            assistant=result["choices"][0]["message"]
            body["messages"] += [assistant,{"role":"tool","tool_call_id":assistant["tool_calls"][0]["id"],"content":"evidence"}]
            client("local-url",body)
            payload=send.call_args.args[1]
            self.assertEqual(payload["messages"][-1]["tool_name"],"read_artifact")
            self.assertEqual(payload["messages"][-2]["tool_calls"][0]["function"]["arguments"],{"artifact":"diff"})
            self.assertFalse(payload["think"])
            self.assertNotIn("num_ctx",payload["options"])
            self.assertNotIn("num_predict",payload["options"])
