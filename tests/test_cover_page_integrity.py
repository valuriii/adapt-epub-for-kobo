"""v1.5: presence of a cover image is NOT proof of a reader-visible cover page."""
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from kobo_cover_page import describe, make_fix, verify, UnsafeCoverError

X = 'http://www.w3.org/1999/xhtml'
O = 'http://www.idpf.org/2007/opf'


def page(body):
    return ('<?xml version="1.0" encoding="UTF-8"?><html xmlns="%s"><head><title>页</title></head><body>%s</body></html>' % (X, body)).encode()


def fixture(path, cover_at=None, cover_metadata=True, include_cover_image=True, fake_cover_like=False, cover_offspine=False, nav_without_cover=False):
    # cover_at: None = missing separate cover, 0 = first page, 1 = second page
    entries = [('maker','Text/maker-page.xhtml',page('<p>制作说明</p><img src="../Images/book-cover.jpg"/><p>作者：演示作者</p>')),
               ('ch1','Text/chapter001.xhtml',page('<p>正文第一章，不要改写。</p>'))]
    if cover_at is not None:
        entries.insert(cover_at, ('front-cover','Text/cover.xhtml',page('<div><img src="../Images/book-cover.jpg" /></div>')))
    if fake_cover_like:
        entries.insert(1, ('fake-cover','Text/cover-info.xhtml',page('<p>制作说明</p><img src="../Images/book-cover.jpg"/>')))
    opf_items = '<item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>'
    opf_items += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    if cover_metadata:
        opf_items += '<item id="imgcover" href="Images/book-cover.jpg" properties="cover-image" media-type="image/jpeg"/>'
    else:
        opf_items += '<item id="imgcover" href="Images/book-cover.jpg" media-type="image/jpeg"/>'
    if cover_offspine:
        opf_items += '<item id="offspine-cover" href="Text/offspine-cover.xhtml" media-type="application/xhtml+xml"/>'
    opf_items += ''.join('<item id="%s" href="%s" media-type="application/xhtml+xml"/>' %(i,p) for i,p,_ in entries)
    spine = ''.join('<itemref idref="%s"/>' % i for i,_,_ in entries)
    metadata = '<meta name="cover" content="imgcover"/>' if cover_metadata else ''
    opf = ('<?xml version="1.0"?><package xmlns="%s" version="3.0"><metadata>%s</metadata><manifest>%s</manifest><spine toc="ncx">%s</spine></package>' % (O,metadata,opf_items,spine)).encode()
    toc_entries = [t for t in entries if not (nav_without_cover and t[0]=='front-cover')]
    tocitems = ''.join('<li><a href="%s">%s</a></li>' %(p,'封面' if i=='front-cover' else i) for i,p,_ in toc_entries)
    nav = ('<?xml version="1.0"?><html xmlns="%s" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目录</title></head><body><nav epub:type="toc"><ol>%s</ol></nav></body></html>' % (X,tocitems)).encode()
    ncxpts = ''.join('<navPoint id="np%d" playOrder="%d"><navLabel><text>%s</text></navLabel><content src="%s"/></navPoint>'%(k,k,i,p) for k,(i,p,_) in enumerate(entries,1))
    ncx = ('<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>%s</navMap></ncx>'%ncxpts).encode()
    container = b'<?xml version="1.0"?><container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>'
    with ZipFile(path,'w') as z:
        z.writestr('mimetype',b'application/epub+zip', compress_type=ZIP_STORED)
        for name,content in [('META-INF/container.xml',container),('OEBPS/content.opf',opf),('OEBPS/nav.xhtml',nav),('OEBPS/toc.ncx',ncx)]:
            z.writestr(name,content,compress_type=ZIP_DEFLATED)
        if include_cover_image:
            z.writestr('OEBPS/Images/book-cover.jpg',b'original-cover-binary',compress_type=ZIP_DEFLATED)
        if cover_offspine:
            z.writestr('OEBPS/Text/offspine-cover.xhtml', page('<img src="../Images/book-cover.jpg"/>'), compress_type=ZIP_DEFLATED)
        for _,p,contents in entries:
            z.writestr('OEBPS/'+p,contents,compress_type=ZIP_DEFLATED)


class TestCoverPage(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.p = Path(self.t.name)/'before.epub'
        self.out = Path(self.t.name)/'after.kepub.epub'

    def tearDown(self): self.t.cleanup()

    def test_missing_cover_image_page_is_detected_even_with_maker_thumbnail(self):
        fixture(self.p)
        with ZipFile(self.p) as z:
            d=describe(z)
            self.assertEqual(d['status'],'ADD_COVER')
            self.assertEqual(len(d['refs']),2)
            self.assertEqual(d['cover'],'OEBPS/Images/book-cover.jpg')

    def test_add_cover_before_production_notes_without_touching_original_pages(self):
        fixture(self.p)
        result=make_fix(self.p,self.out)
        self.assertEqual(result['operation'],'CREATE_COVER_PAGE')
        check=verify(self.p,self.out)
        self.assertEqual(check['output_spine_entries'],3)
        self.assertEqual(len(check['added_files']),1)
        with ZipFile(self.p) as a, ZipFile(self.out) as b:
            self.assertEqual(a.read('OEBPS/Images/book-cover.jpg'),b.read('OEBPS/Images/book-cover.jpg'))
            self.assertEqual(a.read('OEBPS/Text/maker-page.xhtml'),b.read('OEBPS/Text/maker-page.xhtml'))
            self.assertEqual(a.read('OEBPS/Text/chapter001.xhtml'),b.read('OEBPS/Text/chapter001.xhtml'))
            page_path=check['added_files'][0]
            cover = etree.fromstring(b.read(page_path))
            self.assertTrue(cover.xpath('//*[local-name()="img"]'))
            nav = etree.fromstring(b.read('OEBPS/nav.xhtml'))
            self.assertEqual(nav.xpath('//*[local-name()="nav"][@*[local-name()="type"]="toc"]/*[local-name()="ol"]/*[1]/*[local-name()="a"]/text()'),['封面'])
            ncx=etree.fromstring(b.read('OEBPS/toc.ncx'))
            self.assertEqual(ncx.xpath('//*[local-name()="navPoint"][1]/*[local-name()="navLabel"]/*[local-name()="text"]/text()')[0],'封面')

    def test_existing_cover_first_is_idempotent(self):
        fixture(self.p,cover_at=0)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'OK')
        result=make_fix(self.p,self.out)
        self.assertEqual(result['operation'],'NO_CHANGE')
        self.assertEqual(self.p.read_bytes(),self.out.read_bytes())
        self.assertEqual(verify(self.p,self.out)['cover_status'],'OK')

    def test_existing_cover_later_moves_first_without_second_image_page(self):
        fixture(self.p,cover_at=1)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'MOVE_EXISTING')
        result=make_fix(self.p,self.out)
        self.assertEqual(result['operation'],'MOVE_EXISTING_COVER')
        check=verify(self.p,self.out)
        self.assertFalse(check['added_files'])
        self.assertEqual(check['output_spine_entries'],check['original_spine_entries'])
        with ZipFile(self.out) as z:
            opf=etree.fromstring(z.read('OEBPS/content.opf'))
            first=opf.xpath('//*[local-name()="spine"]/*[local-name()="itemref"]')[0]
            self.assertEqual(first.get('idref'),'front-cover')
            self.assertEqual(first.get('linear'),'yes')

    def test_repair_only_cover_navigation_when_spine_is_already_correct(self):
        fixture(self.p, cover_at=0, nav_without_cover=True)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'REPAIR_NAV')
        result = make_fix(self.p,self.out)
        self.assertEqual(result['operation'],'REPAIR_COVER_NAV')
        check = verify(self.p,self.out)
        self.assertFalse(check['added_files'])
        self.assertEqual(check['output_spine_entries'],check['original_spine_entries'])
        with ZipFile(self.p) as a, ZipFile(self.out) as b:
            self.assertEqual(a.read('OEBPS/Text/cover.xhtml'), b.read('OEBPS/Text/cover.xhtml'))
            self.assertEqual(a.read('OEBPS/content.opf'), b.read('OEBPS/content.opf'))

    def test_reuse_cover_xhtml_already_in_manifest_but_not_in_spine(self):
        fixture(self.p,cover_offspine=True)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'INSERT_EXISTING')
        result=make_fix(self.p,self.out)
        self.assertEqual(result['operation'],'INSERT_EXISTING_COVER')
        self.assertEqual(result['added_files'],[])
        check=verify(self.p,self.out)
        self.assertEqual(check['output_spine_entries'],3)
        self.assertEqual(check['added_files'],[])

    def test_cover_like_page_with_caption_requires_review(self):
        fixture(self.p,fake_cover_like=True)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'MANUAL_REVIEW')
        with self.assertRaises(UnsafeCoverError):make_fix(self.p,self.out)

    def test_ambiguous_cover_metadata_requires_review(self):
        fixture(self.p, cover_metadata=False)
        with ZipFile(self.p) as z: self.assertEqual(describe(z)['status'],'MANUAL_REVIEW')
        with self.assertRaises(UnsafeCoverError):make_fix(self.p,self.out)

    def test_missing_cover_image_must_not_create_broken_cover_page(self):
        fixture(self.p, include_cover_image=False)
        with ZipFile(self.p) as z:
            with self.assertRaises(UnsafeCoverError):describe(z)

    def test_reject_overwrite_source_and_existing_file(self):
        fixture(self.p)
        with self.assertRaises(UnsafeCoverError):make_fix(self.p,self.p)
        self.out.write_bytes(b'no overwrite')
        with self.assertRaises(UnsafeCoverError):make_fix(self.p,self.out)


if __name__=='__main__':unittest.main()
