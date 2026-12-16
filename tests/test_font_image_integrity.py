import io,sys,tempfile,unittest,zipfile
from pathlib import Path
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import kobo_font_image_integrity as k

class V18(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'book.epub'
        b=io.BytesIO();Image.new('RGB',(80,107),'white').save(b,'JPEG');self.image=b.getvalue()
        self.opf='''<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata><meta name="cover" content="cover.png"/></metadata><manifest><item id="cover.png" href="Images/cover.png" media-type="image/png"/><item id="c" href="Text/c.xhtml" media-type="application/xhtml+xml"/><item id="css" href="Styles/main.css" media-type="text/css"/></manifest><spine><itemref idref="c"/></spine></package>'''
        self.page='''<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第1章</title><link href="../Styles/main.css" rel="stylesheet"/></head><body><div class="title-num"><img class="logo-head" src="../Images/cover.png"/><div class="word"><h2>第1章</h2></div></div><p>正文。</p></body></html>'''
        self.css='body {font-family: "宋体";margin:0} p {font-family:"宋体";text-indent:2em} h2 {font-family: "艺术字"} p.note {font-family: "楷体"} .logo-head {float:left;width:3em} div.title-num img.logo-head {display:table-cell;width:4em} .background {background-image:url("../Images/cover.png")} @font-face {font-family: "艺术字";src:url("font.ttf")} '
        self.make()
    def tearDown(self):self.tmp.cleanup()
    def make(self, extra=None):
        data={'mimetype':b'application/epub+zip','META-INF/container.xml':b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>','OEBPS/content.opf':self.opf.encode(),'OEBPS/Images/cover.png':self.image,'OEBPS/Text/c.xhtml':self.page.encode(),'OEBPS/Styles/main.css':self.css.encode(),'OEBPS/Styles/font.ttf':b'font resource'};data.update(extra or {})
        with zipfile.ZipFile(self.path,'w') as z:
            for n,b in data.items():z.writestr(n,b)
    def transform(self,im=(),font=(),pages=()):
        with zipfile.ZipFile(self.path) as z:return k.transform(z,im,font,pages)
    def test_scan_readonly(self):
        before=self.path.read_bytes()
        with zipfile.ZipFile(self.path) as z:r=k.scan(z)
        self.assertEqual(before,self.path.read_bytes());self.assertEqual(r['raster_issues'][0]['actual'],'JPEG');self.assertEqual(len(r['chapter_title_candidates']),1);self.assertEqual(sum(x['simple_body_p'] for v in r['font_candidates'] for x in v['rules']),2)
    def test_rename_without_reencoding(self):
        d,info=self.transform(['OEBPS/Images/cover.png']);self.assertNotIn('OEBPS/Images/cover.png',d);self.assertEqual(d['OEBPS/Images/cover.jpg'],self.image);self.assertIn(b'image/jpeg',d['OEBPS/content.opf']);self.assertIn(b'content="cover.png"',d['OEBPS/content.opf']);self.assertIn(b'../Images/cover.jpg',d['OEBPS/Text/c.xhtml']);self.assertIn(b'../Images/cover.jpg',d['OEBPS/Styles/main.css']);self.assertEqual(d['OEBPS/Styles/font.ttf'],b'font resource')
    def test_collision_refused(self):
        self.make({'OEBPS/Images/cover.jpg':self.image})
        with self.assertRaises(ValueError):self.transform(['OEBPS/Images/cover.png'])
    def test_unresolved_reference_refused(self):
        self.make({'OEBPS/script.js':b'var x="cover.png";'})
        with self.assertRaises(ValueError):self.transform(['OEBPS/Images/cover.png'])
    def test_unlock_only_general_rules(self):
        d,info=self.transform(font=['OEBPS/Styles/main.css']);s=d['OEBPS/Styles/main.css'].decode();self.assertEqual(info['font_rules']['OEBPS/Styles/main.css'],2);self.assertNotIn('宋体',s);self.assertIn('艺术字',s);self.assertIn('楷体',s);self.assertIn('text-indent:2em',s);self.assertEqual(d['OEBPS/Text/c.xhtml'],self.page.encode())
    def test_shorthand_and_nested_audited_not_removed(self):
        s='@media screen {p {font: 1em serif}} body {font-family:inherit} p {font-family:serif} h2 {font-family:Custom}'
        self.assertTrue(any(x['property']=='font' and x['context'] for x in k.font_candidates(s)));out,n=k.unlock(s);self.assertEqual(n,1);self.assertIn('font: 1em serif',out);self.assertIn('font-family:inherit',out);self.assertIn('font-family:Custom',out)
    def test_title_text_and_src_preserved(self):
        d,info=self.transform(pages=['OEBPS/Text/c.xhtml']);r=k.parse(d['OEBPS/Text/c.xhtml']);orig=k.parse(self.page.encode());ns={'h':k.XHTML};self.assertEqual(r.xpath('string(h:body)',namespaces=ns),orig.xpath('string(h:body)',namespaces=ns));self.assertEqual(r.xpath('//h:img/@src',namespaces=ns),orig.xpath('//h:img/@src',namespaces=ns));self.assertIn('width:18%',k.STYLE);self.assertIn('float:none',k.STYLE);self.assertIn('height:auto',k.STYLE);self.assertIn('kobo-v18-title',d['OEBPS/Text/c.xhtml'].decode());self.assertEqual(list(k.title_candidates(r)),[]);self.assertEqual(d['OEBPS/Styles/main.css'],self.css.encode())
    def test_complex_title_refused(self):
        self.page=self.page.replace('class="logo-head"','class="logo-head" style="position:absolute"');self.make()
        with self.assertRaises(ValueError):self.transform(pages=['OEBPS/Text/c.xhtml'])
    def test_nonspine_title_refused(self):
        self.make({'OEBPS/Text/other.xhtml':self.page.encode()})
        with self.assertRaises(ValueError):self.transform(pages=['OEBPS/Text/other.xhtml'])
    def test_corrupt_raster_reported(self):
        self.make({'OEBPS/Images/cover.png':b'bad image'})
        with zipfile.ZipFile(self.path) as z:self.assertIn('error',k.scan(z)['raster_issues'][0])
    def test_inline_audit(self):
        self.page=self.page.replace('<p>','<p style="font-family: serif">');self.make()
        with zipfile.ZipFile(self.path) as z:self.assertEqual(len(k.scan(z)['inline_font_candidates']),1)
