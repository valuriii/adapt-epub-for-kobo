#!/usr/bin/env python3
"""Inspect and narrowly repair stretched chapter-end raster ornaments in EPUB/KEPUB.

The *candidate* scan is not a rendering result: fixed dimensions can become
unsafe when Kobo narrows the bitmap width. Repairs are opt-in and confined to
one named ornament container class (default: fengexian).

Requires Python 3.9+, Pillow, lxml. Never recompresses source bitmaps.

  python scripts/kobo_image_aspect.py scan input.kepub.epub
  python scripts/kobo_image_aspect.py fix input.kepub.epub output.kepub.epub
  python scripts/kobo_image_aspect.py verify input.kepub.epub output.kepub.epub
  python scripts/kobo_image_aspect.py fix input.epub output.epub --container-class other-end-art --page '*/chapter_0007.xhtml'
"""
from __future__ import annotations
import argparse
import copy
import fnmatch
import json
import posixpath
import re
import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit, unquote
from zipfile import ZipFile
from lxml import etree
from PIL import Image

from kobo_svg_art import opf_spine, xml

XHTML='http://www.w3.org/1999/xhtml'
IMG='{%s}img' % XHTML
DIV='{%s}div' % XHTML
# Only CSS properties related to a replaced image's geometry are overwritten.
OVERRIDES=(('display','block'),('width','100% !important'),('max-width','100% !important'),
           ('height','auto !important'),('min-height','0 !important'),
           ('max-height','none !important'),('margin-left','auto !important'),
           ('margin-right','auto !important'),('object-fit','contain'))
GEOMETRY=set(k for k,v in OVERRIDES)
PIXELS=re.compile(r'^\s*(\d+(?:\.\d+)?)\s*px\s*$',re.I)
PERCENT=re.compile(r'^\s*(\d+(?:\.\d+)?)\s*%\s*$',re.I)

def declarations(style):
    chunks=[]
    for item in (style or '').split(';'):
        if not item.strip():continue
        if ':' not in item:return None
        k,v=item.split(':',1)
        k,v=k.strip().lower(),v.strip()
        if not k or not v:return None
        chunks.append((k,v))
    return chunks

def _numeric_px(text):
    if text is None:return None
    m=PIXELS.fullmatch(text.replace('!important','').strip())
    return float(m.group(1)) if m else None

def _resolve(page,link):
    u=urlsplit(link or '')
    if u.scheme or u.netloc or not u.path or u.path.startswith('/'):return None
    p=posixpath.normpath(posixpath.join(posixpath.dirname(page),unquote(u.path)))
    if p.startswith('../') or p == '..':return None
    return p

def _is_wrapped(elem,klass):
    parent=elem.getparent()
    return parent is not None and parent.tag==DIV and klass in parent.get('class','').split()

def candidate(z,page,img,klass):
    if img.tag!=IMG or not _is_wrapped(img,klass):return None
    if list(img):return None
    if img.get('style') is None:return None
    decl=declarations(img.get('style'))
    if decl is None:return None
    d=dict(decl)
    if any(k in d for k in ('transform','translate','scale','rotate','clip','clip-path','mask','mask-image','filter')):return None
    if d.get('object-fit','fill').replace('!important','').strip() not in ('fill','contain'):return None
    w,h=d.get('width',img.get('width')),d.get('height',img.get('height'))
    # Width is specified while height is fixed: Kobo or book CSS may clamp
    # width alone, stretching the source image. Height:auto is already safe.
    if not w or _numeric_px(h) is None:return None
    if _numeric_px(w) is None and PERCENT.fullmatch(w.replace('!important','').strip()) is None:return None
    target=_resolve(page,img.get('src'))
    if not target or target not in z.namelist() or not target.lower().endswith(('.png','.jpg','.jpeg','.gif','.webp')):return None
    try:
        with Image.open(BytesIO(z.read(target))) as im:
            iw,ih=im.size
            if getattr(im,'n_frames',1)!=1:return None
    except Exception:return None
    if not ih or iw/ih < 2.5:return None  # horizontal chapter ornaments only
    # A declared absolute width/height with a deliberately different aspect
    # ratio may encode a crop; it must be reviewed rather than auto-repaired.
    nw,nh=_numeric_px(w),_numeric_px(h)
    if nw and nh and abs((nw/nh)/(iw/ih)-1)>0.02:return None
    return {'page':page,'src':target,'pixels':[iw,ih],'style':img.get('style'),
            'container_class':klass,'risk':'fixed_height_with_constrained_or_scalable_width'}

def scan(epub,container_class='fengexian',page_patterns=None):
    found=[];pages=0
    with ZipFile(epub) as z:
        _,spine=opf_spine(z)
        for page in spine:
            if page_patterns and not any(fnmatch.fnmatch(page,pat) for pat in page_patterns):continue
            root=xml(z.read(page))
            pages+=1
            for img in root.iter(IMG):
                c=candidate(z,page,img,container_class)
                if c:found.append(c)
    return {'examined_spine_pages':pages,'candidate_pages':len(set(x['page'] for x in found)),
            'candidate_images':len(found),'container_class':container_class,'candidates':found,
            'note':'Code-level distortion risk, not Kobo rendering proof'}

def amended(style):
    parts=declarations(style)
    if parts is None:raise ValueError('Invalid inline CSS')
    cleaned=[(k,v) for k,v in parts if k not in GEOMETRY]
    cleaned.extend(OVERRIDES)
    return '; '.join(f'{k}: {v}' for k,v in cleaned)+';'

def fix(src,dst,container_class='fengexian',page_patterns=None):
    src=Path(src);dst=Path(dst)
    if src.resolve()==dst.resolve():raise ValueError('Refusing to overwrite input')
    report=scan(src,container_class,page_patterns)
    if not report['candidate_images']:raise ValueError('No safe chapter-end ornament candidates; output not created')
    bypage={}
    for x in report['candidates']:bypage.setdefault(x['page'],[]).append(x)
    count=0;changed=[]
    with ZipFile(src) as zin, ZipFile(dst,'w') as zout:
        for info in zin.infolist():
            data=zin.read(info.filename)
            if info.filename in bypage:
                doc=xml(data)
                count_here=0
                for node in doc.iter(IMG):
                    c=candidate(zin,info.filename,node,container_class)
                    if not c:continue
                    node.set('style',amended(node.get('style')))
                    count_here+=1
                if count_here != len(bypage[info.filename]):raise ValueError('Candidate changed while processing: '+info.filename)
                dtd=doc.getroottree().docinfo.doctype
                data=etree.tostring(doc,encoding='UTF-8',xml_declaration=True,doctype=dtd or None)
                changed.append(info.filename);count+=count_here
            zout.writestr(info,data)
    result=verify(src,dst,container_class)
    if result['errors'] or result['modified_images']!=count:
        dst.unlink(missing_ok=True)
        raise ValueError('Post-repair verification failed: '+repr(result))
    return {'changed_pages':len(changed),'modified_images':count,'modified_paths':changed,'verification':result}

def verify(before,after,container_class='fengexian'):
    errors=[];changed=[];count=0
    with ZipFile(before) as a,ZipFile(after) as b:
        if b.testzip() is not None:errors.append('Output CRC failed')
        if a.namelist()!=b.namelist():errors.append('EPUB entry order/names differ')
        try:
            if b.infolist()[0].filename!='mimetype' or b.infolist()[0].compress_type!=0:
                errors.append('Uncompressed first mimetype entry requirement violated')
            if b.read('mimetype')!=b'application/epub+zip':errors.append('Invalid mimetype')
            if opf_spine(a)!=opf_spine(b):errors.append('Spine changed')
        except Exception as e:errors.append('EPUB structure: '+str(e))
        for name in a.namelist():
            if name not in b.namelist():continue
            x,y=a.read(name),b.read(name)
            if x==y:continue
            changed.append(name)
            if not name.endswith(('.xhtml','.html','.htm')):
                errors.append('Non-XHTML resource modified: '+name);continue
            try:
                old=xml(x);new=xml(y)
                oo=list(old.iter(IMG));nn=list(new.iter(IMG))
                if len(oo)!=len(nn):errors.append('Image count changed: '+name);continue
                local=0
                for u,v in zip(oo,nn):
                    if u.attrib==v.attrib:continue
                    if not _is_wrapped(u,container_class) or not _is_wrapped(v,container_class):
                        errors.append('Unrelated image changed: '+name);continue
                    expected=candidate(a,name,u,container_class)
                    if not expected or set(u.attrib)^set(v.attrib):
                        errors.append('Unexpected ornament alteration: '+name);continue
                    original=u.get('style')
                    if v.get('style') != amended(original):
                        errors.append('Geometry repair mismatch: '+name);continue
                    v.set('style',original)
                    local+=1
                if etree.tostring(old,method='c14n')!=etree.tostring(new,method='c14n'):
                    errors.append('Unrelated XHTML markup/content changed: '+name)
                count+=local
            except Exception as e:errors.append('Invalid XHTML '+name+': '+str(e))
    return {'modified_pages':len(changed),'modified_images':count,'changed_paths':changed,'errors':errors}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    for cmd in ('scan','fix','verify'):
        z=sub.add_parser(cmd)
        z.add_argument('input')
        if cmd in ('fix','verify'):z.add_argument('output')
        z.add_argument('--container-class',default='fengexian',help='Confirmed chapter-end ornament container class')
        if cmd in ('scan','fix'):z.add_argument('--page',action='append',help='Optional XHTML page glob; repeatable')
    args=p.parse_args()
    try:
        if args.command=='scan':res=scan(args.input,args.container_class,args.page)
        elif args.command=='fix':res=fix(args.input,args.output,args.container_class,args.page)
        else:res=verify(args.input,args.output,args.container_class)
        print(json.dumps(res,ensure_ascii=False,indent=2))
        if res.get('errors'):return 1
    except Exception as e:
        print('ERROR:',e,file=sys.stderr);return 2
    return 0
if __name__=='__main__':raise SystemExit(main())
