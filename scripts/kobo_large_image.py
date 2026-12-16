#!/usr/bin/env python3
"""v1.7: Audit oversized raster images and safely optimize explicitly selected JPEGs.

Usage:
  python scripts/kobo_large_image.py scan "book.kepub.epub"
  python scripts/kobo_large_image.py fix "before.kepub.epub" "after.kepub.epub" \
      --image OEBPS/fm.jpg --image OEBPS/tsy.jpg --image OEBPS/txd.jpg \
      --cover-page OEBPS/cover.xhtml --max-width 1280 --max-height 1707
  python scripts/kobo_large_image.py verify "before.kepub.epub" "after.kepub.epub" \
      --image OEBPS/fm.jpg --image OEBPS/tsy.jpg --image OEBPS/txd.jpg \
      --cover-page OEBPS/cover.xhtml

Risk thresholds are *heuristics*, NOT a Kobo hardware limit or proof of blank pages.
The tool does not convert EPUB to KEPUB, and cannot simulate Kobo firmware rendering.
"""
from __future__ import annotations
import argparse
import io
import json
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, ZIP_STORED

from PIL import Image
from lxml import etree as ET

XHTML='http://www.w3.org/1999/xhtml'
SVG='http://www.w3.org/2000/svg'
XLINK='http://www.w3.org/1999/xlink'
OPF='http://www.idpf.org/2007/opf'
C='urn:oasis:names:tc:opendocument:xmlns:container'
IMG_EXT={'.jpg','.jpeg','.png','.webp','.tif','.tiff','.gif','.bmp'}
CSS='''/* v1.7: page-local Kobo raster cover, no inherited percent-height SVG */
html,body { margin:0 !important; padding:0 !important; }
body.kobo-safe-cover { margin:0 !important; padding:0 !important; text-align:center !important; text-indent:0 !important; }
body.kobo-safe-cover .kobo-safe-cover-frame { display:block; margin:0 auto !important; padding:0 !important; text-align:center; line-height:0; page-break-inside:avoid; break-inside:avoid; }
body.kobo-safe-cover img.kobo-safe-cover-image { display:block; width:auto !important; height:auto !important; max-width:90% !important; max-height:86vh !important; margin:0 auto !important; padding:0 !important; object-fit:contain; page-break-inside:avoid; break-inside:avoid; }
'''

def parse(data):
    parser=ET.XMLParser(resolve_entities=False,load_dtd=False,no_network=True,remove_blank_text=False,huge_tree=False)
    return ET.fromstring(data,parser)

def resolve(base,href):
    p=urlsplit(href)
    if p.scheme or p.netloc or not p.path:return None
    path=posixpath.normpath(posixpath.join(posixpath.dirname(base),unquote(p.path)))
    if path=='..' or path.startswith('../') or path.startswith('/'):
        return None
    return path

def spine(z):
    cont=parse(z.read('META-INF/container.xml'))
    roots=cont.findall('.//{%s}rootfile'%C)
    if not roots:raise ValueError('No EPUB rootfile')
    opf=roots[0].get('full-path')
    root=parse(z.read(opf))
    manifest={item.get('id'):item.get('href') for item in root.findall('.//{%s}manifest/{%s}item'%(OPF,OPF))}
    pages=[]
    for ref in root.findall('.//{%s}spine/{%s}itemref'%(OPF,OPF)):
        name=resolve(opf,manifest.get(ref.get('idref'),'') )
        if name:pages.append(name)
    return pages

def page_links(z,page):
    root=parse(z.read(page))
    links=[]
    for el in root.iter():
        if el.tag in ('{%s}img'%XHTML,'{%s}image'%SVG):
            href=el.get('src') if el.tag=='{%s}img'%XHTML else (el.get('{%s}href'%XLINK) or el.get('href'))
            if href:
                dst=resolve(page,href)
                if dst:links.append(dst)
    return links

def image_metadata(z,name):
    try:
        with z.open(name) as fh, Image.open(fh) as im:
            width,height=im.size
            mode=im.mode
            fmt=im.format
            orientation=im.getexif().get(274,1)
        return {'width':width,'height':height,'megapixels':round(width*height/1e6,3),
                'format':fmt,'mode':mode,'orientation':orientation}
    except Exception as ex:
        return {'error':type(ex).__name__+': '+str(ex)}

def is_risky(meta,mp=12.0,edge=4000):
    return ('width' in meta and (meta['width']*meta['height']>=mp*1e6
                               or max(meta['width'],meta['height'])>=edge))

def cover_candidate(z,page,allowed_images=None):
    """Accept ONLY a pure one-raster SVG embedded in an otherwise empty XHTML body."""
    try:
        doc=parse(z.read(page))
        body=doc.find('{%s}body'%XHTML)
        if body is None or len(body)!=1 or (body.text or '').strip():return None
        wrap=body[0]
        if (wrap.tail or '').strip():return None
        if wrap.tag=='{%s}div'%XHTML:
            if len(wrap)!=1 or (wrap.text or '').strip() or (wrap[0].tail or '').strip():return None
            svg=wrap[0]
        elif wrap.tag=='{%s}svg'%SVG:
            svg=wrap
        else:return None
        if svg.tag!='{%s}svg'%SVG or len(svg)!=1 or (svg.text or '').strip():return None
        raster=svg[0]
        if raster.tag!='{%s}image'%SVG or (raster.tail or '').strip():return None
        if any(e.get('transform') or e.get('filter') or e.get('clip-path') or e.get('mask') for e in [wrap,svg,raster]):return None
        if any((raster.get(a) or '0') not in ('0','0.0','0px','0.0px') for a in ('x','y')):return None
        href=raster.get('{%s}href'%XLINK) or raster.get('href')
        if not href:return None
        img=resolve(page,href)
        if not img or img not in z.namelist():return None
        if allowed_images is not None and img not in allowed_images:return None
        vb=svg.get('viewBox','').replace(',',' ').split()
        if len(vb)!=4:return None
        vx,vy,vw,vh=map(float,vb)
        if any(not (float('-inf') < k < float('inf')) for k in (vx,vy,vw,vh)):return None
        if abs(vx)>0.01 or abs(vy)>0.01 or vw<=0 or vh<=0:return None
        with z.open(img) as stream,Image.open(stream) as bitmap:
            iw,ih=bitmap.size
        if abs((vw/vh)/(iw/ih)-1)>0.015:return None
        aw,ah=raster.get('width'),raster.get('height')
        if aw is not None and ah is not None:
            try:
                if abs((float(aw)/float(ah))/(iw/ih)-1)>0.015:return None
            except ValueError:return None
        return {'page':page,'image':img,'svg_width':svg.get('width'),'svg_height':svg.get('height'),
                'percent_height':bool(re.search(r'%$',svg.get('height','').strip()))}
    except Exception:
        return None

def scan(src,mp=12.0,edge=4000):
    result={'file':str(src),'heuristic_thresholds':{'megapixels':mp,'long_edge_px':edge},
            'warnings':[],'images_scanned':0,'risk_images':[], 'front_spine_pages':[],
            'risky_svg_wrappers':[], 'status':'OK',
            'note':'Risk flag is not proof of Kobo blank rendering; real device validation required'}
    with ZipFile(src) as z:
        if z.testzip() is not None:raise ValueError('Invalid ZIP CRC')
        pages=spine(z)
        links={};page_index={p:i+1 for i,p in enumerate(pages)}
        for p in pages:
            if p not in z.namelist():result['warnings'].append('Missing spine page: '+p);continue
            try:
                for name in page_links(z,p):links.setdefault(name,[]).append(p)
            except Exception as e:result['warnings'].append('Cannot parse '+p+': '+str(e))
        for p in pages[:12]:
            if p not in z.namelist():continue
            try:
                seen=page_links(z,p)
            except Exception:seen=[]
            result['front_spine_pages'].append({'spine_position':page_index[p],'page':p,'images':seen})
        for name in z.namelist():
            if posixpath.splitext(name.lower())[1] not in IMG_EXT:continue
            result['images_scanned']+=1
            meta=image_metadata(z,name)
            if 'error' in meta:
                result['warnings'].append('Cannot inspect '+name+': '+meta['error']);continue
            if is_risky(meta,mp,edge):
                uses=links.get(name,[])
                result['risk_images'].append({'image':name,**meta,'spine_positions':[page_index[p] for p in uses],
                                              'referenced_by':uses,
                                              'safe_automatic_change':False})
        for p in pages:
            if p not in z.namelist():continue
            candidate=cover_candidate(z,p)
            if candidate and candidate['percent_height']:
                candidate['spine_position']=page_index[p]
                result['risky_svg_wrappers'].append(candidate)
    result['risk_images'].sort(key=lambda e:(min(e['spine_positions'] or [999999]),e['image']))
    result['status']='REVIEW_REQUIRED' if result['risk_images'] or result['risky_svg_wrappers'] else 'OK'
    return result

def patch_wrapper(raw,page):
    root=parse(raw)
    body=root.find('{%s}body'%XHTML)
    head=root.find('{%s}head'%XHTML)
    if head is None or body is None:raise ValueError('Missing XHTML head/body: '+page)
    # Called only after cover_candidate safety check.
    wrap=body[0];svg=wrap if wrap.tag=='{%s}svg'%SVG else wrap[0]
    raster=svg[0]
    href=raster.get('{%s}href'%XLINK) or raster.get('href')
    for child in list(body):body.remove(child)
    body.set('class',' '.join(filter(None,[body.get('class'), 'kobo-safe-cover'])))
    frame=ET.SubElement(body,'{%s}div'%XHTML,{'class':'kobo-safe-cover-frame'})
    ET.SubElement(frame,'{%s}img'%XHTML,{'class':'kobo-safe-cover-image','src':href,'alt':'封面'})
    style=ET.SubElement(head,'{%s}style'%XHTML,{'type':'text/css'});style.text=CSS
    # lxml preserves XHTML 1.1 DOCTYPE as an explicit declaration.
    dtd=ET.ElementTree(parse(raw)).docinfo.doctype
    return ET.tostring(root,encoding='utf-8',xml_declaration=True,doctype=dtd)

def transformed_image(raw,bounds=(1280,1707)):
    with Image.open(io.BytesIO(raw)) as image:
        if image.format!='JPEG' or image.mode!='RGB':
            raise ValueError('Only RGB JPEG raster can be safely optimized automatically')
        orientation=image.getexif().get(274,1)
        if orientation!=1:raise ValueError('Non-normal EXIF orientation requires manual review')
        size=image.size
        if size[0]<=bounds[0] and size[1]<=bounds[1]:
            raise ValueError('Image already within target dimensions')
        # Preserve ratio: thumbnail mutates only a copied PIL image.
        corrected=image.copy()
        corrected.thumbnail(bounds,Image.Resampling.LANCZOS)
        out=io.BytesIO();options={'format':'JPEG','quality':94,'subsampling':0,'optimize':True,'progressive':False}
        icc=image.info.get('icc_profile')
        if icc:options['icc_profile']=icc
        exif=image.getexif()
        if exif:
            # stale dimensions must not be emitted
            for tag in (256,257,40962,40963):
                if tag in exif:del exif[tag]
            options['exif']=exif.tobytes()
        corrected.save(out,**options)
        new=out.getvalue()
        with Image.open(io.BytesIO(new)) as check:
            check.load()
            if check.size!=corrected.size or check.mode!='RGB':raise ValueError('JPEG validation failed')
        return new,{'original_size':size,'optimized_size':corrected.size,
                    'original_bytes':len(raw),'optimized_bytes':len(new),
                    'jpeg_quality':94,'aspect_relative_error':abs((corrected.width/corrected.height)/(size[0]/size[1])-1)}

def _preconditions(src,dst):
    a,b=Path(src),Path(dst)
    if a.resolve()==b.resolve():raise ValueError('Refusing to overwrite original file')
    if not a.is_file():raise FileNotFoundError(a)
    if b.exists():raise FileExistsError('Output already exists: '+str(b))
    return a,b

def _validate_selection(z,images,cover_page,mp,edge):
    if not images and not cover_page:raise ValueError('Select at least one --image or --cover-page')
    if len(set(images))!=len(images):raise ValueError('Duplicate --image')
    names=set(z.namelist())
    for i in images:
        if i not in names:raise ValueError('Selected image not in EPUB: '+i)
        m=image_metadata(z,i)
        if not is_risky(m,mp,edge):raise ValueError('Image does not cross high-resolution audit threshold: '+i)
        if m['format']!='JPEG' or m['mode']!='RGB' or m['orientation']!=1:
            raise ValueError('Requires manual image review: '+i)
    cand=None
    if cover_page:
        if cover_page not in names:raise ValueError('Page not in EPUB: '+cover_page)
        pages=spine(z)
        if cover_page not in pages:raise ValueError('Cover page is not in the spine')
        if pages.index(cover_page)>1:raise ValueError('Wrapper replacement restricted to first two spine pages')
        cand=cover_candidate(z,cover_page,allowed_images=None)
        if not cand:raise ValueError('Not a safe pure-image SVG wrapper: '+cover_page)
        if not cand['percent_height']:raise ValueError('SVG wrapper has no percent-height problem')
        # The percent-height SVG problem is independent of bitmap resolution.
        # A safe cover wrapper can be fixed without changing its image bytes.
    return cand

def fix(src,dst,images,cover_page=None,max_width=1280,max_height=1707,mp=12,edge=4000):
    src,dst=_preconditions(src,dst)
    if max_width<480 or max_height<640:raise ValueError('Target size too small; refusing lossy downsampling')
    change={};details={}
    try:
        with ZipFile(src) as zi:
            if zi.infolist()[0].filename!='mimetype' or zi.getinfo('mimetype').compress_type!=ZIP_STORED:
                raise ValueError('EPUB mimetype must be first and uncompressed')
            if zi.read('mimetype')!=b'application/epub+zip':raise ValueError('Not an EPUB')
            if zi.testzip() is not None:raise ValueError('Invalid ZIP CRC')
            _validate_selection(zi,images,cover_page,mp,edge)
            for name in images:
                change[name],details[name]=transformed_image(zi.read(name),(max_width,max_height))
            if cover_page:
                change[cover_page]=patch_wrapper(zi.read(cover_page),cover_page)
            with ZipFile(dst,'w') as zo:
                for info in zi.infolist():
                    zo.writestr(info,change.get(info.filename,zi.read(info.filename)))
        check=verify(src,dst,images,cover_page)
        if check['errors']:raise ValueError('Post-fix verification failed: '+str(check['errors']))
        return {'selected_images':images,'cover_wrapper_page':cover_page,'optimized_images':details,
                'changed_files':check['changed_files'], 'verification':check,
                'kobo_device_rendering':'NOT VERIFIED'}
    except Exception:
        if dst.exists():dst.unlink()
        raise

def verify(src,dst,images,cover_page=None):
    expected=set(images)|({cover_page} if cover_page else set());errors=[];changed=[]
    with ZipFile(src) as za,ZipFile(dst) as zb:
        if zb.testzip() is not None:errors.append('Invalid ZIP CRC')
        if za.namelist()!=zb.namelist():errors.append('ZIP names or order changed')
        if zb.infolist()[0].filename!='mimetype' or zb.getinfo('mimetype').compress_type!=ZIP_STORED:
            errors.append('mimetype not first/uncompressed')
        try:
            if spine(za)!=spine(zb):errors.append('Spine order changed')
        except Exception as ex:errors.append('Cannot compare spine: '+str(ex))
        for name in za.namelist():
            if name not in zb.namelist():continue
            old,new=za.read(name),zb.read(name)
            if old==new:continue
            changed.append(name)
            if name not in expected:errors.append('Unexpected change: '+name)
            if name in images:
                try:
                    om=image_metadata(za,name);nm=image_metadata(zb,name)
                    if nm['format']!='JPEG':errors.append('Format changed: '+name)
                    if nm['width']>om['width'] or nm['height']>om['height']:
                        errors.append('Optimized image got larger: '+name)
                    if abs((nm['width']/nm['height'])/(om['width']/om['height'])-1)>0.005:
                        errors.append('Image aspect ratio changed: '+name)
                except Exception as ex:errors.append('Image invalid: '+name+' '+str(ex))
            if name==cover_page:
                try:
                    oldroot,newroot=parse(old),parse(new)
                    ob,nb=oldroot.find('{%s}body'%XHTML),newroot.find('{%s}body'%XHTML)
                    if ''.join(ob.itertext()).strip()!=''.join(nb.itertext()).strip():
                        errors.append('Cover visible text changed')
                    if newroot.find('.//{%s}svg'%SVG) is not None:
                        errors.append('Cover SVG still present')
                    links=page_links(zb,name)
                    oldlinks=page_links(za,name)
                    if len(links)!=1 or links!=oldlinks:errors.append('Cover link changed')
                except Exception as ex:errors.append('Cover XHTML invalid: '+str(ex))
        for name in expected:
            if name not in changed:errors.append('Requested resource not changed: '+name)
    return {'changed_files':sorted(changed),'expected_changes':sorted(expected),
            'all_unselected_epub_resources_unchanged':not any(n not in expected for n in changed),
            'errors':errors,'kobo_device_rendering':'NOT VERIFIED'}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    s=sub.add_parser('scan');s.add_argument('epub')
    s.add_argument('--megapixels',type=float,default=12);s.add_argument('--edge',type=int,default=4000)
    f=sub.add_parser('fix');f.add_argument('epub');f.add_argument('output')
    f.add_argument('--image',action='append',default=[]);f.add_argument('--cover-page')
    f.add_argument('--max-width',type=int,default=1280);f.add_argument('--max-height',type=int,default=1707)
    f.add_argument('--megapixels',type=float,default=12);f.add_argument('--edge',type=int,default=4000)
    v=sub.add_parser('verify');v.add_argument('original');v.add_argument('repaired')
    v.add_argument('--image',action='append',default=[]);v.add_argument('--cover-page')
    args=parser.parse_args()
    try:
        if args.command=='scan':result=scan(args.epub,args.megapixels,args.edge)
        elif args.command=='fix':result=fix(args.epub,args.output,args.image,args.cover_page,args.max_width,args.max_height,args.megapixels,args.edge)
        else:result=verify(args.original,args.repaired,args.image,args.cover_page)
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return 1 if args.command=='verify' and result['errors'] else 0
    except Exception as e:
        print('ERROR: '+str(e),file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
