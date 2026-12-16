import io
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from PIL import Image
from lxml import etree

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from kobo_insert_page import scan, fix, verify, _safe_image
from kobo_vertical_audit import audit
from kobo_svg_art import X
from audit_epub import audit as audit_epub

PROLOG='<?xml version="1.0" encoding="utf-8"?>'
def page(body,head=''):
    return (PROLOG+f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>test</title>{head}</head><body>{body}</body></html>').encode()

def insert(name,iw=800,ih=1080,svg_extra='',body_extra=''):
    return page(f'<div class="qmp"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="118%" height="110%" viewBox="0 0 {iw} {ih}"><image width="{iw}" height="{ih}" xlink:href="../Images/{name}.png"/>{svg_extra}</svg></div>{body_extra}',
                '<style>html,body{margin:0;padding:0}div.qmp{margin:-3.7% -9% -8%}</style>')

def make_epub(path):
    imgs={}
    for n,s in [('i1',(800,1080)),('i2',(800,1080)),('i3',(764,1080)),('i4',(800,1080)),('notmatch',(600,600))]:
        out=io.BytesIO();Image.new('RGB',s,'white').save(out,format='PNG');imgs[n]=out.getvalue()
    docs={
      'ins1.xhtml':insert('i1'),
      'ins2.xhtml':insert('i2'),
      'ins3.xhtml':insert('i3',764,1080),
      'chapter.xhtml':page('<div class="toutu"><img src="../Images/i1.png"/></div><p>正文不允许更改。</p>'),
      'vector.xhtml':insert('i4',svg_extra='<rect xmlns="http://www.w3.org/2000/svg" x="0" y="0" width="1" height="1"/>'),
      'withtext.xhtml':insert('i4',body_extra='<p>图文混排</p>'),
      'badratio.xhtml':insert('notmatch',800,1080),
      'last.xhtml':page('<p>完结。</p>'),
    }
    names=list(docs)
    manifests=''.join(f'<item id="page{i}" href="Text/{n}" media-type="application/xhtml+xml"/>' for i,n in enumerate(names))
    manifests+=''.join(f'<item id="im{n}" href="Images/{n}.png" media-type="image/png"/>' for n in imgs)
    spine=''.join(f'<itemref idref="page{i}"/>' for i in range(len(names)))
    opf=(PROLOG+'<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>'+manifests+'</manifest><spine>'+spine+'</spine></package>').encode()
    cont=(PROLOG+'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>').encode()
    with ZipFile(path,'w') as z:
      z.writestr('mimetype',b'application/epub+zip',compress_type=ZIP_STORED)
      z.writestr('META-INF/container.xml',cont,compress_type=ZIP_DEFLATED)
      z.writestr('OEBPS/content.opf',opf,compress_type=ZIP_DEFLATED)
      for n,data in docs.items():z.writestr('OEBPS/Text/'+n,data,compress_type=ZIP_DEFLATED)
      for n,data in imgs.items():z.writestr('OEBPS/Images/'+n+'.png',data,compress_type=ZIP_DEFLATED)

class Portrait(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.source=Path(self.tmp.name)/'source.epub'
        self.out=Path(self.tmp.name)/'result.kepub.epub'
        make_epub(self.source)
        self.selected=['OEBPS/Text/ins1.xhtml','OEBPS/Text/ins2.xhtml','OEBPS/Text/ins3.xhtml']
    def tearDown(self):self.tmp.cleanup()
    def test_scan_only_three_plain_portrait_pages(self):
        r=scan(self.source)
        self.assertEqual(r['candidate_count'],3)
        self.assertEqual([x['page'] for x in r['safe_portrait_svg_candidates']],self.selected)
        self.assertEqual(r['risky_candidate_count'],3)
    def test_explicit_selection_required(self):
        with self.assertRaises(ValueError):fix(self.source,self.out,[])
        self.assertFalse(self.out.exists())
    def test_no_non_candidate_or_overwrite(self):
        with self.assertRaises(ValueError):fix(self.source,self.out,['OEBPS/Text/vector.xhtml'])
        with self.assertRaises(ValueError):fix(self.source,self.source,['OEBPS/Text/ins1.xhtml'])
    def test_patch_three_only_and_unchanged_assets(self):
        result=fix(self.source,self.out,self.selected)
        self.assertEqual(result['selected_count'],3)
        self.assertFalse(result['verification']['errors'])
        self.assertEqual(audit_epub(self.out,self.source)['errors'],[])
        with ZipFile(self.source) as a,ZipFile(self.out) as b:
            changed=[n for n in a.namelist() if a.read(n)!=b.read(n)]
            self.assertEqual(changed,self.selected)
            for n in self.selected:
                doc=etree.fromstring(b.read(n));imgs=doc.findall('.//'+X('img'))
                self.assertEqual(len(imgs),1)
                self.assertEqual(imgs[0].get('class'),'kobo-portrait-image')
                self.assertIn(b'max-height:86vh',b.read(n))
            self.assertEqual(a.read('OEBPS/Text/chapter.xhtml'),b.read('OEBPS/Text/chapter.xhtml'))
    def test_only_one_explicit_insert(self):
        fix(self.source,self.out,[self.selected[0]])
        self.assertEqual(verify(self.source,self.out,[self.selected[0]])['errors'],[])
    def test_avoid_silent_rewrite_existing_output(self):
        fix(self.source,self.out,[self.selected[0]])
        with self.assertRaises(FileExistsError):fix(self.source,self.out,[self.selected[1]])
    def test_vertical_scan_read_only(self):
        r=audit(self.source)
        self.assertEqual(r['total_spine_pages'],8)
        self.assertIn('ins1.xhtml',r['pages_with_static_hints'][0]['page'])
        self.assertNotIn('chapter.xhtml',[x['page'] for x in r['pages_with_static_hints']])
    def _rewrite(self,path,member,change):
        with ZipFile(path) as z:
            entries=[(i,change(z.read(i.filename)) if i.filename==member else z.read(i.filename)) for i in z.infolist()]
        with ZipFile(path,'w') as z:
            for i,data in entries:z.writestr(i,data)
    def test_keep_wrapper_anchor(self):
        self._rewrite(self.source,self.selected[0],lambda b:b.replace(b'<div class="qmp">',b'<div id="portrait-anchor" class="qmp">'))
        fix(self.source,self.out,[self.selected[0]])
        with ZipFile(self.out) as z:self.assertIn(b'id="portrait-anchor"',z.read(self.selected[0]))
    def test_detect_swapped_image_reference(self):
        fix(self.source,self.out,[self.selected[0]])
        self._rewrite(self.out,self.selected[0],lambda b:b.replace(b'../Images/i1.png',b'../Images/i2.png'))
        self.assertTrue(verify(self.source,self.out,[self.selected[0]])['errors'])
    def test_allow_serialization_whitespace(self):
        self._rewrite(self.source,self.selected[0],lambda b:b.replace(b'<body><div',b'<body>\n  <div').replace(b'<svg ',b'\n    <svg ').replace(b'</svg></div>',b'</svg>\n  </div>'))
        self.assertEqual(fix(self.source,self.out,[self.selected[0]])['verification']['errors'],[])

if __name__=='__main__':unittest.main()
