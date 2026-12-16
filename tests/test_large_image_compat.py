"""Regression tests for v1.7's scoped oversized-image and cover SVG handling."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
from PIL import Image
from lxml import etree

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from kobo_large_image import scan,fix,verify,cover_candidate,is_risky,patch_wrapper

X='http://www.w3.org/1999/xhtml'
PROLOG='<?xml version="1.0" encoding="utf-8"?>'

def jpg(size):
    im=Image.new('RGB',size,(170,160,140))
    b=io.BytesIO();im.save(b,format='JPEG',quality=88);return b.getvalue()

def png(size):
    im=Image.new('RGB',size,(170,160,140))
    b=io.BytesIO();im.save(b,format='PNG');return b.getvalue()

def package(path,unsafe_cover=False,non_jpeg=False,normal_res=False):
    size=(1000,1200) if normal_res else (2000,2700)
    a=jpg(size);b=png(size) if non_jpeg else jpg(size)
    xtra='<rect width="5" height="5"/>' if unsafe_cover else ''
    cover=(PROLOG+'''<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Cover</title></head><body><div style="text-align:center"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="100%" height="100%" viewBox="0 0 2000 2700"><image width="2000" height="2700" xlink:href="fm.jpg"/>'''+xtra+'''</svg></div></body></html>''').encode()
    if normal_res:cover=cover.replace(b'viewBox="0 0 2000 2700"',b'viewBox="0 0 1000 1200"').replace(b'width="2000" height="2700"',b'width="1000" height="1200"')
    page=(PROLOG+'''<html xmlns="http://www.w3.org/1999/xhtml"><head><title>人物</title></head><body><img src="other.png"/><p>人物简介</p></body></html>''').encode() if non_jpeg else (PROLOG+'''<html xmlns="http://www.w3.org/1999/xhtml"><head><title>人物</title></head><body><img src="other.jpg"/><p>人物简介</p></body></html>''').encode()
    chapter=(PROLOG+'''<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head><body><p>这里是原文正文，不可改写。</p></body></html>''').encode()
    opf=(PROLOG+'''<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest><item id="c" href="cover.xhtml" media-type="application/xhtml+xml"/><item id="p" href="person.xhtml" media-type="application/xhtml+xml"/><item id="t" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/><itemref idref="p"/><itemref idref="t"/></spine></package>''').encode()
    cont=(PROLOG+'''<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" /></rootfiles></container>''').encode()
    with ZipFile(path,'w') as z:
        z.writestr('mimetype','application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml',cont,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/content.opf',opf,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/cover.xhtml',cover,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/person.xhtml',page,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/chapter.xhtml',chapter,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/fm.jpg',a,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/other.png' if non_jpeg else 'OEBPS/other.jpg',b,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/unrelated.ttf',b'not an actual font, preserve bytes',compress_type=ZIP_DEFLATED)

class LargeImageTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.src=Path(self.tmp.name)/'source.epub'
        self.dst=Path(self.tmp.name)/'out.kepub.epub'
        package(self.src)
    def tearDown(self):self.tmp.cleanup()
    def test_default_risk_threshold_boundary(self):
        self.assertTrue(is_risky({'width':4020,'height':5360}))
        self.assertTrue(is_risky({'width':2580,'height':5592}))
        self.assertFalse(is_risky({'width':1280,'height':1707}))
    def test_detect_large_images_with_adjustable_risk_threshold(self):
        result=scan(self.src,mp=5,edge=4000)
        self.assertEqual(result['status'],'REVIEW_REQUIRED')
        self.assertEqual([x['image'] for x in result['risk_images']],['OEBPS/fm.jpg','OEBPS/other.jpg'])
        self.assertEqual(result['risk_images'][0]['spine_positions'],[1])
        self.assertEqual(result['risky_svg_wrappers'][0]['page'],'OEBPS/cover.xhtml')
    def test_original_scan_readonly(self):
        before=self.src.read_bytes();scan(self.src);self.assertEqual(before,self.src.read_bytes())
    def test_manual_selection_required(self):
        with self.assertRaises(ValueError):fix(self.src,self.dst,[])
        self.assertFalse(self.dst.exists())
    def test_reject_image_below_risk_threshold(self):
        with self.assertRaises(ValueError):fix(self.src,self.dst,['OEBPS/fm.jpg'])
        self.assertFalse(self.dst.exists())
    def test_only_requested_files_modified(self):
        out=fix(self.src,self.dst,['OEBPS/fm.jpg'],'OEBPS/cover.xhtml',mp=5)
        self.assertEqual(set(out['changed_files']),{'OEBPS/fm.jpg','OEBPS/cover.xhtml'})
        self.assertFalse(out['verification']['errors'])
        with ZipFile(self.src) as a,ZipFile(self.dst) as b:
            self.assertEqual(a.read('OEBPS/other.jpg'),b.read('OEBPS/other.jpg'))
            self.assertEqual(a.read('OEBPS/chapter.xhtml'),b.read('OEBPS/chapter.xhtml'))
            self.assertEqual(a.read('OEBPS/unrelated.ttf'),b.read('OEBPS/unrelated.ttf'))
            self.assertEqual(b.infolist()[0].filename,'mimetype')
            self.assertEqual(b.getinfo('mimetype').compress_type,ZIP_STORED)
            self.assertEqual(b.testzip(),None)
            with Image.open(io.BytesIO(b.read('OEBPS/fm.jpg'))) as im:
                self.assertEqual(im.size,(1264,1707))
            cover=b.read('OEBPS/cover.xhtml')
            self.assertIn(b'class="kobo-safe-cover-image"',cover)
            self.assertNotIn(b'<svg',cover)
    def test_verify_detects_unexpected_file_edits(self):
        fix(self.src,self.dst,['OEBPS/fm.jpg'],'OEBPS/cover.xhtml',mp=5)
        with ZipFile(self.dst) as a:
            data={i.filename:a.read(i.filename) for i in a.infolist()};infos=a.infolist()
        data['OEBPS/chapter.xhtml']=data['OEBPS/chapter.xhtml'].replace('不可改写'.encode(),'被修改了'.encode())
        poisoned=Path(self.tmp.name)/'tampered.epub'
        with ZipFile(poisoned,'w') as z:
            for info in infos:z.writestr(info,data[info.filename])
        result=verify(self.src,poisoned,['OEBPS/fm.jpg'],'OEBPS/cover.xhtml')
        self.assertTrue(any('Unexpected change' in s for s in result['errors']))
    def test_reject_cover_svg_with_vector(self):
        src=Path(self.tmp.name)/'vector.epub';package(src,unsafe_cover=True)
        with ZipFile(src) as z:self.assertIsNone(cover_candidate(z,'OEBPS/cover.xhtml'))
        with self.assertRaises(ValueError):fix(src,self.dst,['OEBPS/fm.jpg'],'OEBPS/cover.xhtml',mp=5)
        self.assertFalse(self.dst.exists())
    def test_reject_png_for_lossy_auto_optimization(self):
        src=Path(self.tmp.name)/'png.epub';package(src,non_jpeg=True)
        with self.assertRaises(ValueError):fix(src,self.dst,['OEBPS/other.png'],mp=5)
        self.assertFalse(self.dst.exists())
    def test_cannot_overwrite_input_or_existing_output(self):
        with self.assertRaises(ValueError):fix(self.src,self.src,['OEBPS/fm.jpg'],mp=5)
        fix(self.src,self.dst,['OEBPS/fm.jpg'],mp=5)
        with self.assertRaises(FileExistsError):fix(self.src,self.dst,['OEBPS/fm.jpg'],mp=5)
    def test_wrapper_only_repair_preserves_all_images(self):
        report=fix(self.src,self.dst,[],'OEBPS/cover.xhtml',mp=5)
        self.assertEqual(report['changed_files'],['OEBPS/cover.xhtml'])
        with ZipFile(self.src) as src,ZipFile(self.dst) as dst:
            self.assertEqual(src.read('OEBPS/fm.jpg'),dst.read('OEBPS/fm.jpg'))
            self.assertEqual(src.read('OEBPS/other.jpg'),dst.read('OEBPS/other.jpg'))
    def test_normal_res_image_skipped(self):
        src=Path(self.tmp.name)/'small.epub';package(src,normal_res=True)
        report=scan(src)
        self.assertEqual(len(report['risk_images']),0)
        self.assertEqual(report['status'],'REVIEW_REQUIRED') # SVG height still percent

if __name__=='__main__':unittest.main()
