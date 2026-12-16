"""v1.9: automatic targeted decode-risk repair, blocking and preservation."""
import sys, tempfile, unittest
from pathlib import Path
from zipfile import ZipFile
from PIL import Image
from io import BytesIO
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from kobo_decode_gate import inspect,repair
from test_large_image_compat import package,jpg,png

class DecodeGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.src=Path(self.tmp.name)/'source.epub'; self.dst=Path(self.tmp.name)/'result.epub'
        package(self.src,normal_res=True)
    def tearDown(self): self.tmp.cleanup()
    def rewrite(self, updates):
        with ZipFile(self.src) as z: entries=[(i,z.read(i.filename)) for i in z.infolist()]
        with ZipFile(self.src,'w') as z:
            for i,data in entries: z.writestr(i,updates.pop(i.filename,data))
            for n,data in updates.items(): z.writestr(n,data)
    def risks(self): return {r['image']:r for r in inspect(self.src)['risk_images']}
    def test_front_risk_blocks(self):
        self.rewrite({'OEBPS/fm.jpg':jpg((3000,4000))})
        r=inspect(self.src); self.assertEqual(r['status'],'BLOCKED'); self.assertEqual(r['risk_images'][0]['spine_positions'],[1])
    def test_automatic_two_images_and_all_other_bytes(self):
        self.rewrite({'OEBPS/fm.jpg':jpg((3000,4000)), 'OEBPS/other.jpg':jpg((4000,3000))})
        before=self.src.read_bytes(); r=repair(self.src,self.dst); self.assertEqual(r['status'],'PASS'); self.assertEqual(self.src.read_bytes(),before)
        self.assertEqual(set(r['changed_files']),{'OEBPS/fm.jpg','OEBPS/other.jpg'})
        with ZipFile(self.src) as a,ZipFile(self.dst) as b:
            for n in a.namelist():
                if n not in r['changed_files']: self.assertEqual(a.read(n),b.read(n))
            for n,size in [('OEBPS/fm.jpg',(1280,1707)),('OEBPS/other.jpg',(1707,1280))]:
                with Image.open(BytesIO(b.read(n))) as im: im.load(); self.assertEqual(im.size,size)
    def test_css_background_is_candidate(self):
        self.rewrite({'OEBPS/art.jpg':jpg((4000,1000)), 'OEBPS/style.css':b'.x{background-image:url("art.jpg")} '})
        self.assertEqual(self.risks()['OEBPS/art.jpg']['action'],'AUTO_JPEG')
    def test_inline_css_candidate(self):
        self.rewrite({'OEBPS/art.jpg':jpg((4000,1000)), 'OEBPS/extra.xhtml':b'<html xmlns="http://www.w3.org/1999/xhtml"><body style="background:url(art.jpg)"/></html>'})
        self.assertEqual(self.risks()['OEBPS/art.jpg']['action'],'AUTO_JPEG')
    def test_manifest_cover_even_without_page(self):
        with ZipFile(self.src) as z: opf=z.read('OEBPS/content.opf')
        opf=opf.replace(b'</manifest>',b'<item id="art" href="art.jpg" media-type="image/jpeg" properties="cover-image"/></manifest>')
        self.rewrite({'OEBPS/content.opf':opf,'OEBPS/art.jpg':jpg((4000,1000))})
        self.assertEqual(self.risks()['OEBPS/art.jpg']['action'],'AUTO_JPEG')
    def test_unreferenced_image_preserved(self):
        self.rewrite({'OEBPS/unreferenced.jpg':jpg((4000,1000))})
        self.assertEqual(self.risks()['OEBPS/unreferenced.jpg']['action'],'NO_STATIC_REFERENCE_FOUND')
        r=repair(self.src,self.dst); self.assertEqual(r['status'],'PASS');self.assertEqual(r['changed_files'],[])
    def test_png_manual_block(self):
        self.rewrite({'OEBPS/art.png':png((4000,1000)), 'OEBPS/extra.xhtml':b'<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="art.png"/></body></html>'})
        self.assertEqual(self.risks()['OEBPS/art.png']['action'],'MANUAL_REQUIRED');self.assertEqual(repair(self.src,self.dst)['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_mismatched_format_blocks(self):
        self.rewrite({'OEBPS/fm.jpg':png((4000,1000))})
        self.assertEqual(self.risks()['OEBPS/fm.jpg']['action'],'MANUAL_REQUIRED')
    def test_malformed_markup_blocks(self):
        self.rewrite({'OEBPS/broken.xhtml':b'<html><body>'})
        self.assertEqual(repair(self.src,self.dst)['status'],'BLOCKED');self.assertFalse(self.dst.exists())
    def test_protect_original_and_existing_output(self):
        with self.assertRaises(ValueError): repair(self.src,self.src)
        self.dst.write_bytes(b'preserve')
        with self.assertRaises(ValueError): repair(self.src,self.dst)
        self.assertEqual(self.dst.read_bytes(),b'preserve')
    def test_normal_resolution_unchanged(self):
        self.assertEqual(inspect(self.src)['status'],'PASS');self.assertEqual(repair(self.src,self.dst)['changed_files'],[])
    def test_embedded_image_requires_manual_review(self):
        self.rewrite({'OEBPS/extra.xhtml':b'<html xmlns="http://www.w3.org/1999/xhtml"><body><img src="data:image/png;base64,AAAA"/></body></html>'})
        self.assertEqual(inspect(self.src)['status'],'BLOCKED')
