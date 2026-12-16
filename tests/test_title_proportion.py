import io,sys,tempfile,unittest
from pathlib import Path
from zipfile import ZipFile,ZIP_STORED
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from kobo_title_proportion import inventory,gate,fix,measurements_ok

class TitleProportionTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.a=Path(self.tmp.name)/'a.epub';self.b=Path(self.tmp.name)/'b.epub';self.archive(self.a)
    def archive(self,path,wrong=False):
        im=io.BytesIO();Image.new('RGB',(182,146),'red').save(im,format='PNG')
        with ZipFile(path,'w') as z:
            z.writestr('mimetype','application/epub+zip',compress_type=ZIP_STORED)
            z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
            z.writestr('OEBPS/content.opf','<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="p" href="p.xhtml" media-type="application/xhtml+xml"/><item id="q" href="q.xhtml" media-type="application/xhtml+xml"/><item id="i" href="i.png" media-type="image/png"/></manifest><spine><itemref idref="p"/><itemref idref="q"/></spine></package>')
            z.writestr('OEBPS/p.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><h2><span class="bookcrafter-kindle-title-row" style="white-space:nowrap; width:auto"><img class="bookcrafter-chapter-sticker" alt="'+('nondecorative' if wrong else '')+'" aria-hidden="true" src="i.png" width="182" height="146" style="width:182px !important; height:146px !important;"/><span class="chapter-title-name" style="font-size:1.62em; white-space:nowrap"><span id="kobo.1.1">长标题允许自然换行</span></span></span></h2><p>正文</p></body></html>')
            z.writestr('OEBPS/q.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><body><p>普通正文</p></body></html>');z.writestr('OEBPS/i.png',im.getvalue())
    def measured(self,width=100):
        return [dict(viewport=[w,h],font_family=f,font_size=s,row=400,image=width,height=width*146/182,title=250 if width==100 else 200,gap=12,title_height=30,natural=[182,146],fit=True) for w,h in [(536,700),(600,800),(720,960)] for f,s in [('serif',16),('sans-serif',22),('monospace',28)]]
    def ledger(self,p=None,width=100,decision='visual_pass'):
        r=inventory(p or self.a);r['pages'][0].update(decision='reviewed',evidence='synthetic fixture',groups=[dict(index=1,selector='.bookcrafter-kindle-title-row',decision=decision,evidence='synthetic fixture',measurements=self.measured(width))]);r['pages'][1].update(decision='none',evidence='synthetic ordinary paragraph');return r
    def test_scan(self):self.assertEqual(inventory(self.a)['pages'][0]['recognized'][0]['risk'],'fixed_geometry_review')
    def test_pending(self):self.assertEqual(gate(self.a,inventory(self.a))['status'],'BLOCKED')
    def test_missing(self):
        r=self.ledger();r['pages'].pop();self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
    def test_none_bypass(self):
        r=self.ledger();r['pages'][0].update(decision='none',groups=[]);self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
    def test_measured(self):self.assertEqual(gate(self.a,self.ledger())['status'],'PASS')
    def test_oversize(self):self.assertEqual(gate(self.a,self.ledger(width=180))['status'],'BLOCKED')
    def test_intentional(self):self.assertEqual(gate(self.a,self.ledger(width=180,decision='intentional_proportion'))['status'],'PASS')
    def test_distortion(self):
        m=self.measured();m[0]['height']*=2;self.assertFalse(measurements_ok(m,'visual_pass'))
    def test_missing_combinations(self):self.assertFalse(measurements_ok(self.measured()[:3],'visual_pass'))
    def test_overflow(self):
        m=self.measured();m[0]['fit']=False;self.assertFalse(measurements_ok(m,'visual_pass'))
    def test_fix_local(self):
        fix(self.a,self.b,['OEBPS/p.xhtml']);r=inventory(self.b)['pages'][0]['recognized'][0];self.assertEqual((r['width'],r['height'],r['title_white_space']),('25%','auto','normal'))
        with ZipFile(self.a) as a,ZipFile(self.b) as b:
            self.assertEqual([n for n in a.namelist() if a.read(n)!=b.read(n)],['OEBPS/p.xhtml']);self.assertIn(b'kobo.1.1',b.read('OEBPS/p.xhtml'))
        self.assertEqual(gate(self.b,self.ledger(self.b))['status'],'PASS')
    def test_stale(self):
        fix(self.a,self.b,['OEBPS/p.xhtml']);self.assertEqual(gate(self.b,self.ledger())['status'],'BLOCKED')
    def test_overwrite(self):
        with self.assertRaises(ValueError):fix(self.a,self.a,['OEBPS/p.xhtml'])
    def test_unselected(self):
        with self.assertRaises(ValueError):fix(self.a,self.b,['OEBPS/q.xhtml'])
        self.assertFalse(self.b.exists())
    def test_not_decorative(self):
        p=Path(self.tmp.name)/'wrong.epub';self.archive(p,True)
        with self.assertRaises(ValueError):fix(p,self.b,['OEBPS/p.xhtml'])
        self.assertFalse(self.b.exists())
    def test_number_template(self):
        p=Path(self.tmp.name)/'number.epub'
        with ZipFile(self.a) as a,ZipFile(p,'w') as b:
            for info in a.infolist():
                data=a.read(info.filename)
                if info.filename=='OEBPS/p.xhtml':data=data.replace(b'bookcrafter-kindle-title-row',b'bookcrafter-title-decoration-layout').replace(b'chapter-title-name',b'chapter-title-number').replace(b'white-space:nowrap; width:auto',b'line-height:0; padding:0.0000em 0 0.0000em; width:auto')
                b.writestr(info,data)
        self.assertEqual(inventory(p)['pages'][0]['recognized'][0]['template'],'bookcrafter-title-decoration-layout')
        fix(p,self.b,['OEBPS/p.xhtml']);self.assertEqual(inventory(self.b)['pages'][0]['recognized'][0]['width'],'25%')
    def test_wrong_image_measurement(self):
        r=self.ledger();r['pages'][0]['groups'][0]['measurements'][0]['natural']=[364,292]
        self.assertEqual(gate(self.a,r)['status'],'BLOCKED')
