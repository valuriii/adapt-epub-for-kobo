"""Regression tests for v1.2 Kobo chapter-end ornament aspect-ratio safeguard."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from PIL import Image
from lxml import etree

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'scripts'))
from kobo_image_aspect import scan,fix,verify
from kobo_svg_art import xml

X='<?xml version="1.0" encoding="UTF-8"?>\n'

def doc(body):
    return (X+'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Book</title></head><body>'+body+'</body></html>').encode('utf-8')

def create_book(path):
    art=io.BytesIO()
    Image.new('RGB',(1280,200),'white').save(art,format='PNG')
    front=io.BytesIO()
    Image.new('RGB',(128,170),'white').save(front,format='PNG')
    bookpages=[
       doc('<div class="qmp"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 128 170"><image width="128" height="170" xlink:href="../Images/front.png"/></svg></div>'),
       doc('<p>正文不变</p><div class="fengexian"><img src="../Images/art.png" style="width: 1280px; height: 200px;" alt=""/></div>'),
       doc('<div class="fengexian"><img src="../Images/art.png" style="height: 200px; width: 1280px;" alt=""/></div><p>文本</p>'),
       doc('<div class="fengexian"><img src="../Images/art.png" style="width: 100%; height: auto;" alt=""/></div>'),
       doc('<div class="chat"><img src="../Images/art.png" style="width: 1280px; height: 200px;" alt=""/></div>'),
       doc('<div class="fengexian"><img src="../Images/art.png" style="width: 200px; height: 200px;" alt=""/></div>'),
    ]
    files=[f'Text/page_{i:02d}.xhtml' for i in range(1,len(bookpages)+1)]
    opf=(X+'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book">x</dc:identifier></metadata><manifest>'+
         ''.join(f'<item id="p{i}" href="{n}" media-type="application/xhtml+xml"/>' for i,n in enumerate(files))+
         '<item id="img" href="Images/art.png" media-type="image/png"/><item id="front" href="Images/front.png" media-type="image/png"/></manifest><spine>'+
         ''.join(f'<itemref idref="p{i}"/>' for i in range(len(files)))+'</spine></package>').encode()
    container=(X+'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>').encode()
    with ZipFile(path,'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml',container,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/book.opf',opf,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/Images/art.png',art.getvalue(),compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/Images/front.png',front.getvalue(),compress_type=ZIP_DEFLATED)
        for n,data in zip(files,bookpages):z.writestr('OEBPS/'+n,data,compress_type=ZIP_DEFLATED)

class ChapterEndTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.src=Path(self.dir.name)/'original.epub'
        self.dst=Path(self.dir.name)/'fixed.kepub.epub'
        create_book(self.src)
    def tearDown(self):self.dir.cleanup()
    def test_scan_only_stretch_risks_with_confirmed_container(self):
        r=scan(self.src)
        self.assertEqual(r['candidate_images'],2)
        self.assertEqual(r['candidate_pages'],2)
        self.assertEqual([c['page'].split('/')[-1] for c in r['candidates']],['page_02.xhtml','page_03.xhtml'])
    def test_fix_is_local_and_aspect_preserving(self):
        r=fix(self.src,self.dst)
        self.assertEqual(r['modified_images'],2)
        self.assertEqual(r['changed_pages'],2)
        self.assertEqual(verify(self.src,self.dst)['errors'],[])
        with ZipFile(self.src) as a,ZipFile(self.dst) as b:
            for n in a.namelist():
                if n not in r['modified_paths']:self.assertEqual(a.read(n),b.read(n),n)
            self.assertEqual(a.read('OEBPS/Text/page_01.xhtml'),b.read('OEBPS/Text/page_01.xhtml'))
            img=xml(b.read('OEBPS/Text/page_02.xhtml')).xpath('//*[local-name()="img"]')[0]
            self.assertIn('height: auto !important',img.get('style'))
            self.assertIn('width: 100% !important',img.get('style'))
            self.assertNotIn('height: 200px',img.get('style'))
    def test_repair_idempotence_no_new_candidates(self):
        fix(self.src,self.dst)
        self.assertEqual(scan(self.dst)['candidate_images'],0)
    def test_page_selection(self):
        self.assertEqual(fix(self.src,self.dst,page_patterns=['*/page_03.xhtml'])['modified_images'],1)
    def test_refuse_overwrite(self):
        with self.assertRaises(ValueError):fix(self.src,self.src)
    def test_refuse_malformed_layouts_no_output(self):
        with self.assertRaises(ValueError):fix(self.src,self.dst,page_patterns=['*/page_06.xhtml'])
        self.assertFalse(self.dst.exists())

if __name__=='__main__':unittest.main()
