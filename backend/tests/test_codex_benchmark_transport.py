import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from benchmark_codex import CodexChat, run_codex

class CodexTransportTests(unittest.TestCase):
    def test_action_usage_and_restrictions(self):
        def runner(command,**kwargs):
            output=Path(command[command.index("--output-last-message")+1])
            output.write_text(json.dumps({"kind":"tool","calls":[{"name":"read_artifact","arguments":'{"artifact":"diff"}'},{"name":"read_artifact","arguments":'{"artifact":"history"}'}],"answer":""}))
            self.assertIn("read-only",command)
            self.assertIn("shell_tool",command)
            self.assertEqual(kwargs["timeout"],180)
            events=[{"type":"turn.completed","usage":{"input_tokens":100,"output_tokens":20,"cached_input_tokens":50}}]
            return SimpleNamespace(returncode=0,stdout="\n".join(map(json.dumps,events)),stderr="")
        with tempfile.TemporaryDirectory() as directory,patch("benchmark_codex.shutil.which",return_value="codex.exe"):
            result=CodexChat(Path(directory),runner)("unused",{"model":"gpt-6.1-sol","messages":[],"tools":[{"function":{"name":"read_artifact"}}]})
        self.assertEqual(len(result["choices"][0]["message"]["tool_calls"]),2)
        self.assertEqual(result["usage"]["total_tokens"],120)
        self.assertEqual(result["usage"]["cached_input_tokens"],50)
        self.assertEqual(result["choices"][0]["message"]["tool_calls"][0]["function"]["name"],"read_artifact")
    def test_native_tool_use_invalidates_comparison(self):
        def runner(*args,**kwargs):
            return SimpleNamespace(returncode=0,stdout=json.dumps({"type":"item.completed","item":{"type":"command_execution"}}),stderr="")
        with tempfile.TemporaryDirectory() as directory,patch("benchmark_codex.shutil.which",return_value="codex.exe"):
            with self.assertRaisesRegex(RuntimeError,"Unexpected native tool"):
                CodexChat(Path(directory),runner)("unused",{"model":"gpt-6.1-sol","messages":[],"tools":[]})

    def test_completed_turn_survives_stalled_cli_shutdown(self):
        import time
        script="import sys,json,time;from pathlib import Path;Path(sys.argv[-1]).write_text('{}');print(json.dumps({'type':'turn.completed','usage':{'input_tokens':1,'output_tokens':1}}),flush=True);time.sleep(30)"
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/"decision.json"
            start=time.perf_counter()
            result=run_codex([sys.executable,"-c",script,"--output-last-message",str(output)],input="",cwd=directory,timeout=10)
            self.assertEqual(result.returncode,0)
            self.assertIn('"terminated_after_completed_turn": true',result.stdout)
            self.assertLess(time.perf_counter()-start,10)

    @unittest.skipUnless(sys.platform=="win32","Windows inherited handle regression")
    def test_descendant_log_handle_does_not_discard_completed_usage(self):
        import subprocess
        script="import sys,json,subprocess;from pathlib import Path;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],stdout=sys.stdout,stderr=sys.stderr,close_fds=False);Path(sys.argv[-1]+'.pid').write_text(str(p.pid));Path(sys.argv[-1]).write_text('{}');print(json.dumps({'type':'turn.completed','usage':{'input_tokens':1,'output_tokens':1}}),flush=True)"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            output=Path(directory)/"decision.json"
            try:
                result=run_codex([sys.executable,"-c",script,"--output-last-message",str(output)],input="",cwd=directory,timeout=10)
                self.assertEqual(result.returncode,0)
                self.assertIn('turn.completed',result.stdout)
            finally:
                pid=Path(str(output)+'.pid')
                if pid.exists():subprocess.run(['taskkill','/PID',pid.read_text(),'/T','/F'],capture_output=True)
