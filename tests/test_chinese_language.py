# -*- coding: utf-8 -*-
"""v1.6: Chinese OPF/nav/NCX language audit and confined repairs."""
import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / 'scripts' / 'kobo_chinese_language.py'
spec = importlib.util.spec_from_file_location('kobo_chinese_language', MODULE_PATH)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

CONTAINER = '''<?xml version="1.0" encoding="utf-8"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'''


def fixture(path, *, book_title='山路观察练习', lang='en', nav_attrs='', ncx_attrs='',
            chapter_names=('第一章 小径从这里开始', '第二章 沿着小径继续前行'),
            with_nav=True, with_ncx=True, include_lang=True, extra_lang=None):
    dc_lang = f'<dc:language>{lang}</dc:language>' if include_lang else ''
    if extra_lang: dc_lang += f'<dc:language>{extra_lang}</dc:language>'
    manifest = '<item id="c1" href="Text/c1.xhtml" media-type="application/xhtml+xml"/>'
    if with_nav:
        manifest += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    if with_ncx:
        manifest += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0" unique-identifier="bookid">
<metadata><dc:identifier id="bookid">urn:uuid:123</dc:identifier><dc:title>{book_title}</dc:title>{dc_lang}</metadata>
<manifest>{manifest}</manifest><spine><itemref idref="c1"/></spine></package>'''
    entries = ''.join(f'<li><a href="Text/c1.xhtml">{n}</a></li>' for n in chapter_names)
    nav = f'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" {nav_attrs}><head><title>目录</title></head>
<body><nav><ol>{entries}</ol></nav></body></html>'''
    points = ''.join(f'<navPoint id="p{i}" playOrder="{i}"><navLabel><text>{n}</text></navLabel><content src="Text/c1.xhtml"/></navPoint>' for i,n in enumerate(chapter_names,1))
    ncx = f'''<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" {ncx_attrs}><head/><docTitle><text>{book_title}</text></docTitle><navMap>{points}</navMap></ncx>'''
    chapter = b'''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Content</title></head><body><p>Hello Kobo text.</p></body></html>'''
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype',b'application/epub+zip',compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml',CONTAINER)
        z.writestr('OEBPS/content.opf',opf)
        if with_nav:z.writestr('OEBPS/nav.xhtml',nav)
        if with_ncx:z.writestr('OEBPS/toc.ncx',ncx)
        z.writestr('OEBPS/Text/c1.xhtml',chapter)
        z.writestr('OEBPS/Images/figure.png',b'\x89PNG\r\n\x1a\nOriginalPicture')


class ChineseLanguageTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.src = Path(self.t.name)/'input.epub'
        self.out = Path(self.t.name)/'output.kepub.epub'

    def test_detect_false_english_in_chinese_book(self):
        fixture(self.src)
        r=m.audit(self.src)
        self.assertEqual('NEEDS_FIX',r['status'])
        self.assertEqual(['en'],r['dc_language'])
        self.assertGreater(r['evidence']['han_ratio'],0.9)

    def test_fix_both_nav_formats(self):
        fixture(self.src)
        result=m.change(self.src,self.out)
        self.assertEqual(['OEBPS/content.opf','OEBPS/nav.xhtml','OEBPS/toc.ncx'],result['changed_files'])
        self.assertEqual('OK',result['audit_after']['status'])
        self.assertTrue(m.verify(self.src,self.out)['verified'])

    def test_keep_body_and_image_bytes(self):
        fixture(self.src)
        m.change(self.src,self.out)
        with zipfile.ZipFile(self.src) as a, zipfile.ZipFile(self.out) as b:
            self.assertEqual(a.read('OEBPS/Text/c1.xhtml'),b.read('OEBPS/Text/c1.xhtml'))
            self.assertEqual(a.read('OEBPS/Images/figure.png'),b.read('OEBPS/Images/figure.png'))
            self.assertEqual('mimetype', b.infolist()[0].filename)
            self.assertEqual(zipfile.ZIP_STORED,b.infolist()[0].compress_type)
            self.assertIsNone(b.testzip())

    def test_repeat_fix_does_not_rewrite(self):
        fixture(self.src)
        m.change(self.src,self.out)
        nxt = Path(self.t.name)/'second.kepub.epub'
        second=m.change(self.out,nxt)
        self.assertEqual([],second['changed_files'])
        self.assertEqual(self.out.read_bytes(),nxt.read_bytes())

    def test_correct_chinese_already_is_noop(self):
        fixture(self.src,lang='zh-CN',nav_attrs='lang="zh-CN" xml:lang="zh-CN"',ncx_attrs='xml:lang="zh-CN"')
        self.assertEqual('OK',m.audit(self.src)['status'])
        m.change(self.src,self.out)
        self.assertEqual(self.src.read_bytes(),self.out.read_bytes())

    def test_valid_zh_hans_preserved(self):
        fixture(self.src,lang='zh-Hans')
        m.change(self.src,self.out)
        self.assertEqual(['zh-Hans'],m.audit(self.out)['dc_language'])
        self.assertEqual('zh-Hans',m.audit(self.out)['root_language']['nav']['lang'])

    def test_zh_opf_bad_en_nav_can_fix_with_evidence(self):
        fixture(self.src,lang='zh-CN',nav_attrs='lang="en" xml:lang="en"',ncx_attrs='xml:lang="en"')
        self.assertEqual('NEEDS_FIX',m.audit(self.src)['status'])
        self.assertEqual(['OEBPS/nav.xhtml','OEBPS/toc.ncx'],m.change(self.src,self.out)['changed_files'])
        self.assertTrue(m.verify(self.src,self.out)['verified'])

    def test_does_not_change_english_book(self):
        fixture(self.src,book_title='The Winter People',chapter_names=('Chapter One', 'Chapter Two'))
        self.assertEqual('NON_CHINESE',m.audit(self.src)['status'])
        with self.assertRaises(m.EpubLangError):m.change(self.src,self.out)

    def test_requires_review_for_ambiguous_bilingual(self):
        fixture(self.src,chapter_names=('Introduction One','Chapter Two 简介'))
        self.assertEqual('MANUAL_REVIEW',m.audit(self.src)['status'])

    def test_does_not_overwrite_multilingual_metadata(self):
        fixture(self.src,extra_lang='zh-CN')
        self.assertEqual('MANUAL_REVIEW',m.audit(self.src)['status'])
        with self.assertRaises(m.EpubLangError):m.change(self.src,self.out)

    def test_traditional_zh_not_changed_to_simplified(self):
        fixture(self.src,lang='zh-TW')
        self.assertEqual('MANUAL_REVIEW',m.audit(self.src)['status'])

    def test_missing_language_can_insert_if_clear(self):
        fixture(self.src,include_lang=False)
        self.assertEqual('NEEDS_FIX',m.audit(self.src)['status'])
        self.assertEqual('OK',m.change(self.src,self.out)['audit_after']['status'])
        self.assertTrue(m.verify(self.src,self.out)['verified'])

    def test_missing_ncx_still_supports_epub3(self):
        fixture(self.src,with_ncx=False)
        self.assertEqual('OK',m.change(self.src,self.out)['audit_after']['status'])
        self.assertTrue(m.verify(self.src,self.out)['verified'])

    def test_ncx_only_supported(self):
        fixture(self.src,with_nav=False)
        self.assertEqual('OK',m.change(self.src,self.out)['audit_after']['status'])

    def test_missing_both_navigation_requires_review(self):
        fixture(self.src,with_ncx=False,with_nav=False)
        self.assertEqual('MANUAL_REVIEW',m.audit(self.src)['status'])

    def test_flags_bad_unicode_in_toc(self):
        fixture(self.src,chapter_names=('第一章 小径\uFFFD从这里开始','第二章 沿着小径继续前行'))
        self.assertIn('U+FFFD',m.audit(self.src)['suspicious_toc_codepoints']['nav'])

    def test_input_output_paths_must_differ(self):
        fixture(self.src)
        with self.assertRaises(m.EpubLangError):m.change(self.src,self.src)

    def test_existing_output_not_overwritten(self):
        fixture(self.src)
        self.out.write_bytes(b'existing book')
        with self.assertRaises(m.EpubLangError):m.change(self.src,self.out)
        self.assertEqual(b'existing book',self.out.read_bytes())

    def test_verify_catches_unrelated_changes(self):
        fixture(self.src)
        m.change(self.src,self.out)
        bad = Path(self.t.name)/'bad.kepub.epub'
        with zipfile.ZipFile(self.out) as a, zipfile.ZipFile(bad,'w') as b:
            for i in a.infolist():
                data=a.read(i.filename)
                if i.filename=='OEBPS/Text/c1.xhtml':data+=b'bad'
                b.writestr(i,data)
        with self.assertRaises(m.EpubLangError):m.verify(self.src,bad)


if __name__=='__main__':unittest.main()
