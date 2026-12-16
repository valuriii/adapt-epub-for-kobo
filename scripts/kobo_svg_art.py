#!/usr/bin/env python3
"""Detect and narrowly repair isolated raster-in-SVG full-page art in EPUB/KEPUB.

Python >=3.9, lxml and Pillow required. No bitmap re-encoding or general EPUB rewriting.

Usage:
  python scripts/kobo_svg_art.py scan input.kepub.epub
  python scripts/kobo_svg_art.py fix input.kepub.epub output.kepub.epub
  python scripts/kobo_svg_art.py fix input.kepub.epub output.kepub.epub --scope all
  python scripts/kobo_svg_art.py verify input.kepub.epub output.kepub.epub
"""
import argparse
import fnmatch
from io import BytesIO
from PIL import Image
import hashlib
import json
import math
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, ZIP_STORED
from lxml import etree

XHTML = 'http://www.w3.org/1999/xhtml'
SVG = 'http://www.w3.org/2000/svg'
XLINK = 'http://www.w3.org/1999/xlink'
OPF = 'http://www.idpf.org/2007/opf'
CONT = 'urn:oasis:names:tc:opendocument:xmlns:container'
X = lambda s: '{%s}%s' % (XHTML, s)
S = lambda s: '{%s}%s' % (SVG, s)

STYLE = '''/* Scoped Kobo SVG-wrapped full-page raster artwork repair, v1.1. */
body.kobo-fullpage-art-page { margin:0 !important; padding:0 !important; text-align:center; }
body.kobo-fullpage-art-page .kobo-fullpage-art { display:block; width:100%; max-width:100%; margin:0 auto !important; padding:0 !important; text-align:center; text-indent:0 !important; line-height:0; page-break-inside:avoid; }
body.kobo-fullpage-art-page .kobo-fullpage-art img { display:block; width:100% !important; max-width:100% !important; height:auto !important; max-height:99vh; margin:0 auto !important; padding:0 !important; object-fit:contain; object-position:center center; page-break-inside:avoid; }
'''

def xml(data):
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, recover=False, huge_tree=True))

def opf_spine(z):
    container = xml(z.read('META-INF/container.xml'))
    el = container.find('.//{%s}rootfile' % CONT)
    if el is None: raise ValueError('Missing EPUB rootfile declaration')
    opf = el.get('full-path')
    if not opf or opf not in z.namelist(): raise ValueError('Invalid EPUB OPF path')
    root = xml(z.read(opf))
    items = {n.get('id'):n.get('href') for n in root.findall('.//{%s}manifest/{%s}item' %(OPF,OPF))}
    base = posixpath.dirname(opf)
    paths = []
    for node in root.findall('.//{%s}spine/{%s}itemref' % (OPF,OPF)):
        href = items.get(node.get('idref'))
        if not href: raise ValueError('Spine idref not found in manifest')
        path = posixpath.normpath(posixpath.join(base,unquote(urlsplit(href).path)))
        if path not in z.namelist(): raise ValueError('Spine XHTML not found: '+path)
        paths.append(path)
    return opf,paths

def _length(value):
    if not value: return None
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*',value)
    return float(m.group(1)) if m else None

def _in_epub(path, link):
    u = urlsplit(link)
    if u.scheme or u.netloc or not u.path or u.path.startswith('/'): return None
    name = posixpath.normpath(posixpath.join(posixpath.dirname(path),unquote(u.path)))
    if name == '..' or name.startswith('../'): return None
    return name

def candidate(z, path, doc=None):
    try: root = doc if doc is not None else xml(z.read(path))
    except Exception: return None
    body = root.find(X('body'))
    if body is None: return None
    # Refuse pages containing visible prose, unrelated pictures, or vector compositions.
    if ''.join(body.itertext()).strip(): return None
    if body.findall('.//'+X('img')): return None
    svgs = body.findall('.//'+S('svg'))
    if len(svgs) != 1: return None
    svg = svgs[0]
    if len(svg) != 1 or svg[0].tag != S('image'): return None
    image = svg[0]
    # Only strip SVG wrappers that are visually equivalent to an unmodified raster.
    if any(k in image.attrib for k in ('transform','filter','clip-path','mask','opacity','style')): return None
    if any(k in svg.attrib for k in ('transform','filter','clip-path','mask','opacity','style')): return None
    # Retain SVG-specific anchors and rendering behavior by declining to flatten them.
    if any('id' in el.attrib or '{http://www.w3.org/XML/1998/namespace}id' in el.attrib for el in (svg,image)): return None
    if any('on' == key[:2].lower() for el in (svg,image) for key in el.attrib): return None
    if any(value in el.get('preserveAspectRatio','') for el in (svg,image) for value in ('slice','none')): return None
    if (image.get('x') or '0') not in ('0','0px') or (image.get('y') or '0') not in ('0','0px'): return None
    bbox = svg.get('viewBox', '').replace(',', ' ').split()
    w,h = _length(image.get('width')),_length(image.get('height'))
    if len(bbox)!=4 or w is None or h is None: return None
    try: vx,vy,vw,vh = map(float,bbox)
    except ValueError: return None
    if not all(math.isfinite(v) for v in (vx,vy,vw,vh,w,h)): return None
    if vx != 0 or vy != 0 or min(vw,vh,w,h) <= 0: return None
    # Equal ratios alone allow an inset or an oversized image to be discarded.
    if abs(w/vw-1)>0.000001 or abs(h/vh-1)>0.000001: return None
    href = image.get('{%s}href'%XLINK) or image.get('href')
    if not href: return None
    target = _in_epub(path,href)
    if target not in z.namelist() or not target.lower().endswith(('.jpg','.jpeg','.png','.gif','.webp')): return None
    # Removing the SVG must not change the shape of an image deliberately
    # letterboxed or stretched by the original artwork viewport.
    try:
        with Image.open(BytesIO(z.read(target))) as im:
            iw,ih = im.size
            if not iw or not ih or abs((iw/ih)/(w/h)-1)>0.015: return None
            if getattr(im,'n_frames',1) != 1: return None
    except Exception: return None
    # Restrict to standard one-wrapper, one-SVG pages; do not delete other content.
    children = [e for e in body if isinstance(e.tag,str)]
    if len(children)!=1 or children[0].tag!=X('div') or len(children[0])!=1 or children[0][0] is not svg: return None
    wrapper=children[0]
    if ''.join(wrapper.itertext()).strip(): return None
    if 'style' in wrapper.attrib or any(k.lower().startswith('on') for k in wrapper.attrib): return None
    if any(not isinstance(e.tag,str) for e in body): return None
    return {'page':path,'image':target,'original_href':href}

def scan(epub, max_front_pages=40,min_run=3):
    with ZipFile(epub) as z:
        _,spine=opf_spine(z)
        found = {p:candidate(z,p) for p in spine}
        found = {p:c for p,c in found.items() if c is not None}
        # Choose the longest early contiguous image-only group, not every SVG page.
        groups=[]; group=[]
        for p in spine[:max_front_pages]:
            if p in found: group.append(p)
            else:
                if len(group)>=min_run: groups.append(group)
                group=[]
        if len(group)>=min_run: groups.append(group)
        selected=set(max(groups,key=len)) if groups else set()
        return {'total_spine':len(spine),'candidates':[found[p] for p in spine if p in found],
                'front_run':[found[p] for p in spine if p in selected],
                'outside_front_run':[found[p] for p in spine if p in found and p not in selected]}

def _repair_page(content,href):
    doc=xml(content)
    body=doc.find(X('body'))
    wrap=next(iter(body))
    replacement=etree.Element(X('div'))
    # The wrapper may be a navigation target; retain its attributes and ID.
    for key,value in wrap.attrib.items():
        if key != 'class': replacement.set(key,value)
    replacement.set('class','kobo-fullpage-art')
    img=etree.SubElement(replacement,X('img'))
    img.set('src',href)
    img.set('alt','')
    replacement.tail=wrap.tail
    body.replace(wrap,replacement)
    cl=body.get('class','').split()
    if 'kobo-fullpage-art-page' not in cl:cl.append('kobo-fullpage-art-page')
    body.set('class',' '.join(cl))
    head=doc.find(X('head'))
    if head is None:raise ValueError('XHTML head missing')
    st=etree.SubElement(head,X('style'))
    st.set('type','text/css')
    st.text=STYLE
    dtd=doc.getroottree().docinfo.doctype
    return etree.tostring(doc,encoding='UTF-8',xml_declaration=True,doctype=dtd or None)

def fix(src,dest,scope='front-run',max_front_pages=40,pages=None):
    src=Path(src); dest=Path(dest)
    if src.resolve()==dest.resolve():raise ValueError('Refusing to overwrite source EPUB')
    report=scan(src,max_front_pages=max_front_pages)
    if scope == 'front-run':
        targets = report['front_run']
    elif scope == 'all':
        targets = report['candidates']
    else:
        if not pages:raise ValueError('--scope selected requires at least one --page glob')
        targets=[c for c in report['candidates'] if any(fnmatch.fnmatch(c['page'], pat) for pat in pages)]
        for pat in pages:
            if not any(fnmatch.fnmatch(c['page'], pat) for c in targets):
                raise ValueError('No safe SVG image-only candidate matches '+pat)
    if not targets:raise ValueError('No safely repairable image-only SVG pages selected; no output created')
    mapped={x['page']:x for x in targets}
    with ZipFile(src) as zin,ZipFile(dest,'w') as zout:
        if 'mimetype' not in zin.namelist():raise ValueError('Missing mimetype')
        mime=zin.read('mimetype')
        if mime != b'application/epub+zip':raise ValueError('Invalid mimetype')
        from zipfile import ZipInfo
        m=ZipInfo('mimetype');m.compress_type=ZIP_STORED
        zout.writestr(m,mime)
        for info in zin.infolist():
            if info.filename=='mimetype':continue
            data=zin.read(info.filename)
            if info.filename in mapped:
                if candidate(zin,info.filename) is None:raise ValueError('Content changed before write')
                data=_repair_page(data,mapped[info.filename]['original_href'])
            zout.writestr(info,data)
    with ZipFile(dest) as z:
        assert z.testzip() is None
    verified=verify(src,dest)
    if verified['errors']:
        dest.unlink(missing_ok=True)
        raise ValueError('Failed post-conversion audit: '+str(verified['errors'][:3]))
    report.update({'scope':scope,'modified':[x['page'] for x in targets],
                   'unchanged_resources_verified':verified['unchanged_resources_verified']})
    return report

def _body_text(data):
    root=xml(data)
    body=root.find(X('body'))
    if body is None:return ''
    # Exclude script/style text: style added by patch is inside head only.
    return ''.join(body.itertext())

def verify(before,after):
    errors=[]; changed=[]; kept=0
    with ZipFile(before) as a,ZipFile(after) as b:
        if b.testzip() is not None:errors.append('Output ZIP CRC failure')
        if len(a.namelist())!=len(set(a.namelist())) or len(b.namelist())!=len(set(b.namelist())):errors.append('Duplicate ZIP entries')
        if not b.infolist() or b.infolist()[0].filename!='mimetype' or b.infolist()[0].compress_type!=ZIP_STORED:errors.append('Output mimetype must be first and uncompressed')
        if 'mimetype' not in b.namelist() or b.read('mimetype')!=b'application/epub+zip':errors.append('Invalid output mimetype')
        if set(a.namelist())!=set(b.namelist()):errors.append('ZIP entry names differ')
        for n in set(a.namelist()) & set(b.namelist()):
            x,y=a.read(n),b.read(n)
            if x==y: kept+=1;continue
            changed.append(n)
            if not n.endswith(('.xhtml','.html','.htm')):errors.append('Non-XHTML file changed: '+n)
            else:
                try:
                    if _body_text(x).strip()!=_body_text(y).strip():errors.append('Page text changed: '+n)
                    c=candidate(a,n)
                    if c is None or _repair_page(x,c['original_href'])!=y:
                        errors.append('Change is not the scoped raster SVG repair: '+n)
                except Exception as e: errors.append('XML parse error for '+n+': '+str(e))
        _,spine_a=opf_spine(a);_,spine_b=opf_spine(b)
        if spine_a!=spine_b:errors.append('Reading order changed')
        for n in spine_b:
            try:xml(b.read(n))
            except Exception as e:errors.append('Invalid output XML '+n+': '+str(e))
    return {'changed_xhtml':sorted(changed),'unchanged_resources_verified':kept,
            'errors':errors}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    ss=sub.add_parser('scan');ss.add_argument('epub')
    ff=sub.add_parser('fix');ff.add_argument('epub');ff.add_argument('output');ff.add_argument('--scope',choices=['front-run','all','selected'],default='front-run');ff.add_argument('--page',action='append',help='EPUB-internal page path or glob; used with --scope selected')
    vv=sub.add_parser('verify');vv.add_argument('original');vv.add_argument('repaired')
    a=p.parse_args()
    try:
        if a.command=='scan':data=scan(a.epub)
        elif a.command=='fix':data=fix(a.epub,a.output,a.scope,pages=a.page)
        else:data=verify(a.original,a.repaired)
        print(json.dumps(data,ensure_ascii=False,indent=2))
        if a.command=='verify' and data['errors']:return 1
    except Exception as e:
        print('ERROR:',e,file=sys.stderr);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())
