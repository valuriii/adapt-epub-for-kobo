#!/usr/bin/env python3
"""Audit/fix a missing reader-visible first cover in an existing EPUB/KEPUB.

Only uses the *book's own* manifest-marked cover image. This is intentionally
conservative: a cover image embedded in a production/credits page does not
qualify as a dedicated cover page. No original image, font or chapter is edited.

Usage:
  python scripts/kobo_cover_page.py scan INPUT.epub
  python scripts/kobo_cover_page.py fix INPUT.epub OUTPUT.kepub.epub
  python scripts/kobo_cover_page.py verify INPUT.epub OUTPUT.kepub.epub
"""
import argparse
import copy
import hashlib
import html
import json
import posixpath
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from lxml import etree

OPF = 'http://www.idpf.org/2007/opf'
OPS = 'http://www.idpf.org/2007/ops'
XHTML = 'http://www.w3.org/1999/xhtml'
NCX = 'http://www.daisy.org/z3986/2005/ncx/'
NS = {'opf': OPF, 'x': XHTML, 'ncx': NCX}
PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, recover=False)
MEDIA_XHTML = 'application/xhtml+xml'
MEDIA_IMAGES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/svg+xml'}


class UnsafeCoverError(ValueError):
    pass


def parse(b):
    return etree.fromstring(b, parser=PARSER)


def q(namespace, local):
    return '{%s}%s' % (namespace, local)


def resource_path(base_path, href):
    if not href or href.startswith('#'):
        raise UnsafeCoverError('Empty/fragment-only resource path')
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or href.startswith('/'):
        raise UnsafeCoverError('External/absolute resource path: %s' % href)
    p = posixpath.normpath(posixpath.join(posixpath.dirname(base_path), unquote(parts.path)))
    if p == '..' or p.startswith('../') or p.startswith('/'):
        raise UnsafeCoverError('Resource escapes EPUB root: %s' % href)
    return p


def serialize(tree, old=None):
    doctype = None
    if old:
        try:
            doctype = etree.ElementTree(parse(old)).docinfo.doctype or None
        except (etree.XMLSyntaxError, ValueError):
            doctype = None
    return etree.tostring(tree, encoding='UTF-8', xml_declaration=True, pretty_print=False, doctype=doctype)


def describe(z):
    if z.testzip() is not None:
        raise UnsafeCoverError('Corrupt ZIP member')
    c = parse(z.read('META-INF/container.xml'))
    nodes = c.xpath('//*[local-name()="rootfile"]')
    if len(nodes) != 1:
        raise UnsafeCoverError('Missing/ambiguous OPF rootfile')
    opf_path = nodes[0].get('full-path')
    if opf_path not in z.namelist():
        raise UnsafeCoverError('OPF not in ZIP')
    opf = parse(z.read(opf_path))
    manifest = opf.find(q(OPF, 'manifest'))
    spine = opf.find(q(OPF, 'spine'))
    metadata = opf.find(q(OPF, 'metadata'))
    if manifest is None or spine is None or metadata is None:
        raise UnsafeCoverError('Missing OPF manifest/spine/metadata')
    items = {}
    for node in manifest:
        if node.tag != q(OPF, 'item'):
            continue
        ident = node.get('id')
        if not ident or ident in items:
            raise UnsafeCoverError('Duplicate/missing manifest ID')
        items[ident] = node
    refs = [r for r in spine if r.tag == q(OPF, 'itemref')]
    if not refs or any(r.get('idref') not in items for r in refs):
        raise UnsafeCoverError('Invalid spine itemref')

    flagged = [node for node in items.values()
               if 'cover-image' in (node.get('properties') or '').split()]
    legacy = [e.get('content') for e in metadata
              if isinstance(e.tag, str) and etree.QName(e).localname == 'meta' and e.get('name') == 'cover' and e.get('content')]
    ids = {e.get('id') for e in flagged}
    ids.update(legacy)
    if len(ids) != 1:
        return {'status': 'MANUAL_REVIEW', 'reason': 'No unique OPF cover image (properties / legacy meta)',
                'opf_path': opf_path, 'opf': opf, 'manifest': manifest, 'spine': spine,
                'items': items, 'refs': refs, 'cover': None}
    cover_id = ids.pop()
    if cover_id not in items:
        raise UnsafeCoverError('Cover metadata refers to missing manifest item')
    cover_item = items[cover_id]
    if cover_item.get('media-type') not in MEDIA_IMAGES:
        raise UnsafeCoverError('Cover id is not image media type')
    cover_path = resource_path(opf_path, cover_item.get('href'))
    if cover_path not in z.namelist():
        raise UnsafeCoverError('Cover image does not exist: %s' % cover_path)

    matches = []
    possible = []
    offspine_matches = []
    spine_ids = {r.get('idref') for r in refs}
    for ident, node in items.items():
        if node.get('media-type') != MEDIA_XHTML:
            continue
        pgpath = resource_path(opf_path, node.get('href'))
        if pgpath not in z.namelist():
            if ident in spine_ids:
                raise UnsafeCoverError('Spine page not in ZIP: %s' % pgpath)
            continue
        basename = posixpath.basename(pgpath).lower()
        if any(tag in basename for tag in ('cover', 'titlepage', 'title-page')):
            possible.append(pgpath)
        try:
            page = parse(z.read(pgpath))
        except etree.XMLSyntaxError:
            continue
        body = page.find('.//' + q(XHTML, 'body'))
        if body is None:
            continue
        # A production/credits page may display the exact cover image as a
        # *thumbnail*. It is not a reader-visible dedicated cover page.
        content = ''.join(body.itertext()).strip()
        pictures = [el for el in body.iter()
                    if isinstance(el.tag, str) and etree.QName(el).localname in ('img', 'image')]
        if len(pictures) != 1 or content:
            continue
        pic = pictures[0]
        src = pic.get('src') or pic.get('href') or pic.get(q('http://www.w3.org/1999/xlink', 'href'))
        if not src:
            continue
        try:
            same = resource_path(pgpath, src) == cover_path
        except UnsafeCoverError:
            same = False
        if not same:
            continue
        # A page with thumbnail sizing or production-note classes is ambiguous.
        # Static parsing cannot prove whether it is meant to be a full cover.
        ancestors = list(pic.iterancestors())
        style_nodes = [pic] + ancestors
        import re
        thumbnail = any(re.search(r'width\s*:\s*([1-7]?[0-9](?:\.[0-9]+)?)\s*%', e.get('style') or '', flags=re.I)
                        for e in style_nodes)
        production = any(any(t in (e.get('class') or '').lower() for t in ('maker', 'credit', 'production'))
                         for e in style_nodes)
        if thumbnail or production:
            possible.append(pgpath)
            continue
        if ident in spine_ids:
            position = next(i for i, r in enumerate(refs) if r.get('idref') == ident)
            matches.append((position, refs[position], pgpath))
        else:
            offspine_matches.append((ident, pgpath))
    if len(matches) + len(offspine_matches) > 1:
        status, reason = 'MANUAL_REVIEW', 'Multiple dedicated cover pages found; avoid duplication'
    elif len(matches) == 1 and matches[0][0] == 0 and matches[0][1].get('linear', 'yes') != 'no':
        status, reason = 'OK', 'Dedicated cover is the first linear reading page'
    elif len(matches) == 1:
        status, reason = 'MOVE_EXISTING', 'Dedicated cover exists but is not first linear spine item'
    elif len(offspine_matches) == 1:
        status, reason = 'INSERT_EXISTING', 'Dedicated cover XHTML exists in manifest but is absent from spine'
    elif possible:
        status, reason = 'MANUAL_REVIEW', 'Cover-like XHTML requires review before creating a new page'
    else:
        status, reason = 'ADD_COVER', 'Cover image exists, but no dedicated reader-cover page is in spine'
    result = {'status': status, 'reason': reason, 'opf_path': opf_path, 'opf': opf,
              'manifest': manifest, 'spine': spine, 'metadata': metadata, 'items': items,
              'refs': refs, 'cover': cover_path, 'cover_id': cover_id,
              'matches': matches, 'offspine_matches': offspine_matches, 'possible': possible}
    if status == 'OK' and not cover_nav_is_first(z, result, matches[0][2]):
        result['status'] = 'REPAIR_NAV'
        result['reason'] = 'Cover first in spine, but not first in EPUB navigation'
    return result


def report(d):
    return {'status': d['status'], 'reason': d['reason'], 'opf': d['opf_path'],
            'cover_image': d.get('cover'), 'spine_pages': len(d['refs']),
            'reader_cover_position': (d.get('matches') or [(None,)])[0][0],
            'cover_like_pages': d.get('possible', []), 'offspine_cover_pages': [p for _, p in d.get('offspine_matches', [])]}


def find_nav_paths(d):
    navs = [n for n in d['items'].values() if 'nav' in (n.get('properties') or '').split()]
    ncxs = [n for n in d['items'].values() if n.get('media-type') == 'application/x-dtbncx+xml']
    def paths(nodes):
        return [resource_path(d['opf_path'], n.get('href')) for n in nodes]
    if len(navs) > 1 or len(ncxs) > 1:
        raise UnsafeCoverError('Multiple nav/NCX files: manual review')
    return paths(navs), paths(ncxs)


def cover_nav_is_first(z, d, cover_page):
    """Check reader cover is the first TOC/NCX destination (landmarks optional)."""
    navs, ncxs = find_nav_paths(d)
    for navpath in navs:
        if navpath not in z.namelist():
            return False
        nav = parse(z.read(navpath))
        tocs = [e for e in nav.iter() if isinstance(e.tag, str) and etree.QName(e).localname == 'nav'
                and e.get(q(OPS,'type')) == 'toc']
        if len(tocs) != 1:
            return False
        ol = tocs[0].find(q(XHTML,'ol'))
        if ol is None or len(ol) == 0:
            return False
        first = ol[0]
        hrefs = [a.get('href') for a in first.iter(q(XHTML,'a')) if a.get('href')]
        if not hrefs or resource_path(navpath,hrefs[0]) != cover_page:
            return False
    for ncxpath in ncxs:
        if ncxpath not in z.namelist():
            return False
        ncx = parse(z.read(ncxpath))
        navmap = ncx.find(q(NCX,'navMap'))
        if navmap is None or len(navmap) == 0:
            return False
        first = next((e for e in navmap if e.tag == q(NCX,'navPoint')), None)
        if first is None:
            return False
        content = first.find(q(NCX,'content'))
        if content is None or not content.get('src') or resource_path(ncxpath,content.get('src')) != cover_page:
            return False
    return True


def new_cover_html(relative_img):
    escaped = html.escape(relative_img, quote=True)
    return ('''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN" lang="zh-CN">
<head><meta charset="utf-8"/><title>封面</title>
<style type="text/css">
html,body{margin:0;padding:0;width:100%;height:100%}
.kobo-cover-page{margin:0;padding:0;text-align:center;line-height:0}
.kobo-cover-image{display:block;width:auto;height:auto;max-width:100%;max-height:95vh;
 margin:0 auto;padding:0;border:0;object-fit:contain;page-break-inside:avoid;break-inside:avoid}
</style></head>
<body class="kobo-cover-page"><img class="kobo-cover-image" src="%s" alt="封面"/></body>
</html>'''.replace('src="%s"', 'src="'+escaped+'"')).encode('utf-8')


def place_nav_cover(z, d, changes, cover_page):
    navs, ncxs = find_nav_paths(d)
    for navpath in navs:
        nav = parse(z.read(navpath))
        tocs = [e for e in nav.iter() if isinstance(e.tag, str) and etree.QName(e).localname == 'nav'
                and e.get(q(OPS, 'type')) == 'toc']
        if len(tocs) != 1:
            raise UnsafeCoverError('EPUB3 nav has no unique toc')
        ol = tocs[0].find(q(XHTML, 'ol'))
        if ol is None:
            raise UnsafeCoverError('EPUB3 toc has no direct ol')
        relative = posixpath.relpath(cover_page, posixpath.dirname(navpath))
        candidates = [e for e in tocs[0].iter() if e.tag == q(XHTML, 'a')
                      and e.get('href') and resource_path(navpath, e.get('href')) == cover_page]
        if not candidates:
            li = etree.Element(q(XHTML, 'li'))
            a = etree.SubElement(li, q(XHTML, 'a'), href=relative); a.text = '封面'
            ol.insert(0, li)
        elif len(candidates) == 1:
            # Move only top-level entry; nested entry must keep its hierarchy.
            li = candidates[0].getparent()
            if li is not None and li.tag == q(XHTML, 'li') and li.getparent() is ol:
                ol.remove(li); ol.insert(0, li)
        else:
            raise UnsafeCoverError('Duplicate TOC cover links require manual review')
        landmarks = [e for e in nav.iter() if isinstance(e.tag, str) and etree.QName(e).localname == 'nav'
                     and e.get(q(OPS, 'type')) == 'landmarks']
        if len(landmarks) > 1:
            raise UnsafeCoverError('Multiple landmark navs')
        if not landmarks:
            lnav = etree.Element(q(XHTML, 'nav'), attrib={q(OPS, 'type'):'landmarks', 'id':'kobo-landmarks'})
            ltitle = etree.SubElement(lnav, q(XHTML, 'h2')); ltitle.text = '导航'
            etree.SubElement(lnav, q(XHTML, 'ol'))
            bod = nav.find(q(XHTML, 'body'))
            if bod is None:
                raise UnsafeCoverError('No EPUB3 nav body')
            bod.append(lnav)
            landmarks = [lnav]
        lol = landmarks[0].find(q(XHTML, 'ol'))
        if lol is None:
            raise UnsafeCoverError('landmarks missing ol')
        old_cover_landmarks = [e for e in lol.iter() if e.tag == q(XHTML, 'a')
                               and 'cover' in (e.get(q(OPS, 'type')) or '').split()]
        if len(old_cover_landmarks) > 1:
            raise UnsafeCoverError('Multiple landmarks marked cover')
        if old_cover_landmarks:
            old_cover_landmarks[0].set('href', relative)
        else:
            li = etree.Element(q(XHTML, 'li'))
            a = etree.SubElement(li, q(XHTML, 'a'), href=relative)
            a.set(q(OPS, 'type'), 'cover'); a.text = '封面'
            lol.insert(0, li)
        changes[navpath] = serialize(nav, z.read(navpath))
    for ncxpath in ncxs:
        ncx = parse(z.read(ncxpath))
        navmap = ncx.find(q(NCX, 'navMap'))
        if navmap is None:
            raise UnsafeCoverError('NCX has no navMap')
        relative = posixpath.relpath(cover_page, posixpath.dirname(ncxpath))
        matches = [n for n in navmap.iter(q(NCX, 'navPoint'))
                   if any(resource_path(ncxpath, c.get('src')) == cover_page
                          for c in n.findall(q(NCX,'content')) if c.get('src'))]
        if len(matches) > 1:
            raise UnsafeCoverError('Multiple NCX cover entries')
        if matches:
            target = matches[0]
            if target.getparent() is navmap:
                navmap.remove(target); navmap.insert(0, target)
            # Preserve existing playOrder/ids when merely moving one entry.
        else:
            all_ids = {n.get('id') for n in navmap.iter(q(NCX,'navPoint'))}
            name = 'kobo-cover-point'; i = 2
            while name in all_ids:
                name = 'kobo-cover-point-%d' % i; i += 1
            all_p = list(navmap.iter(q(NCX,'navPoint')))
            for n in all_p:
                if n.get('playOrder') is not None:
                    n.set('playOrder', str(int(n.get('playOrder')) + 1))
            cover = etree.Element(q(NCX,'navPoint'), id=name, playOrder='1')
            label = etree.SubElement(cover,q(NCX,'navLabel'))
            txt = etree.SubElement(label,q(NCX,'text')); txt.text = '封面'
            etree.SubElement(cover,q(NCX,'content'), src=relative)
            navmap.insert(0, cover)
        # Ensure monotonically increasing playOrder for NCX top-level reorders.
        for index, n in enumerate(navmap.iter(q(NCX,'navPoint')), 1):
            n.set('playOrder', str(index))
        changes[ncxpath] = serialize(ncx, z.read(ncxpath))


def make_fix(input_file, output_file):
    a, b = Path(input_file).resolve(), Path(output_file).resolve()
    if a == b or b.exists():
        raise UnsafeCoverError('Output must be new and distinct from input')
    with ZipFile(a) as zin:
        d = describe(zin)
        if d['status'] == 'MANUAL_REVIEW':
            raise UnsafeCoverError(d['reason'])
        changes = {}
        addition = None
        if d['status'] == 'OK':
            # Already correct, no-op copy is byte-for-byte identical.
            b.write_bytes(a.read_bytes())
            return {'operation':'NO_CHANGE','output':str(b)}
        if d['status'] == 'REPAIR_NAV':
            cover_page = d['matches'][0][2]
            op = 'REPAIR_COVER_NAV'
        elif d['status'] == 'INSERT_EXISTING':
            ident, cover_page = d['offspine_matches'][0]
            d['spine'].insert(0, etree.Element(q(OPF, 'itemref'), idref=ident, linear='yes'))
            op = 'INSERT_EXISTING_COVER'
        elif d['status'] == 'MOVE_EXISTING':
            index, ref, cover_page = d['matches'][0]
            d['spine'].remove(ref); ref.set('linear', 'yes'); d['spine'].insert(0, ref)
            op = 'MOVE_EXISTING_COVER'
        else:
            op = 'CREATE_COVER_PAGE'
            base = posixpath.join(posixpath.dirname(d['opf_path']), 'Text')
            existing = set(zin.namelist())
            cover_page = posixpath.join(base, 'kobo-cover.xhtml')
            i = 2
            while cover_page in existing:
                cover_page = posixpath.join(base, 'kobo-cover-%d.xhtml' % i); i+=1
            ident = 'kobo-cover-page'
            i = 2
            while ident in d['items']:
                ident = 'kobo-cover-page-%d' % i; i+=1
            href = posixpath.relpath(cover_page,posixpath.dirname(d['opf_path']))
            pic_relative = posixpath.relpath(d['cover'],posixpath.dirname(cover_page))
            mi = etree.Element(q(OPF,'item'), id=ident, href=href, **{'media-type':MEDIA_XHTML})
            d['manifest'].insert(0, mi)
            itemref = etree.Element(q(OPF,'itemref'), idref=ident, linear='yes')
            d['spine'].insert(0, itemref)
            addition = (cover_page,new_cover_html(pic_relative))
        place_nav_cover(zin, d, changes, cover_page)
        if d['status'] != 'REPAIR_NAV':
            changes[d['opf_path']] = serialize(d['opf'],zin.read(d['opf_path']))
        with ZipFile(b, 'w') as zout:
            for inf in zin.infolist():
                zout.writestr(copy.copy(inf), changes.get(inf.filename,zin.read(inf.filename)))
            if addition:
                inf = ZipInfo(addition[0]); inf.compress_type = ZIP_DEFLATED
                inf.date_time = (2026,11,21,0,0,0)
                zout.writestr(inf,addition[1])
    return {'operation':op, 'output':str(b), 'changed_files':sorted(changes),
            'added_files': [addition[0]] if addition else []}


def verify(a,b):
    with ZipFile(a) as old, ZipFile(b) as new:
        di, do = describe(old), describe(new)
        if di['status'] == 'MANUAL_REVIEW':
            raise UnsafeCoverError('Source cover ambiguous')
        if do['status'] != 'OK':
            raise UnsafeCoverError('Output cover not first / not unique: '+do['status'])
        expected = [r.get('idref') for r in di['refs']]
        actual = [r.get('idref') for r in do['refs']]
        if di['status'] == 'INSERT_EXISTING':
            if actual != [di['offspine_matches'][0][0]] + expected:
                raise UnsafeCoverError('Incorrect insertion of existing cover')
        elif di['status'] == 'ADD_COVER':
            if actual[1:] != expected:
                raise UnsafeCoverError('Original spine order changed')
        elif di['status'] == 'MOVE_EXISTING':
            index = di['matches'][0][0]
            if actual != [expected[index]] + expected[:index] + expected[index+1:]:
                raise UnsafeCoverError('Unexpected original spine reordering')
        elif expected != actual:
            raise UnsafeCoverError('Unexpected spine edit in no-op')
        oldnames=set(old.namelist()); newnames=set(new.namelist())
        added=newnames-oldnames; deleted=oldnames-newnames
        if deleted or len(added) > (1 if di['status']=='ADD_COVER' else 0):
            raise UnsafeCoverError('Unexpected ZIP entries added/deleted')
        navs,ncxs=find_nav_paths(di)
        allowed={di['opf_path']}|set(navs)|set(ncxs)
        diffs=[]
        for filename in oldnames:
            if old.read(filename)!=new.read(filename):
                diffs.append(filename)
                if filename not in allowed:
                    raise UnsafeCoverError('Unexpected modified file: '+filename)
        if new.testzip() is not None:
            raise UnsafeCoverError('Output corrupt')
        if new.namelist()[0] != 'mimetype' or new.getinfo('mimetype').compress_type != 0:
            raise UnsafeCoverError('EPUB mimetype must be first and stored')
        return {'cover_status':do['status'], 'source_status':di['status'],
                'original_spine_entries':len(di['refs']),'output_spine_entries':len(do['refs']),
                'changed_original_files':sorted(diffs),'added_files':sorted(added),
                'all_original_nonmetadata_bytes_unchanged':True}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='action',required=True)
    scan=sub.add_parser('scan');scan.add_argument('epub')
    fix=sub.add_parser('fix'); fix.add_argument('input');fix.add_argument('output')
    check=sub.add_parser('verify');check.add_argument('input');check.add_argument('output')
    args=ap.parse_args(argv)
    try:
        if args.action=='scan':
            with ZipFile(args.epub) as z: result=report(describe(z))
        elif args.action=='fix': result=make_fix(args.input,args.output)
        else: result=verify(args.input,args.output)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if args.action=='scan' and result['status']=='MANUAL_REVIEW':return 2
        return 0
    except (UnsafeCoverError,KeyError,FileNotFoundError,etree.XMLSyntaxError,ValueError) as exc:
        print('ERROR: '+str(exc),file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
