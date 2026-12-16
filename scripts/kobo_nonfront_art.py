#!/usr/bin/env python3
"""v1.4: find/review/repair isolated raster-in-SVG pages anywhere in a KEPUB.

A valid raster-in-SVG page may occur as a chapter-ending art leaf rather than in
front matter. Scan EVERY spine item. Every candidate must be assigned a review
status, even when automatic repair has not been approved. Explicit --page paths
are mandatory for modifying anything; there is NO all/fix-all mode.

Dependencies: lxml, Pillow; Python 3.9+.

  python scripts/kobo_nonfront_art.py scan input.kepub.epub
  python scripts/kobo_nonfront_art.py fix input.kepub.epub out.kepub.epub \
      --page 'OEBPS/Text/chapter_0113.xhtml' \
      --page 'OEBPS/Text/chapter_0154.xhtml'
  python scripts/kobo_nonfront_art.py verify input.kepub.epub out.kepub.epub \
      --page 'OEBPS/Text/chapter_0113.xhtml' \
      --page 'OEBPS/Text/chapter_0154.xhtml'

A browser viewport simulation is only a proxy for Kobo pagination, NOT a Kobo
real-device confirmation. Never assert real-device success based on this tool.
"""
import argparse
import json
import posixpath
import re
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

from PIL import Image
from lxml import etree

from kobo_svg_art import X, S, _length, candidate, opf_spine, xml

CSS = '''/* v1.4 isolated portrait raster: page-local, not a global image override. */
body.kobo-single-art-page {
  margin: 0 !important; padding: 0 !important; text-indent: 0 !important;
  text-align: center;
}
body.kobo-single-art-page .kobo-single-art {
  display: block; width: 100%; max-width: 100%; box-sizing: border-box;
  margin: 4vh auto 0 !important; padding: 0 !important;
  text-align: center; text-indent: 0 !important; line-height: 0;
  page-break-inside: avoid; break-inside: avoid;
  -webkit-column-break-inside: avoid;
}
body.kobo-single-art-page .kobo-single-art img {
  display: block; width: auto !important; height: auto !important;
  max-width: 96% !important; max-height: 92vh !important;
  margin: 0 auto !important; padding: 0 !important;
  object-fit: contain; object-position: center center;
  page-break-inside: avoid; break-inside: avoid;
  -webkit-column-break-inside: avoid;
}
'''


def safe_candidate(z, page):
    """Refuse mixed content, modified/complex SVG and image/viewBox mismatches."""
    base = candidate(z, page)
    if base is None:
        return None
    root = xml(z.read(page))
    svg = root.find('.//' + S('svg'))
    image = svg.find(S('image'))
    w, h = _length(image.get('width')), _length(image.get('height'))
    vb = svg.get('viewBox', '').replace(',', ' ').split()
    if w is None or h is None or w <= 0 or h <= 0 or len(vb) != 4:
        return None
    try:
        x, y, vw, vh = map(float, vb)
    except ValueError:
        return None
    if abs(x)>1e-6 or abs(y)>1e-6 or abs(vw-w)>1 or abs(vh-h)>1:
        return None
    with Image.open(BytesIO(z.read(base['image']))) as im:
        iw, ih = im.size
    if iw < 1 or ih < 1 or iw >= ih:  # this patch is for portrait pages only
        return None
    if abs((iw/ih)/(w/h)-1) > .015:
        return None
    body=root.find(X('body'))
    if body is None or len(body)!=1:
        return None
    wrapper=body[0]
    if wrapper.tag != X('div') or len(wrapper)!=1 or wrapper[0] is not svg:
        return None
    # Existing Kobo fixes and unexpected attributes are never silently replaced.
    if body.get('class') or wrapper.get('style') or wrapper.get('id'):
        return None
    if wrapper.get('class') not in (None,'qmp'):
        return None
    if any(e.tag in (X('img'),X('style')) for e in body.iter()):
        return None
    return {
        **base,
        'dimensions': [iw,ih],
        'svg_dimensions': [svg.get('width'),svg.get('height')],
        'wrapper_class': wrapper.get('class',''),
        'title': (root.findtext(X('head')+'/'+X('title')) or ''),
    }


def _style_risks(z, page, svg_width, svg_height, wrapper_class):
    root=xml(z.read(page))
    head=root.find(X('head'))
    styles=[]
    for st in head.findall(X('style')) if head is not None else []:
        styles.append(st.text or '')
    for el in head.findall(X('link')) if head is not None else []:
        if el.get('rel','').lower()!='stylesheet':
            continue
        href=el.get('href','').split('#')[0].split('?')[0]
        if not href or href.startswith('/') or ':' in href:
            continue
        path=posixpath.normpath(posixpath.join(posixpath.dirname(page),href))
        if path in z.namelist():
            styles.append(z.read(path).decode('utf8','replace'))
    css='\n'.join(styles)
    hints=[]
    if svg_width in ('100%','100.0%') and svg_height in ('100%','100.0%'):
        hints.append('SVG width/height both 100%: may be measured against incompatible boxes')
    if wrapper_class=='qmp' and re.search(r'\.qmp\s*>?\s*svg\s*\{',css):
        hints.append('Inherited .qmp SVG override exists')
    if re.search(r'max-height\s*:\s*9[0-9]\s*vh',css,re.I):
        hints.append('Viewport-height cap exists; not proof of full-size/centering')
    return hints


def scan(source):
    with ZipFile(source) as z:
        _,spine=opf_spine(z)
        entries=[]
        for i,path in enumerate(spine,1):
            c=safe_candidate(z,path)
            if c is None:
                continue
            c['spine_position']=i
            c['location']='not restricted to front matter'
            c['risk_hints']=_style_risks(z,path,*c['svg_dimensions'],c['wrapper_class'])
            c['review_status']='REVIEW_REQUIRED'
            entries.append(c)
        return {'spine_pages':len(spine),'candidate_count':len(entries),
                'review_required_count':len(entries),'candidates':entries,
                'unreviewed_pages':[x['page'] for x in entries],
                'policy':'Every isolated candidate in the entire spine requires explicit review; no auto-fix or auto-pass.',
                'device_verified':False}


def _checked_pages(report,pages):
    if not pages:
        raise ValueError('At least one exact --page is mandatory; no fix-all option')
    known={c['page']:c for c in report['candidates']}
    selected={}
    for p in pages:
        if p not in known:
            raise ValueError('Not an exact safe isolated SVG portrait candidate: '+p)
        selected[p]=known[p]
    return selected


def _patch(content, meta):
    doc=xml(content)
    head=doc.find(X('head'))
    body=doc.find(X('body'))
    if head is None or body is None:
        raise ValueError('Missing XHTML head/body')
    old=body[0]
    replacement=etree.Element(X('div'))
    replacement.set('class','kobo-single-art')
    img=etree.SubElement(replacement,X('img'))
    img.set('src',meta['original_href'])
    img.set('alt',meta['title'] or '独立插图')
    replacement.tail=old.tail
    body.replace(old,replacement)
    body.set('class','kobo-single-art-page')
    style=etree.SubElement(head,X('style'))
    style.set('type','text/css')
    style.text=CSS
    doctype=doc.getroottree().docinfo.doctype
    return etree.tostring(doc,encoding='utf-8',xml_declaration=True,doctype=doctype or None)


def _body_text(content):
    root=xml(content)
    body=root.find(X('body'))
    if body is None:
        return None
    text=''.join(body.itertext())
    # Image-only pages have formatting whitespace but no real body text.
    # Keep exact comparison for every non-empty passage.
    return text if text.strip() else ''


def verify(original,output,pages):
    report=scan(original)
    selected=_checked_pages(report,pages)
    errors=[];changed=[]
    with ZipFile(original) as a,ZipFile(output) as b:
        if a.namelist()!=b.namelist():
            errors.append('Archive member names/order modified')
        if b.testzip() is not None:
            errors.append('Output ZIP CRC failure')
        if not b.infolist() or b.infolist()[0].filename!='mimetype' or b.getinfo('mimetype').compress_type!=ZIP_STORED:
            errors.append('EPUB mimetype entry invalid')
        if b.read('mimetype')!=b'application/epub+zip':
            errors.append('EPUB mimetype payload invalid')
        try:
            if opf_spine(a)!=opf_spine(b):
                errors.append('OPF/spine order modified')
        except Exception as ex:
            errors.append('Spine verification failed: '+str(ex))
        for name in a.namelist():
            if name not in b.namelist():
                continue
            original_bytes, output_bytes=a.read(name),b.read(name)
            if original_bytes==output_bytes:
                continue
            changed.append(name)
            if name not in selected:
                errors.append('Nonselected file modified: '+name)
            if not name.lower().endswith(('.xhtml','.html','.htm')):
                errors.append('Nontext resource modified: '+name)
                continue
            if _body_text(original_bytes)!=_body_text(output_bytes):
                errors.append('Visible body text changed: '+name)
            try:
                root=xml(output_bytes)
                body=root.find(X('body'))
                if body is None or body.get('class')!='kobo-single-art-page' or len(body.findall('.//'+X('img')))!=1 or body.findall('.//'+S('svg')):
                    errors.append('Failed localized image replacement: '+name)
            except Exception as ex:
                errors.append('Malformed modified XHTML '+name+': '+str(ex))
        for page in selected:
            if page not in changed:
                errors.append('Requested target not modified: '+page)
    return {'changed_files':sorted(changed),'selected_pages':sorted(selected),
            'errors':errors,'passed':not errors,'other_resources_byte_identical':not errors,
            'device_verified':False}


def fix(original,output,pages):
    original,output=Path(original),Path(output)
    if original.resolve()==output.resolve():
        raise ValueError('Refusing to overwrite the source file')
    if output.exists():
        raise FileExistsError('Output already exists')
    report=scan(original)
    selected=_checked_pages(report,pages)
    try:
        with ZipFile(original) as a,ZipFile(output,'w') as b:
            if not a.infolist() or a.infolist()[0].filename!='mimetype' or a.getinfo('mimetype').compress_type!=ZIP_STORED:
                raise ValueError('Input mimetype must be the first ZIP entry and uncompressed')
            for entry in a.infolist():
                content=a.read(entry.filename)
                if entry.filename in selected:
                    content=_patch(content,selected[entry.filename])
                b.writestr(entry,content)
        result=verify(original,output,list(selected))
        if not result['passed']:
            raise ValueError('Output verification failed: '+repr(result['errors']))
        return {'scan_candidates':report['candidate_count'],
                'modified_pages':list(selected),'remaining_review_pages':[
                    c['page'] for c in report['candidates'] if c['page'] not in selected],
                'verification':result}
    except Exception:
        if output.exists():output.unlink()
        raise


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sp=ap.add_subparsers(dest='cmd',required=True)
    a=sp.add_parser('scan');a.add_argument('epub')
    a=sp.add_parser('fix');a.add_argument('original');a.add_argument('output');a.add_argument('--page',action='append',required=True)
    a=sp.add_parser('verify');a.add_argument('original');a.add_argument('output');a.add_argument('--page',action='append',required=True)
    args=ap.parse_args()
    try:
        if args.cmd=='scan':result=scan(args.epub)
        elif args.cmd=='fix':result=fix(args.original,args.output,args.page)
        else:result=verify(args.original,args.output,args.page)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result.get('passed',True) else 1
    except Exception as ex:
        print('ERROR: '+str(ex),file=sys.stderr)
        return 2

if __name__=='__main__':
    raise SystemExit(main())
