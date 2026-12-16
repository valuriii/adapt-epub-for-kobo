import sys, unittest, tempfile, io
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
from PIL import Image, ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from kobo_art_content import measure, scan, fix

class ArtContentTest(unittest.TestCase):
    def art(self):
        im=Image.new('RGB',(108,240),'white'); ImageDraw.Draw(im).rectangle((4,48,103,191),fill='black'); return im
    def test_vertical(self):
        r=measure(self.art(),pad=2);self.assertEqual(r['crop'],[0,46,108,194]);self.assertTrue(r['candidate'])
    def test_horizontal(self):
        im=self.art().transpose(Image.Transpose.ROTATE_90);self.assertEqual(measure(im,pad=2)['crop'],[46,0,194,108])
    def test_no_crop(self):
        self.assertFalse(measure(Image.new('RGB',(100,100),'black'))['candidate'])
    def test_white(self):
        self.assertIsNone(measure(Image.new('RGB',(100,100),'white')))
    def test_transparent(self):
        self.assertIsNone(measure(Image.new('RGBA',(100,100),'white')))
    def test_faint_pixel_preserved(self):
        im=self.art();im.putpixel((10,1),(254,255,255));self.assertEqual(measure(im,pad=2)['crop'][1],0)
    def archive(self,path,extra=''):
        img=io.BytesIO();self.art().resize((1080,2400),Image.Resampling.NEAREST).save(img,format='PNG')
        with ZipFile(path,'w') as z:
            z.writestr('mimetype','application/epub+zip',compress_type=ZIP_STORED)
            z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
            z.writestr('OEBPS/content.opf','<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="p" href="p.xhtml" media-type="application/xhtml+xml"/><item id="i" href="i.png" media-type="image/png"/></manifest><spine><itemref idref="p"/></spine></package>')
            z.writestr('OEBPS/p.xhtml','<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><div><img class="kobo-portrait-image" src="i.png"/></div>'+extra+'</body></html>');z.writestr('OEBPS/i.png',img.getvalue())
    def test_archive_crop_and_original(self):
        with tempfile.TemporaryDirectory() as td:
            a=Path(td)/'a.epub';b=Path(td)/'b.epub';self.archive(a)
            self.assertEqual(len(scan(a)['review_required']),1)
            r=fix(a,b,'OEBPS/p.xhtml'); self.assertTrue(r['source_image_preserved']);self.assertEqual(len(scan(b)['review_required']),0)
            with ZipFile(a) as za,ZipFile(b) as zb:self.assertEqual(za.read('OEBPS/i.png'),zb.read('OEBPS/i.png'))
    def test_mixed_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            a=Path(td)/'a.epub';self.archive(a,'<p>正文</p>');self.assertEqual(scan(a)['records'],[])
    def test_overwrite_refused(self):
        with tempfile.TemporaryDirectory() as td:
            a=Path(td)/'a.epub';self.archive(a)
            with self.assertRaises(ValueError):fix(a,a,'OEBPS/p.xhtml')
