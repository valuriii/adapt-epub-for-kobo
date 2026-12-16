import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED

from PIL import Image

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/'scripts'))
from kobo_svg_art import scan,fix,verify,candidate,xml
from audit_epub import audit
from epub_toolkit import Book,absolute_target,image_refs,safe_raster_wrapper_change

X='<?xml version="1.0" encoding="utf-8"?>\n'

def page(fragment):
    return (X+'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Test</title></head><body>'+fragment+'</body></html>').encode('utf8')

def svg_page():
    return page('<div class="qmp"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 128 170" width="100%" height="100%"><image width="128" height="170" xlink:href="../Images/art.png"/></svg></div>')

def build(path):
    art=io.BytesIO()
    Image.new('RGB',(128,170),'white').save(art,format='PNG')
    names=[f'Text/page_{i:02d}.xhtml' for i in range(1,8)]
    xpages=[page('<p>封面</p>'),svg_page(),svg_page(),svg_page(),page('<p>正文原样保留</p>'),svg_page(),page('<p>结尾</p>')]
    entries=[f'<item id="a{i}" href="{p}" media-type="application/xhtml+xml"/>' for i,p in enumerate(names)]
    order=[f'<itemref idref="a{i}"/>' for i in range(len(names))]
    opf=(X+'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">test</dc:identifier></metadata><manifest>'+'\n'.join(entries)+'<item id="art" href="Images/art.png" media-type="image/png"/></manifest><spine>'+'\n'.join(order)+'</spine></package>').encode()
    cont=(X+'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>').encode()
    with ZipFile(path,'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml',cont,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/content.opf',opf,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/Images/art.png',art.getvalue(),compress_type=ZIP_DEFLATED)
        for n,b in zip(names,xpages):z.writestr('OEBPS/'+n,b,compress_type=ZIP_DEFLATED)

class TestSvgFix(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.source=Path(self.tmp.name)/'base.epub'
        self.target=Path(self.tmp.name)/'fixed.kepub.epub'
        build(self.source)
    def tearDown(self):self.tmp.cleanup()
    def test_select_contiguous_front_run_only(self):
        result=scan(self.source)
        self.assertEqual(len(result['candidates']),4)
        self.assertEqual(len(result['front_run']),3)
        self.assertEqual([n['page'] for n in result['outside_front_run']],['OEBPS/Text/page_06.xhtml'])
    def test_only_intended_pages_modified(self):
        result=fix(self.source,self.target)
        self.assertEqual(len(result['modified']),3)
        check=verify(self.source,self.target)
        self.assertEqual(check['errors'],[])
        with ZipFile(self.source) as a, ZipFile(self.target) as b:
            self.assertEqual(a.read('OEBPS/Images/art.png'),b.read('OEBPS/Images/art.png'))
            self.assertEqual(a.read('OEBPS/Text/page_06.xhtml'),b.read('OEBPS/Text/page_06.xhtml'))
            self.assertIn(b'kobo-fullpage-art',b.read('OEBPS/Text/page_02.xhtml'))
            self.assertNotIn(b'<svg',b.read('OEBPS/Text/page_02.xhtml'))
        self.assertEqual(audit(self.target,self.source)['errors'],[])
    def test_manual_selection_single_page(self):
        result=fix(self.source,self.target,'selected',pages=['*/page_06.xhtml'])
        self.assertEqual(result['modified'],['OEBPS/Text/page_06.xhtml'])
    def test_refuse_overwrite(self):
        with self.assertRaises(ValueError):fix(self.source,self.source)
    def test_decline_uncertain_geometry_and_rendering(self):
        path='OEBPS/Text/page_02.xhtml'
        with ZipFile(self.source) as z:
            original=z.read(path)
            variants={
                'missing viewBox':original.replace(b' viewBox="0 0 128 170"',b''),
                'missing dimensions':original.replace(b'<image width="128" height="170"',b'<image'),
                'non-finite geometry':original.replace(b'0 0 128 170',b'0 0 NaN 170'),
                'smaller image viewport':original.replace(b'<image width="128" height="170"',b'<image width="64" height="85"'),
                'opacity':original.replace(b'<svg ',b'<svg opacity="0.1" '),
                'SVG anchor':original.replace(b'<svg ',b'<svg id="illustration-anchor" '),
                'cropping':original.replace(b'<svg ',b'<svg preserveAspectRatio="xMidYMid slice" '),
            }
            for name,content in variants.items():
                with self.subTest(name=name):self.assertIsNone(candidate(z,path,xml(content)))
    def test_preserve_wrapper_anchor(self):
        path='OEBPS/Text/page_02.xhtml'
        self._rewrite(self.source,path,lambda b:b.replace(b'<div class="qmp">',b'<div id="artwork-anchor" class="qmp">'))
        fix(self.source,self.target)
        with ZipFile(self.target) as z:self.assertIn(b'id="artwork-anchor"',z.read(path))
    def test_detect_unrelated_page_changes(self):
        fix(self.source,self.target)
        self._rewrite(self.target,'OEBPS/Text/page_05.xhtml',lambda b:b.replace(b'<p>',b'<p id="unexpected-change">'))
        self.assertTrue(verify(self.source,self.target)['errors'])
    def test_full_verifier_accepts_only_safe_image_wrapper_changes(self):
        fix(self.source,self.target)
        before_book=Book(self.source);after_book=Book(self.target)
        path='OEBPS/Text/page_02.xhtml'
        source=before_book.roots[path]
        before=[(tag,absolute_target(path,uri)) for tag,uri in image_refs(source)]
        after=[(tag,absolute_target(path,uri)) for tag,uri in image_refs(after_book.roots[path])]
        self.assertTrue(safe_raster_wrapper_change(before_book,path,source,before,after))
        self.assertFalse(safe_raster_wrapper_change(before_book,path,source,before,[('img','OEBPS/Images/changed.png')]))
        complex_svg=xml(before_book.files[path].replace(b'<svg ',b'<svg opacity="0.5" '))
        self.assertFalse(safe_raster_wrapper_change(before_book,path,complex_svg,before,after))
    def _rewrite(self,file,path,edit):
        with ZipFile(file) as z:
            entries=[(i,edit(z.read(i.filename)) if i.filename==path else z.read(i.filename)) for i in z.infolist()]
        with ZipFile(file,'w') as z:
            for info,data in entries:z.writestr(info,data)

if __name__=='__main__':unittest.main()
