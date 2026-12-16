#!/usr/bin/env python3
"""Conservative Kobo portrait SVG-wrapper repair for confirmed single-page inserts.

Needs Python >= 3.9, lxml, Pillow. Never modifies bitmap bytes or normal chapters.

  python scripts/kobo_insert_page.py scan book.kepub.epub
  python scripts/kobo_insert_page.py fix book.kepub.epub repaired.kepub.epub \
      --page 'OEBPS/text/ins1.xhtml' --page 'OEBPS/text/ins2.xhtml'
  python scripts/kobo_insert_page.py verify book.kepub.epub repaired.kepub.epub \
      --page 'OEBPS/text/ins1.xhtml' --page 'OEBPS/text/ins2.xhtml'

Risk scan ≠ proof of real-device overflow. Explicit --page selections are mandatory.
"""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path
import fnmatch
import json
import posixpath
import re
import sys
from zipfile import ZipFile, ZIP_STORED
from PIL import Image
from lxml import etree
from kobo_svg_art import candidate, opf_spine, xml, X, S, _length

CSS = '''/* Kobo portrait raster leaf; page-local override v1.3. */
html, body { margin:0 !important; padding:0 !important; width:100%; max-width:100% !important; }
body.kobo-portrait-insert { text-align:center; text-indent:0 !important; line-height:1; }
body.kobo-portrait-insert .kobo-portrait-frame {
  display:block; width:100%; max-width:100%; box-sizing:border-box;
  margin:0 auto !important; padding:0 !important; text-align:center;
  text-indent:0 !important; line-height:0;
  page-break-inside:avoid; break-inside:avoid; -webkit-column-break-inside:avoid;
}
body.kobo-portrait-insert img.kobo-portrait-image {
  display:block; width:auto !important; height:auto !important;
  max-width:90% !important; max-height:86vh !important;
  margin:0 auto !important; padding:0 !important; border:0;
  vertical-align:top; object-fit:contain; object-position:center center;
  page-break-inside:avoid; break-inside:avoid; -webkit-column-break-inside:avoid;
}
'''


def _safe_image(z, path):
    """Only expose provably simple, single-raster, portrait SVG wrapper pages."""
    c = candidate(z, path)
    if c is None: return None
    doc = xml(z.read(path))
    svg = doc.find('.//' + S('svg'))
    image = svg.find(S('image'))
    w, h = _length(image.get('width')), _length(image.get('height'))
    vb = svg.get('viewBox', '').replace(',', ' ').split()
    if not w or not h or len(vb) != 4: return None
    try:
        vx,vy,vw,vh = map(float,vb)
        if abs(vx)>1e-6 or abs(vy)>1e-6 or abs(vw-w)>1 or abs(vh-h)>1: return None
    except (ValueError,ZeroDivisionError): return None
    try:
        with Image.open(BytesIO(z.read(c['image']))) as im:
            iw,ih = im.size
            if not iw or not ih or iw>ih: return None
    except Exception:return None
    if abs((w/h)/(iw/ih)-1) > 0.015:return None
    # Keep out mixed layouts and prevent touching nested containers.
    body=doc.find(X('body'));wrap=next(iter(body))
    if len(body)!=1 or wrap.tag != X('div') or wrap[0] is not svg:return None
    hints=[]
    sw,sh=svg.get('width',''),svg.get('height','')
    for value,label in ((sw,'SVG width'),(sh,'SVG height')):
        m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*%\s*',value)
        if m and float(m.group(1))>100:hints.append(label+' >100%')
    head=doc.find(X('head'))
    styles=' '.join((e.text or '') for e in head.findall(X('style'))) if head is not None else ''
    if re.search(r'margin\s*:\s*[^;{}]*-\s*\d',styles,re.I):hints.append('negative margin in inline CSS')
    return dict(c,dimensions=[iw,ih],svg_size=[sw,sh],wrapper_class=wrap.get('class',''),risk_hints=hints)


def scan(path):
    with ZipFile(path) as z:
        _,spine=opf_spine(z)
        inserts=[]
        for index,p in enumerate(spine,1):
            item=_safe_image(z,p)
            if item:
                item['spine_position']=index
                inserts.append(item)
        return {'spine_pages':len(spine),'safe_portrait_svg_candidates':inserts,
                'candidate_count':len(inserts),'risky_candidate_count':sum(bool(i['risk_hints']) for i in inserts),
                'notice':'候选仅供定位。修复需逐页确认，并显式指定 --page；扫描不能证明 Kobo 实机跨页。'}


def _choose(report, patterns):
    if not patterns:raise ValueError('必须使用一个或多个 --page 指定已确认需要修复的插页，拒绝全书自动修复。')
    known={x['page']:x for x in report['safe_portrait_svg_candidates']}
    pages=[]
    for pat in patterns:
        match=[name for name in known if fnmatch.fnmatchcase(name,pat)]
        if not match:raise ValueError(f'指定路径不属于可安全修复的独立竖版插页: {pat}')
        pages.extend(match)
    return {name:known[name] for name in dict.fromkeys(pages)}


def _patched(data,c):
    doc=xml(data)
    head=doc.find(X('head'));body=doc.find(X('body'))
    if head is None or body is None:raise ValueError('XHTML head/body missing')
    old=next(iter(body))
    replacement=etree.Element(X('div'))
    for key,value in old.attrib.items():
        if key != 'class':replacement.set(key,value)
    replacement.set('class','kobo-portrait-frame')
    img=etree.SubElement(replacement,X('img'))
    img.set('class','kobo-portrait-image')
    img.set('src',c['original_href']);img.set('alt','')
    img.set('width',str(c['dimensions'][0]));img.set('height',str(c['dimensions'][1]))
    replacement.tail=old.tail
    body.replace(old,replacement)
    classes=body.get('class','').split()
    if 'kobo-portrait-insert' not in classes:classes.append('kobo-portrait-insert')
    body.set('class',' '.join(classes))
    st=etree.SubElement(head,X('style'))
    st.set('type','text/css');st.text=CSS
    doctype=doc.getroottree().docinfo.doctype
    return etree.tostring(doc,encoding='utf-8',xml_declaration=True,doctype=doctype or None)


def _text(data):
    root=xml(data)
    body=root.find(X('body'))
    return ''.join(body.itertext()) if body is not None else None


def verify(source, dest, pages):
    errors=[]; modified=[]; permitted=set(pages)
    with ZipFile(source) as a,ZipFile(dest) as b:
        if b.testzip() is not None:errors.append('ZIP CRC invalid')
        if len(a.namelist())!=len(set(a.namelist())) or len(b.namelist())!=len(set(b.namelist())):
            errors.append('Duplicate ZIP members')
        if a.namelist()!=b.namelist():errors.append('ZIP members/order changed')
        if b.infolist()[0].filename!='mimetype' or b.getinfo('mimetype').compress_type!=ZIP_STORED:
            errors.append('EPUB mimetype should be first/uncompressed')
        if b.read('mimetype')!=b'application/epub+zip':errors.append('Invalid EPUB mimetype')
        try:
            _,sa=opf_spine(a);_,sb=opf_spine(b)
            if sa != sb:errors.append('Spine order changed')
        except Exception as e:errors.append('Spine error: '+str(e))
        for name in a.namelist():
            if name not in b.namelist():continue
            left,right=a.read(name),b.read(name)
            if left==right:continue
            modified.append(name)
            if name not in permitted: errors.append('Unexpected changed file: '+name)
            if not name.endswith(('.xhtml','.htm','.html')):errors.append('Non-XHTML changed: '+name)
            else:
                try:
                    if _text(left).strip()!=_text(right).strip():errors.append('Body text changed: '+name)
                    safe=_safe_image(a,name)
                    if safe is None or _patched(left,safe)!=right:
                        errors.append('Change is not the permitted portrait repair: '+name)
                    doc=xml(right)
                    if not set(xml(left).xpath('//@id'))<=set(doc.xpath('//@id')):
                        errors.append('Original anchor lost: '+name)
                    imgs=doc.findall('.//'+X('img'))
                    marked=[i for i in imgs if i.get('class')=='kobo-portrait-image']
                    if len(marked)!=1 or doc.find('.//'+S('svg')) is not None:
                        errors.append('Portrait page not cleanly converted: '+name)
                except Exception as e:errors.append(f'Invalid XHTML {name}: {e}')
        for name in permitted:
            if name not in modified:errors.append('Requested target not modified: '+name)
        for name in b.namelist():
            if name.endswith(('.xhtml','.html')):
                try:xml(b.read(name))
                except Exception as e:errors.append('Broken XHTML: '+name+': '+str(e))
    return {'modified':sorted(modified),'expected':sorted(permitted),'errors':errors,
            'resources_unchanged':not any(not n.endswith(('.xhtml','.html','.htm')) for n in modified),
            'kobo_device_test':'not performed'}


def fix(source,dest,patterns):
    source,dest=Path(source),Path(dest)
    if source.resolve()==dest.resolve():raise ValueError('Refusing to overwrite input EPUB')
    report=scan(source)
    chosen=_choose(report,patterns)
    if dest.exists():raise FileExistsError('Output exists, refusing overwrite: '+str(dest))
    if dest.parent and not dest.parent.exists():raise ValueError('Output directory does not exist')
    try:
        with ZipFile(source) as zin,ZipFile(dest,'w') as zout:
            if zin.infolist()[0].filename!='mimetype' or zin.getinfo('mimetype').compress_type!=ZIP_STORED:
                raise ValueError('EPUB mimetype must be first and uncompressed')
            if zin.read('mimetype')!=b'application/epub+zip':raise ValueError('Invalid EPUB mimetype')
            for info in zin.infolist():
                raw=zin.read(info.filename)
                if info.filename in chosen:raw=_patched(raw,chosen[info.filename])
                zout.writestr(info,raw)
        checks=verify(source,dest,chosen)
        if checks['errors']:raise ValueError('Post-fix verification failed: '+str(checks['errors'][:3]))
        return {'selected':list(chosen),'selected_count':len(chosen),'verification':checks,
                'note':'单页与垂直位置的最终效果尚需 Kobo 实机复查'}
    except Exception:
        if dest.exists():dest.unlink()
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest='command',required=True)
    s=subs.add_parser('scan');s.add_argument('epub')
    f=subs.add_parser('fix');f.add_argument('epub');f.add_argument('output');f.add_argument('--page',action='append',required=True)
    v=subs.add_parser('verify');v.add_argument('original');v.add_argument('repaired');v.add_argument('--page',action='append',required=True)
    a=p.parse_args()
    try:
        if a.command=='scan':r=scan(a.epub)
        elif a.command=='fix':r=fix(a.epub,a.output,a.page)
        else:
            report=scan(a.original)
            chosen=_choose(report,a.page)
            r=verify(a.original,a.repaired,chosen)
        print(json.dumps(r,ensure_ascii=False,indent=2))
        if a.command=='verify' and r['errors']:return 1
    except Exception as e:
        print('ERROR:',e,file=sys.stderr);return 2
    return 0
if __name__=='__main__':raise SystemExit(main())
