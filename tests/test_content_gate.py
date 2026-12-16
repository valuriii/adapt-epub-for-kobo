import sys, unittest, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from kobo_content_gate import inventory, gate
import test_art_content
from kobo_art_content import fix

class ContentGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.a=Path(self.tmp.name)/'a.epub';self.b=Path(self.tmp.name)/'b.epub'
        test_art_content.ArtContentTest().archive(self.a)
    def test_pending(self):self.assertEqual(gate(self.a,inventory(self.a))['status'],'BLOCKED')
    def test_incomplete(self):
        r=inventory(self.a);r['pages']=[];self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
    def test_false_pass(self):
        r=inventory(self.a);r['pages'][0].update(decision='visual_pass',evidence='reviewed');self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
    def test_art_not_ordinary(self):
        r=inventory(self.a);r['pages'][0].update(decision='ordinary',evidence='reviewed');self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
    def test_intentional(self):
        r=inventory(self.a);r['pages'][0].update(decision='intentional_whitespace',evidence='original artistic design reviewed');self.assertEqual(gate(self.a,r)['status'],'PASS')
    def test_fixed(self):
        fix(self.a,self.b,'OEBPS/p.xhtml');r=inventory(self.b);r['pages'][0].update(decision='visual_pass',evidence='synthetic review record');self.assertEqual(gate(self.b,r)['status'],'PASS')
    def test_stale(self):
        r=inventory(self.a);fix(self.a,self.b,'OEBPS/p.xhtml');self.assertEqual(gate(self.b,r)['status'],'BLOCKED')
