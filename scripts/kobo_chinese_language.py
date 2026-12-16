#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kobo Chinese metadata and TOC-language audit.

This only repairs package/DC language and EPUB3 nav / NCX root language flags;
it DOES NOT fix deficient device fonts or force a global book font.  When the
book's language is ambiguous, it intentionally refuses to auto-fix.
"""
from __future__ import annotations

import argparse
import json
import posixpath
import re
import shutil
import sys
import zipfile
from collections import Counter
from pathlib import Path
from lxml import etree

NS_OPF = 'http://www.idpf.org/2007/opf'
NS_DC = 'http://purl.org/dc/elements/1.1/'
NS_XML = 'http://www.w3.org/XML/1998/namespace'
NS_CONT = 'urn:oasis:names:tc:opendocument:xmlns:container'
HAN = re.compile(r'[\u3400-\u9fff\U00020000-\U0002FA1F]')
LATIN = re.compile(r'[A-Za-z]')
SPECIAL = re.compile(r'[\uE000-\uF8FF\U000F0000-\U0010FFFD\uFFFD]')


class EpubLangError(ValueError):
    pass


def parse_xml(data: bytes):
    parser = etree.XMLParser(resolve_entities=False, no_network=True,
                              load_dtd=False, remove_blank_text=False,
                              huge_tree=False)
    return etree.fromstring(data, parser=parser)


def serialized(root):
    doctype = root.getroottree().docinfo.doctype
    return etree.tostring(root, encoding='UTF-8', xml_declaration=True,
                          doctype=doctype or None)


def inner_text(root):
    return ''.join(root.itertext())


def xml_lang(node):
    return node.get('lang'), node.get('{%s}lang' % NS_XML)


def is_zh(lang):
    return bool(lang) and lang.lower().split('-')[0] == 'zh'


def simplified_zh(lang):
    if not is_zh(lang):
        return False
    lower = lang.lower()
    return ('tw' not in lower and 'hant' not in lower and 'hk' not in lower and 'mo' not in lower)


def package_paths(z):
    names = set(z.namelist())
    if 'META-INF/container.xml' not in names:
        raise EpubLangError('缺少 META-INF/container.xml')
    c = parse_xml(z.read('META-INF/container.xml'))
    roots = c.xpath('//*[local-name()="rootfile"]/@full-path')
    if len(roots) != 1:
        raise EpubLangError('无法唯一确定 OPF')
    opfpath = posixpath.normpath(roots[0])
    if opfpath not in names:
        raise EpubLangError('OPF 文件不存在：' + opfpath)
    opf = parse_xml(z.read(opfpath))
    base = posixpath.dirname(opfpath)
    docs = {}
    for item in opf.xpath('//*[local-name()="manifest"]/*[local-name()="item"]'):
        href = item.get('href') or ''
        if not href or '://' in href or href.startswith('/'):
            continue
        path = posixpath.normpath(posixpath.join(base, href.split('#')[0].split('?')[0]))
        if path not in names:
            continue
        props = (item.get('properties') or '').split()
        mt = item.get('media-type') or ''
        if 'nav' in props or (mt == 'application/xhtml+xml' and path.endswith('/nav.xhtml')):
            docs['nav'] = path
        if mt == 'application/x-dtbncx+xml':
            docs['ncx'] = path
    if not docs.get('nav') and not docs.get('ncx'):
        for n in names:
            if n == posixpath.join(base, 'nav.xhtml'):
                docs['nav'] = n
            elif n == posixpath.join(base, 'toc.ncx'):
                docs['ncx'] = n
    return opfpath, opf, docs


def get_languages(opf):
    return [str((n.text or '').strip()) for n in opf.xpath('//*[local-name()="metadata"]/*[local-name()="language"]')]


def get_titles(opf):
    return [str((n.text or '').strip()) for n in opf.xpath('//*[local-name()="metadata"]/*[local-name()="title"]')]


def audit(epub):
    with zipfile.ZipFile(epub) as z:
        if z.testzip():
            raise EpubLangError('EPUB ZIP CRC 检查未通过')
        opfpath, opf, docs = package_paths(z)
        titles = get_titles(opf)
        langs = get_languages(opf)
        toc_text_parts = []
        root_lang = {}
        special = {}
        for k, p in docs.items():
            root = parse_xml(z.read(p))
            root_lang[k] = {'lang': root.get('lang'), 'xml:lang': root.get('{%s}lang' % NS_XML)}
            if k == 'nav':
                nodes = root.xpath('//*[local-name()="nav"]//*[local-name()="a"]')
                toc_text_parts.extend(inner_text(n) for n in nodes)
            else:
                nodes = root.xpath('//*[local-name()="navLabel"]/*[local-name()="text"]')
                toc_text_parts.extend(inner_text(n) for n in nodes)
            specials = Counter(f'U+{ord(c):04X}' for c in ''.join(inner_text(n) for n in nodes) if SPECIAL.search(c))
            if specials:
                special[k] = dict(specials.most_common(15))
        toc = ''.join(toc_text_parts)
        evidence = ''.join(titles) + toc
        han = len(HAN.findall(evidence))
        latin = len(LATIN.findall(evidence))
        ratio = round(han / max(1, (han + latin)), 4)
        strong_cn = han >= 12 and ratio >= 0.60 and HAN.search(''.join(titles)) is not None
        unique_languages = list(dict.fromkeys(l.lower() for l in langs if l))
        lang_ambiguous = len(unique_languages) > 1
        has_valid_zh = len(unique_languages) == 1 and simplified_zh(unique_languages[0])
        needs_flags = False
        if 'nav' in docs:
            nav = root_lang['nav']
            expected = langs[0].lower() if langs and simplified_zh(langs[0]) else 'zh-cn'
            needs_flags = not (nav['lang'] and nav['xml:lang'] and
                               nav['lang'].lower() == expected and nav['xml:lang'].lower() == expected)
        if 'ncx' in docs:
            ncx = root_lang['ncx']
            expected = langs[0].lower() if langs and simplified_zh(langs[0]) else 'zh-cn'
            needs_flags = needs_flags or not (ncx['xml:lang'] and ncx['xml:lang'].lower() == expected)
        # No assumption that English/mixed-language books are Chinese.
        if not docs:
            status = 'MANUAL_REVIEW'
            reason = '没有找到 nav 或 NCX，不能完成目录语言检查'
        elif lang_ambiguous:
            status = 'MANUAL_REVIEW'
            reason = 'OPF 多语言标记需人工判断主语言与目录语言'
        elif has_valid_zh:
            if any((v and is_zh(v) and not simplified_zh(v)) for flags in root_lang.values() for v in flags.values()):
                status, reason = 'MANUAL_REVIEW', '目录语言标识为繁体或其他地区中文，需核对再修改'
            elif any((v and not is_zh(v)) for flags in root_lang.values() for v in flags.values()) and not strong_cn:
                status, reason = 'MANUAL_REVIEW', '目录存在非中文语言标识，且中文内容证据不足'
            else:
                status = 'NEEDS_FIX' if needs_flags else 'OK'
                reason = '目录语言标识缺失或与 OPF 中文主语言冲突' if needs_flags else 'OPF 和目录中文语言标记一致'
        elif strong_cn and (not unique_languages or unique_languages == ['en']):
            status, reason = 'NEEDS_FIX', '书名和目录显著为中文，但 OPF 未标注正确的中文主语言'
        elif (unique_languages and is_zh(unique_languages[0]) and not simplified_zh(unique_languages[0])):
            status, reason = 'MANUAL_REVIEW', '原书为繁体中文或其他地区中文，不应强行改为 zh-CN'
        elif han > 0 and (not unique_languages or unique_languages == ['en']):
            status, reason = 'MANUAL_REVIEW', '中英文混合或中文证据不足，需核实主语言'
        else:
            status, reason = 'NON_CHINESE', '没有足够证据说明本书以简体中文为主'
        return {
            'status':status,'reason':reason,'book_title':titles,
            'opf':opfpath,'nav':docs.get('nav'),'ncx':docs.get('ncx'),
            'dc_language':langs,'root_language':root_lang,
            'evidence':{'han_chars':han,'latin_letters':latin,'han_ratio':ratio},
            'suspicious_toc_codepoints':special,
            'note':'语言标记修正不能保证 Kobo 系统字体覆盖所有字形；方框仍出现时需要实机核查系统目录字体/固件和字符码位。'
        }


def change(epub_in, epub_out):
    src, dst = Path(epub_in), Path(epub_out)
    if not src.is_file():
        raise EpubLangError('找不到输入文件：'+str(src))
    if src.resolve() == dst.resolve():
        raise EpubLangError('输入和输出不能是相同路径')
    if dst.exists():
        raise EpubLangError('输出文件已存在；不覆盖：'+str(dst))
    report = audit(src)
    if report['status'] not in ('NEEDS_FIX','OK'):
        raise EpubLangError('停止自动修改：' + report['status'] + ' — ' + report['reason'])
    if report['status'] == 'OK':
        shutil.copyfile(src, dst)
        return {'changed_files':[], 'audit_before':report, 'audit_after':audit(dst)}
    patches = {}
    with zipfile.ZipFile(src) as z:
        opfpath, opf, docs = package_paths(z)
        lang_nodes = opf.xpath('//*[local-name()="metadata"]/*[local-name()="language"]')
        if len(lang_nodes) > 1:
            raise EpubLangError('OPF 语言标签数量大于 1，停止自动修改')
        existing_lang = lang_nodes[0].text.strip() if lang_nodes and lang_nodes[0].text else None
        target_lang = existing_lang if simplified_zh(existing_lang) else 'zh-CN'
        if not existing_lang or existing_lang != target_lang:
            if lang_nodes:
                lang_nodes[0].text = target_lang
            else:
                metadata = opf.xpath('//*[local-name()="metadata"]')
                if len(metadata) != 1:
                    raise EpubLangError('OPF metadata 不唯一')
                etree.SubElement(metadata[0], '{%s}language' % NS_DC).text = target_lang
            patches[opfpath] = serialized(opf)
        for k, path in docs.items():
            root = parse_xml(z.read(path))
            text_before = inner_text(root)
            if k == 'nav':
                root.set('{%s}lang' % NS_XML, target_lang)
                root.set('lang',target_lang)
            else:
                root.set('{%s}lang' % NS_XML, target_lang)
            assert text_before == inner_text(root), '目录文本在写入过程中发生变化'
            patches[path] = serialized(root)
        # Avoid unnecessary rewrites if only one file needs a change.
        patches = {p:d for p,d in patches.items() if d != z.read(p)}
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(dst,'w') as out:
                out.comment = z.comment
                for info in z.infolist():
                    data = patches.get(info.filename)
                    if data is None:
                        data = z.read(info.filename)
                    out.writestr(info,data)
        except Exception:
            if dst.exists(): dst.unlink()
            raise
    result = {'changed_files':sorted(patches),'audit_before':report,'audit_after':audit(dst)}
    if result['audit_after']['status'] != 'OK':
        dst.unlink(missing_ok=True)
        raise EpubLangError('修复后目录语言审计未通过')
    return result


def verify(inp, out):
    a, b = audit(inp), audit(out)
    if b['status'] != 'OK':
        raise EpubLangError('输出文件语言审计未通过：'+b['status'])
    with zipfile.ZipFile(inp) as before, zipfile.ZipFile(out) as after:
        a_files, b_files = set(before.namelist()),set(after.namelist())
        if a_files != b_files:
            raise EpubLangError('修复不得增删内部文件')
        allowed = {a['opf'],a['nav'],a['ncx']}-{None}
        changed = [n for n in sorted(a_files) if before.read(n)!=after.read(n)]
        illegal = set(changed)-allowed
        if illegal:
            raise EpubLangError('误改非目标文件：'+', '.join(sorted(illegal)[:10]))
        for n in sorted(set(changed)&allowed):
            x,y = parse_xml(before.read(n)),parse_xml(after.read(n))
            if n != a['opf'] and inner_text(x) != inner_text(y):
                raise EpubLangError('导航文本改变：'+n)
            if n == a['opf']:
                # The single dc:language's text is the ONLY OPF text we may change.
                for root in (x,y):
                    for node in root.xpath('//*[local-name()="metadata"]/*[local-name()="language"]'):
                        node.getparent().remove(node)
            else:
                for root in (x,y):
                    root.attrib.pop('lang',None)
                    root.attrib.pop('{%s}lang' % NS_XML,None)
            if etree.tostring(x,method='c14n') != etree.tostring(y,method='c14n'):
                raise EpubLangError('目标文件中存在超出语言标识的修改：'+n)
        return {'verified':True,'changed_files':changed,'unchanged_files':len(a_files)-len(changed),
                'output_status':b['status'],'book_title':b['book_title'],
                'note':'仅确认元数据、文本及资源不变；Kobo 实机字形显示未验证'}


def main():
    ap = argparse.ArgumentParser(description='检查/修复 EPUB 中文语言元数据与导航；不更改正文或图片')
    sp = ap.add_subparsers(dest='action',required=True)
    s = sp.add_parser('scan'); s.add_argument('epub')
    f = sp.add_parser('fix'); f.add_argument('input'); f.add_argument('output')
    v = sp.add_parser('verify'); v.add_argument('input'); v.add_argument('output')
    args = ap.parse_args()
    try:
        if args.action=='scan': res = audit(args.epub)
        elif args.action=='fix':res = change(args.input,args.output)
        else:res = verify(args.input,args.output)
        print(json.dumps(res,ensure_ascii=False,indent=2))
    except (OSError,zipfile.BadZipFile,etree.XMLSyntaxError,EpubLangError) as ex:
        print(json.dumps({'status':'ERROR','error':str(ex)},ensure_ascii=False),file=sys.stderr)
        sys.exit(2)

if __name__=='__main__':main()
