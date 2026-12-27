#!/usr/bin/env python3
"""v2.2 fail-closed, full-archive image encoding / extension / OPF MIME gate.

Pillow is the only dependency for scan. Repair additionally uses the existing
scoped v1.8 path-repair helper (lxml), without loading the CSS/font scanner.
No bitmap is re-encoded by this command; never overwrite an input.
"""
from __future__ import annotations
import argparse, hashlib, html, io, json, os, posixpath, sys, tempfile, warnings
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED

OPF = 'http://www.idpf.org/2007/opf'
CONTAINER = 'urn:oasis:names:tc:opendocument:xmlns:container'
FORMATS = {
    'JPEG': ('image/jpeg', {'.jpg', '.jpeg'}),
    'PNG': ('image/png', {'.png'}),
    'GIF': ('image/gif', {'.gif'}),
    'WEBP': ('image/webp', {'.webp'}),
    'BMP': ('image/bmp', {'.bmp'}),
    'TIFF': ('image/tiff', {'.tif', '.tiff'}),
}
RASTER_EXT = {x for _, exts in FORMATS.values() for x in exts} | {'.avif','.heic','.heif','.ico','.jxl','.jp2','.j2k','.apng'}
IMAGE_EXT = RASTER_EXT | {'.svg'}
def suffix(path): return posixpath.splitext(path)[1].lower()
def sha_file(path):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def resolve(base, href):
    u=urlsplit(href)
    if u.scheme or u.netloc or not u.path or u.path.startswith('/'): return None
    n=posixpath.normpath(posixpath.join(posixpath.dirname(base),unquote(u.path)))
    return None if n=='..' or n.startswith('../') or n.startswith('/') else n
def signature(b):
    return (b.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n',b'GIF87a',b'GIF89a',b'BM',b'II*\0',b'MM\0*',b'\0\0\x01\0'))
            or (b[:4]==b'RIFF' and b[8:12]==b'WEBP')
            or (b[4:8]==b'ftyp' and b[8:12] in {b'avif',b'avis',b'heic',b'heix',b'mif1',b'heif'})
            or b.startswith((b'\x00\x00\x00\x0cjP  \r\n\x87\n',b'\xff\x4f\xff\x51',b'\xff\x0a')))
def xml_root(data):
    # stdlib never resolves external entities; reject DOCTYPE entity declarations.
    if b'<!ENTITY' in data.upper(): raise ValueError('XML entity declaration requires manual review')
    return ET.fromstring(data)
def inspect(path):
    result={'gate':'image-format-v2.2','file':str(path),'sha256':None,'status':'BLOCKED',
            'images_scanned':0,'images':[],'issues':[],'errors':[], 'device_validation':'NOT VERIFIED'}
    def issue(code,n,**kw):result['issues'].append({'code':code,'path':n,**kw})
    try:
        from PIL import Image
        result['sha256']=sha_file(path)
        with ZipFile(path) as z:
            names=z.namelist(); pool=set(names)
            if len(names)!=len(pool):raise ValueError('Duplicate ZIP member names')
            if z.testzip() is not None:raise ValueError('ZIP CRC failure')
            if 'mimetype' not in pool or z.read('mimetype')!=b'application/epub+zip':raise ValueError('Invalid EPUB mimetype')
            container=xml_root(z.read('META-INF/container.xml'))
            roots=container.findall('.//{%s}rootfile'%CONTAINER)
            if not roots:raise ValueError('No OPF rootfile')
            declared={}; ids=set()
            for rootfile in roots:
                opf=rootfile.get('full-path','')
                if opf not in pool:raise ValueError('OPF rootfile missing: '+opf)
                pkg=xml_root(z.read(opf))
                if pkg.tag!='{%s}package'%OPF:raise ValueError('Not an OPF package: '+opf)
                manifest=pkg.find('{%s}manifest'%OPF)
                if manifest is None:raise ValueError('Missing OPF manifest: '+opf)
                for e in manifest.findall('{%s}item'%OPF):
                    href=e.get('href',''); mt=e.get('media-type',''); n=resolve(opf,href); iid=e.get('id')
                    if not iid or (opf,iid) in ids:raise ValueError('Missing or duplicate OPF item id: '+str(iid))
                    ids.add((opf,iid))
                    if n is None:
                        if mt.startswith('image/') or suffix(urlsplit(href).path) in IMAGE_EXT:issue('unresolved_image_manifest_uri',href,opf=opf,declared=mt)
                        continue
                    declared.setdefault(n,[]).append({'opf':opf,'id':iid,'mime':mt})
                # Cover metadata must point to a real manifest entry; actual image type checked below.
                for meta in pkg.findall('.//{%s}meta'%OPF):
                    if meta.get('name')=='cover' and (opf,meta.get('content')) not in ids:issue('unresolved_cover_id',opf,cover_id=meta.get('content'))
            candidates={n for n,entries in declared.items() if suffix(n) in IMAGE_EXT or any(e['mime'].startswith('image/') for e in entries)}
            # Do not trust the manifest or filename alone: sniff every archive member.
            for n in names:
                if n.endswith('/'):continue
                with z.open(n) as f:b=f.read(32)
                if suffix(n) in IMAGE_EXT or signature(b):candidates.add(n)
            for n in sorted(candidates):
                entries=declared.get(n,[])
                if n not in pool:
                    issue('missing_image',n,manifest=entries);continue
                if not entries:issue('unmanifested_image',n)
                b=z.read(n)
                # SVG is validated separately, including raster disguised as SVG.
                is_svg=False
                if not signature(b) and (suffix(n)=='.svg' or any(e['mime']=='image/svg+xml' for e in entries)):
                    try:
                        is_svg=xml_root(b).tag=='{http://www.w3.org/2000/svg}svg'
                    except Exception:pass
                result['images_scanned']+=1
                if is_svg:
                    actual='SVG'; expected='image/svg+xml'; exts={'.svg'}; size=None
                else:
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter('error',Image.DecompressionBombWarning)
                            with Image.open(io.BytesIO(b)) as im:
                                actual=im.format;size=list(im.size);im.verify()
                            with Image.open(io.BytesIO(b)) as im:
                                # Decode every frame rather than trusting the header or verify alone.
                                for frame in range(getattr(im,'n_frames',1)):
                                    im.seek(frame);im.load()
                        if actual not in FORMATS:
                            issue('unsupported_image_format',n,actual=actual,manifest=entries)
                            continue
                        expected,exts=FORMATS[actual]
                    except Exception as exc:
                        issue('image_decode_failed',n,error=str(exc),manifest=entries);continue
                item={'path':n,'format':actual,'expected_mime':expected,'expected_extensions':sorted(exts),
                      'size':size,'sha256':hashlib.sha256(b).hexdigest(),'manifest':entries}
                result['images'].append(item)
                if len(entries)>1:issue('ambiguous_image_manifest',n,manifest=entries)
                if suffix(n) not in exts or any(e['mime']!=expected for e in entries):
                    issue('image_format_mismatch',n,actual=actual,expected_mime=expected,
                          expected_extensions=sorted(exts),manifest=entries)
            if sha_file(path)!=result['sha256']:raise ValueError('Input changed during scan')
        if not result['issues']:result['status']='PASS'
    except Exception as exc:result['errors'].append(f'{type(exc).__name__}: {exc}')
    return result
def repair(source, output):
    source,output=Path(source),Path(output)
    before=inspect(source)
    report={'gate':'image-format-v2.2','status':'BLOCKED','before':before,'output':None,'renames':{},'errors':[]}
    tmp=None
    try:
        if source.resolve()==output.resolve() or output.exists():raise ValueError('Refusing to overwrite source or existing output')
        if before['errors'] or any(x['code']!='image_format_mismatch' for x in before['issues']):
            raise ValueError('Resolve missing, unreadable, ambiguous or unsupported image resources first')
        mismatches=[x for x in before['issues'] if x['code']=='image_format_mismatch']
        if not mismatches:raise ValueError('No image-format mismatches; do not duplicate input')
        if any(x['actual'] not in FORMATS or len(x['manifest'])!=1 for x in mismatches):
            raise ValueError('Only unambiguous raster mismatches can be auto-repaired')
        from kobo_font_image_integrity import rename_raster, opf_data
        with ZipFile(source) as z:
            data={n:z.read(n) for n in z.namelist()}; opf,_=opf_data(z)
        for item in mismatches:
            if item['manifest'][0]['opf']!=opf:raise ValueError('Multiple OPF renditions require manual review')
            n=item['path'];new=rename_raster(data,opf,n)
            assert hashlib.sha256(data[new]).hexdigest()==next(x['sha256'] for x in before['images'] if x['path']==n)
            report['renames'][n]=new
        # Also catch URI-encoded residual names in less-common references such
        # as srcset or script/config strings. OPF IDs deliberately stay intact;
        # the final scan independently checks actual manifest hrefs.
        for old,new in report['renames'].items():
            if old==new:continue
            basename=posixpath.basename(old)
            for n,b in data.items():
                if n==opf or suffix(n) not in {'.opf','.xml','.html','.htm','.xhtml','.svg','.ncx','.css','.js','.json','.smil','.txt'}:continue
                decoded=html.unescape(unquote(b.decode('utf-8',errors='replace')))
                if basename in decoded:raise ValueError('Review residual encoded or uncommon image reference in '+n)
        output.parent.mkdir(parents=True,exist_ok=True)
        fd,temp=tempfile.mkstemp(prefix='.kobo-image-',suffix='.epub',dir=output.parent);os.close(fd);tmp=Path(temp)
        with ZipFile(tmp,'w') as out:
            out.writestr('mimetype',data['mimetype'],compress_type=ZIP_STORED)
            for n,b in data.items():
                if n!='mimetype':out.writestr(n,b,compress_type=ZIP_DEFLATED)
        after=inspect(tmp);report['after']=after
        if after['status']!='PASS':raise ValueError('Post-repair image scan blocked')
        # Check all originals' image bytes, including non-target images.
        after_sha={x['path']:x['sha256'] for x in after['images']}
        for x in before['images']:
            if after_sha.get(report['renames'].get(x['path'],x['path']))!=x['sha256']:raise ValueError('Image bytes changed: '+x['path'])
        if sha_file(source)!=before['sha256']:raise ValueError('Source changed during repair')
        os.link(tmp,output);report['status']='PASS';report['output']=str(output);report['after']['file']=str(output)
        report['scope']='Image-format repair only; output remains a working draft until release gate passes.'
    except Exception as exc:report['errors'].append(f'{type(exc).__name__}: {exc}')
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)
    return report
def main():
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest='cmd',required=True)
    sub.add_parser('scan').add_argument('epub')
    f=sub.add_parser('fix');f.add_argument('epub');f.add_argument('output')
    a=ap.parse_args();r=inspect(a.epub) if a.cmd=='scan' else repair(a.epub,a.output)
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 0 if r['status']=='PASS' else (2 if r.get('errors') else 1)
if __name__=='__main__':raise SystemExit(main())
