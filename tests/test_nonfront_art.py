"""v1.4 regression: scattered full-image chapters must not fall through front-run filtering."""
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
from kobo_nonfront_art import scan,fix,verify
from audit_epub import audit


def png():
    buff=io.BytesIO()
    Image.new('RGB',(1280,1706),'white').save(buff,format='PNG')
    return buff.getvalue()


def doc(body, title, style=''):
    return (f'<?xml version="1.0" encoding="utf-8"?>'
            f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{title}</title>{style}</head>'
            f'<body>{body}</body></html>').encode()


def svg(href='../Images/panel.png',extra='',width='100%',height='100%'):
    return (f'<div class="qmp"><svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" width="{width}" height="{height}" '
            f'viewBox="0 0 1280 1706"><image width="1280" height="1706" '
            f'xlink:href="{href}"/>{extra}</svg></div>')


def build(file):
    pages={
        'chapter_0001.xhtml':doc('<p>开篇</p>','正文'),
        'chapter_0002.xhtml':doc('<div class="kobo-front-art"><img src="../Images/panel.png"/></div>','已修复书前图'),
        'sample-before.xhtml':doc('<p>示例甲正文，不能修改。</p>','示例甲正文'),
        'sample-illustration-a.xhtml':doc(svg(),'示例甲'),
        'sample-after.xhtml':doc('<p>示例乙正文。</p>','正文'),
        'sample-illustration-b.xhtml':doc(svg(),'番外卷'),
        'last.xhtml':doc('<p>全文完。</p>','结尾'),
        'mixed.xhtml':doc(svg()+'<p>必须拒绝的图文页</p>','混排'),
        'complex.xhtml':doc(svg(extra='<rect xmlns="http://www.w3.org/2000/svg" x="1" y="1" width="2" height="2"/>'),'复杂SVG'),
    }
    names=list(pages)
    manifest=''.join(f'<item id="p{i}" href="Text/{n}" media-type="application/xhtml+xml"/>' for i,n in enumerate(names))
    manifest+='<item id="img" href="Images/panel.png" media-type="image/png"/>'
    manifest+='<item id="css" href="Styles/kobo-overrides.css" media-type="text/css"/>'
    spine=''.join(f'<itemref idref="p{i}"/>' for i in range(len(names)))
    opf=(f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>{manifest}</manifest><spine>{spine}</spine></package>').encode()
    container=(b'<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
    linked='<link href="../Styles/kobo-overrides.css" rel="stylesheet" type="text/css"/>'
    css=b'.qmp > svg { display: block; width:100%; height:auto; max-height:98vh; }'
    with ZipFile(file,'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml',container,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/content.opf',opf,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/Styles/kobo-overrides.css',css,compress_type=ZIP_DEFLATED)
        z.writestr('OEBPS/Images/panel.png',png(),compress_type=ZIP_DEFLATED)
        for n,content in pages.items():
            if n in ('sample-illustration-a.xhtml','sample-illustration-b.xhtml'):
                content=content.replace(b'</head>',linked.encode()+b'</head>')
            z.writestr('OEBPS/Text/'+n,content,compress_type=ZIP_DEFLATED)


class TestNonfrontArt(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.original=Path(self.t.name)/'before.kepub.epub'
        self.output=Path(self.t.name)/'after.kepub.epub'
        build(self.original)
        self.targets=['OEBPS/Text/sample-illustration-a.xhtml','OEBPS/Text/sample-illustration-b.xhtml']

    def tearDown(self):self.t.cleanup()

    def test_all_spine_candidates_found_including_nonfront(self):
        r=scan(self.original)
        self.assertEqual(r['candidate_count'],2)
        self.assertEqual(r['unreviewed_pages'],self.targets)
        self.assertEqual(r['review_required_count'],2)
        for c in r['candidates']:
            self.assertEqual(c['review_status'],'REVIEW_REQUIRED')
            self.assertEqual(c['svg_dimensions'],['100%','100%'])
            self.assertTrue(c['risk_hints'])

    def test_no_implicit_repair(self):
        with self.assertRaises(ValueError):fix(self.original,self.output,[])
        self.assertFalse(self.output.exists())

    def test_reject_mixed_content_complex_svg_and_wildcard(self):
        for p in ['OEBPS/Text/mixed.xhtml','OEBPS/Text/complex.xhtml','*/sample-illustration-a.xhtml']:
            with self.assertRaises(ValueError):fix(self.original,self.output,[p])
        self.assertFalse(self.output.exists())

    def test_scoped_fix_both_and_protect_existing_front(self):
        r=fix(self.original,self.output,self.targets)
        self.assertEqual(r['modified_pages'],self.targets)
        self.assertTrue(r['verification']['passed'])
        self.assertEqual(r['remaining_review_pages'],[])
        with ZipFile(self.original) as a, ZipFile(self.output) as b:
            changed=[n for n in a.namelist() if a.read(n)!=b.read(n)]
            self.assertEqual(changed,self.targets)
            for n in self.targets:
                content=b.read(n)
                self.assertIn(b'max-width: 96%',content)
                self.assertIn(b'max-height: 92vh',content)
                self.assertIn(b'margin: 4vh auto 0',content)
                node=etree.fromstring(content)
                self.assertEqual(len(node.xpath('//*[local-name()="img"]')),1)
                self.assertEqual(len(node.xpath('//*[local-name()="svg"]')),0)
            self.assertEqual(a.read('OEBPS/Text/chapter_0002.xhtml'),b.read('OEBPS/Text/chapter_0002.xhtml'))
            self.assertEqual(a.read('OEBPS/Images/panel.png'),b.read('OEBPS/Images/panel.png'))
        self.assertFalse(audit(self.output,self.original)['errors'])

    def test_focused_one_page_only_leaves_other_for_review(self):
        r=fix(self.original,self.output,[self.targets[0]])
        self.assertEqual(r['remaining_review_pages'],[self.targets[1]])
        self.assertEqual(verify(self.original,self.output,[self.targets[0]])['errors'],[])

    def test_tampered_non_target_rejected(self):
        fix(self.original,self.output,[self.targets[0]])
        replacement=Path(self.t.name)/'tampered.kepub.epub'
        with ZipFile(self.output) as a,ZipFile(replacement,'w') as b:
            for i in a.infolist():
                data=a.read(i.filename)
                if i.filename=='OEBPS/Text/sample-after.xhtml':
                    self.assertIn('示例乙正文'.encode(), data)
                    data=data.replace('示例乙正文'.encode(),'修改后的正文'.encode())
                b.writestr(i,data)
        self.assertFalse(verify(self.original,replacement,[self.targets[0]])['passed'])

    def test_refuse_source_overwrite_and_existing_output(self):
        with self.assertRaises(ValueError):fix(self.original,self.original,self.targets)
        fix(self.original,self.output,[self.targets[0]])
        with self.assertRaises(FileExistsError):fix(self.original,self.output,[self.targets[1]])

if __name__=='__main__':unittest.main()
