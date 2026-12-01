import unittest
from types import SimpleNamespace as N
from app.knowledge.pr_context import changed_lines, candidates

class PRContextTests(unittest.TestCase):
    def test_changed_lines_exclude_unchanged_context(self):
        diff="diff --git a/index.js b/index.js\n--- a/index.js\n+++ b/index.js\n@@ -9,3 +9,4 @@\n same\n-old\n+new\n+added\n same"
        result=changed_lines(diff)
        self.assertEqual(result['base']['index.js'],{10})
        self.assertEqual(result['head']['index.js'],{10,11})
    def test_related_candidates_do_not_exceed_two_hops(self):
        nodes=[N(id=str(i),kind='definition',name=str(i),path='index.js',evidence=N(span=N(start_line=i,end_line=i))) for i in range(1,5)]
        edges=[N(source_id=str(i),target_id=str(i+1),kind='call') for i in range(1,4)]
        selected,seeds=candidates(N(nodes=nodes,edges=edges),{'index.js':{1}})
        self.assertEqual(seeds,{'1'})
        self.assertEqual({n.id for n in selected},{'1','2','3'})
