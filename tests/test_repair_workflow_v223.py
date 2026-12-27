"""Regression for safe CSS data-URI extraction and per-book repair continuation."""
import base64,hashlib,sys,tempfile,unittest
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from test_large_image_compat import package,jpg,png
from kobo_embedded_css import externalize
from kobo_decode_gate import inspect,repair
from kobo_image_format_gate import inspect as images
from kobo_repair_workflow import batch

class RepairWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.dir=Path(self.t.name)
        self.src=self.dir/'src.epub';self.dst=self.dir/'dst.epub'
        package(self.src,normal_res=True)
        with ZipFile(self.src) as z:opf=z.read('OEBPS/content.opf')
        opf=opf.replace(b'</manifest>',b'<item id="fm" href="fm.jpg" media-type="image/jpeg"/><item id="other" href="other.jpg" media-type="image/jpeg"/></manifest>')
        self.rewrite({'OEBPS/content.opf':opf})
    def tearDown(self):self.t.cleanup()
    def rewrite(self,updates):
        with ZipFile(self.src) as z:entries=[(i,z.read(i.filename)) for i in z.infolist()]
        with ZipFile(self.src,'w') as z:
            for i,data in entries:z.writestr(i,updates.pop(i.filename,data))
            for n,data in updates.items():z.writestr(n,data,compress_type=ZIP_DEFLATED)
    def uri(self,raw,mime='jpeg'):
        return 'data:image/'+mime+';base64,'+base64.b64encode(raw).decode()
    def css(self,s):self.rewrite({'OEBPS/Styles/a.css':s.encode('utf8')})
    def test_lossless_quoted_and_unquoted_dedup(self):
        raw=jpg((512,680));uri=self.uri(raw)
        css='/* unchanged */\r\n.a { background:url("'+uri+'"); color:red }\r\n.b { background: url('+uri+') }'
        self.css(css);before=self.src.read_bytes()
        self.assertEqual(inspect(self.src)['status'],'BLOCKED')
        r=repair(self.src,self.dst)
        self.assertEqual(r['status'],'PASS');self.assertEqual(inspect(self.dst)['status'],'PASS')
        self.assertEqual(images(self.dst)['status'],'PASS');self.assertEqual(self.src.read_bytes(),before)
        asset=r['embedded_css']['assets'][0];self.assertEqual(len(r['embedded_css']['assets']),1);self.assertEqual(len(asset['references']),2)
        with ZipFile(self.src) as a,ZipFile(self.dst) as b:
            self.assertEqual(b.read(asset['path']),raw)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),asset['sha256'])
            self.assertEqual(set(r['changed_files']),{'OEBPS/content.opf','OEBPS/Styles/a.css'})
            for n in a.namelist():
                if n not in r['changed_files']:self.assertEqual(a.read(n),b.read(n))
            expected=css.replace('url("'+uri+'")','url("../kobo-embedded/'+asset['sha256']+'.jpg")').replace('url('+uri+')','url("../kobo-embedded/'+asset['sha256']+'.jpg")')
            self.assertEqual(b.read('OEBPS/Styles/a.css').decode(),expected)
    def test_wrong_mime_blocks_without_output(self):
        self.css('.x{background:url("'+self.uri(png((30,40)))+'")}')
        r=repair(self.src,self.dst);self.assertEqual(r['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_invalid_payload_blocks(self):
        self.css('.x{background:url("data:image/png;base64,AAAA")}')
        self.assertEqual(repair(self.src,self.dst)['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_svg_is_not_silently_converted(self):
        self.css('.x{background:url("data:image/svg+xml;base64,PHN2Zy8+")}')
        self.assertEqual(repair(self.src,self.dst)['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_only_token_not_comment(self):
        uri=self.uri(jpg((20,30)));self.css('/* url("'+uri+'") */ .x{background:url("'+uri+'")}')
        r=externalize(self.src,self.dst);self.assertEqual(r['status'],'PASS')
        with ZipFile(self.dst) as z:self.assertIn(('/* url("'+uri+'") */').encode(),z.read('OEBPS/Styles/a.css'))
    def test_existing_output_untouched(self):
        self.css('.x{background:url("'+self.uri(jpg((20,30)))+'")}')
        self.dst.write_bytes(b'unrelated')
        with self.assertRaises(ValueError):externalize(self.src,self.dst)
        self.assertEqual(self.dst.read_bytes(),b'unrelated')
    def test_inline_data_still_blocks(self):
        self.rewrite({'OEBPS/extra.xhtml':b'<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="data:image/png;base64,AAAA"/></body></html>'})
        self.assertEqual(repair(self.src,self.dst)['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_batch_continues_after_bad_input(self):
        r=batch([self.dir/'missing.epub',self.src],self.dir/'work')
        self.assertEqual(len(r['books']),2)
        self.assertEqual(r['books'][0]['status'],'REPAIR_REQUIRED')
        self.assertIn('candidate',r['books'][1]);self.assertTrue(Path(r['books'][1]['candidate']).is_file())
        self.assertNotEqual(r['books'][1]['candidate'],str(self.src))
        self.assertEqual(r['books'][1]['checks']['candidate_image']['status'],'PASS')
        self.assertEqual(r['books'][1]['checks']['candidate_decode']['status'],'PASS')
