#!/usr/bin/env python3
"""v1.10: audit internal white bands on normalized, pure raster insert pages.
Scan is advisory for artistic intent; fix requires an explicitly reviewed page.
Only exact-white outer bands are removed; source raster remains in EPUB.
"""
import argparse, io, json, posixpath, re
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from PIL import Image, ImageChops
from lxml import etree as ET
from kobo_large_image import parse, resolve, spine, XHTML, OPF, C

NS=lambda t:'{%s}%s'%(XHTML,t)
CLASSES={'kobo-portrait-image','kobo-safe-cover-image','kobo-single-art-image'}

def white_bounds(im):
    if im.mode!='RGB' or getattr(im,'n_frames',1)!=1 or im.getexif().get(274,1)!=1:
        return None
    return ImageChops.difference(im, Image.new('RGB',im.size,'white')).getbbox()

def measure(im,pad=24):
    box=white_bounds(im)
    if not box:return None
    w,h=im.size; l,t,r,b=box
    xblank=(w-r+l)/w; yblank=(h-b+t)/h
    crop=(max(0,l-pad) if xblank>=.20 else 0,max(0,t-pad) if yblank>=.20 else 0,
          min(w,r+pad) if xblank>=.20 else w,min(h,b+pad) if yblank>=.20 else h)
    return {'size':[w,h],'content_bbox':list(box),'blank_x':round(xblank,5),'blank_y':round(yblank,5),
            'crop':list(crop),'candidate':crop!=(0,0,w,h)}

def candidate(z,page):
    doc=parse(z.read(page)); body=doc.find(NS('body'))
    if body is None:return None
    imgs=body.findall('.//'+NS('img'))
    if len(imgs)!=1:return None
    img=imgs[0]
    if not (set(img.get('class','').split())&CLASSES or any('kobo-single-art' in e.get('class','').split() for e in img.iterancestors())):return None
    # Whitelist simple containers and empty headings; no mixed text or media.
    for el in body.iter():
        if not isinstance(el.tag,str):continue
        if el.tag not in {NS(t) for t in ('body','div','p','span','h1','h2','h3','h4','h5','h6','img')}:return None
        if (el.text or '').strip() or (el is not body and (el.tail or '').strip()):return None
    dst=resolve(page,img.get('src',''))
    if not dst or dst not in z.namelist():return None
    with Image.open(io.BytesIO(z.read(dst))) as im:
        record=measure(im)
    if record is None:return None
    return {'page':page,'image':dst,**record}

def scan(src):
    records=[]; warnings=[]
    with ZipFile(src) as z:
        for i,page in enumerate(spine(z),1):
            try:
                rec=candidate(z,page)
                if rec:records.append({'spine_position':i,**rec})
            except Exception as ex:warnings.append({'page':page,'reason':str(ex)})
    return {'records':records,'review_required':[r for r in records if r['candidate']], 'warnings':warnings,
            'scope':'normalized single raster pages only; manual review required for other full-page/background/SVG forms'}

def fix(src,dst,page):
    src,dst=Path(src),Path(dst)
    if src.resolve()==dst.resolve() or dst.exists():raise ValueError('Refusing overwrite')
    with ZipFile(src) as z:
        if page not in spine(z):raise ValueError('Not a reading page')
        r=candidate(z,page)
        if not r or not r['candidate']:raise ValueError('No safe white-band crop candidate')
        # Exact-white bounding box contains every non-white decoded pixel.
        with Image.open(io.BytesIO(z.read(r['image']))) as im:
            cropped=im.crop(tuple(r['crop'])); out=io.BytesIO()
            kw={'icc_profile':im.info['icc_profile']} if im.info.get('icc_profile') else {}
            cropped.save(out,format='PNG',**kw); newdata=out.getvalue()
            with Image.open(io.BytesIO(newdata)) as check:
                if check.tobytes()!=cropped.tobytes():raise ValueError('Pixel mismatch')
        doc=parse(z.read(page)); img=doc.find('.//'+NS('img'))
        opf=parse(z.read('META-INF/container.xml')).find('.//{%s}rootfile'%C).get('full-path')
        package=parse(z.read(opf)); manifest=package.find('{%s}manifest'%OPF)
        new=posixpath.splitext(r['image'])[0]+'-kobo-content.png'
        if new in z.namelist():raise ValueError('Derivative already exists')
        ids={e.get('id') for e in manifest}; id_= 'kobo-content-1'; n=1
        while id_ in ids:n+=1;id_='kobo-content-'+str(n)
        ET.SubElement(manifest,'{%s}item'%OPF,id=id_,href=posixpath.relpath(new,posixpath.dirname(opf)),**{'media-type':'image/png'})
        img.set('src',posixpath.relpath(new,posixpath.dirname(page)))
        changes={page:ET.tostring(doc,encoding='UTF-8',xml_declaration=True),opf:ET.tostring(package,encoding='UTF-8',xml_declaration=True)}
        with dst.open('xb') as f, ZipFile(f,'w') as zo:
            for info in z.infolist():zo.writestr(info,changes.get(info.filename,z.read(info.filename)))
            zo.writestr(new,newdata,compress_type=ZIP_DEFLATED)
    try:
        with ZipFile(src) as a,ZipFile(dst) as b:
            assert b.testzip() is None and spine(a)==spine(b)
            assert {n for n in a.namelist() if a.read(n)!=b.read(n)}==set(changes)
            assert set(b.namelist())-set(a.namelist())=={new}
            assert candidate(b,page)['candidate']==False
        return {**r,'derivative':new,'new_size':list(cropped.size),'changed_members':sorted(changes),'source_image_preserved':True,'output':str(dst)}
    except Exception:
        dst.unlink();raise

def main():
    p=argparse.ArgumentParser(description=__doc__); s=p.add_subparsers(dest='cmd',required=True)
    s.add_parser('scan').add_argument('epub'); f=s.add_parser('fix'); f.add_argument('epub');f.add_argument('output');f.add_argument('--reviewed-page',required=True)
    a=p.parse_args();print(json.dumps(scan(a.epub) if a.cmd=='scan' else fix(a.epub,a.output,a.reviewed_page),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
