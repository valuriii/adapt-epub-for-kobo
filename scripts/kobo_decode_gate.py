#!/usr/bin/env python3
"""v1.9 mandatory raster decode-risk gate; preserves the source archive.
Run after MIME/path repair and again after KEPUB conversion. Thresholds are
conservative policy, not measured firmware limits. No device-rendering claims.
"""
import argparse
import os
import tempfile
import io
import json
import posixpath
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED
from PIL import Image
import tinycss2
from kobo_large_image import (parse, resolve, spine, image_metadata, is_risky,
                              transformed_image, IMG_EXT, OPF, C)

MP, EDGE = 12, 4000
# Same portrait size as the successful file-level v1.8 incident repair;
# transpose bounds for landscape artwork, never upscale.

def css_urls(tokens):
    for t in tokens:
        kind = t.type
        if kind == 'error':
            # A stray closing brace does not hide any url tokens. Other
            # tokenizer errors may conceal a resource and block delivery.
            if getattr(t,'message','') == 'Unmatched }':
                continue
            raise ValueError('CSS token parse error: '+getattr(t,'message',''))
        if kind == 'url':
            yield t.value
        elif kind == 'function' and t.lower_name == 'url':
            parts = [p for p in t.arguments if p.type not in ('whitespace','comment')]
            if len(parts) != 1 or parts[0].type != 'string':
                raise ValueError('Unsupported CSS url()')
            yield parts[0].value
        else:
            if kind == 'at-keyword' and t.lower_value == 'import':
                pass # all CSS archive members are inspected, including imports
            for field in ('content','arguments'):
                child = getattr(t, field, None)
                if child is not None:
                    yield from css_urls(child)

def inspect(src):
    report = {'file':str(src),'thresholds':{'megapixels':MP,'edge_px':EDGE},
              'images_scanned':0,'risk_images':[],'warnings':[], 'status':'PASS',
              'device_validation':'NOT VERIFIED'}
    with ZipFile(src) as z:
        names = z.namelist()
        if len(names)!=len(set(names)) or z.testzip() is not None:
            raise ValueError('Duplicate archive names or bad CRC')
        pages = spine(z)
        positions = {p:i+1 for i,p in enumerate(pages)}
        cont = parse(z.read('META-INF/container.xml'))
        opf = cont.find('.//{%s}rootfile'%C).get('full-path')
        root = parse(z.read(opf))
        manifest = root.findall('.//{%s}manifest/{%s}item'%(OPF,OPF))
        raster = {n for n in names if posixpath.splitext(n.lower())[1] in IMG_EXT}
        raster_mime = {}
        refs = {}
        def add(base, url):
            if not url: return
            if url.lstrip().lower().startswith('data:image/'):
                report['warnings'].append('Embedded data image requires manual review: '+base)
                return
            dst = resolve(base,url)
            if dst in raster:
                refs.setdefault(dst,set()).add(base)
        # Actual cover can be decoded by the library even without a spine page.
        coverids={m.get('content') for m in root.findall('.//{%s}meta'%OPF) if m.get('name')=='cover'}
        for item in manifest:
            typ=item.get('media-type',''); dst=resolve(opf,item.get('href',''))
            if typ.startswith('image/') and typ!='image/svg+xml' and dst:
                raster.add(dst); raster_mime[dst]=typ
        for item in manifest:
            if item.get('id') in coverids or 'cover-image' in item.get('properties','').split():
                add(opf,item.get('href'))
        for p in pages:
            if p not in names: report['warnings'].append('Missing spine page: '+p)
            if p in raster: refs.setdefault(p,set()).add(p)
        # Conservative: inspect all text documents and stylesheets, including
        # non-spine documents and unused CSS rules. A CSS reference is a
        # potential use, not proof of a visible image on a particular page.
        for n in names:
            ext=posixpath.splitext(n.lower())[1]
            if ext not in ('.html','.htm','.xhtml','.svg','.css','.ncx','.xml','.opf'): continue
            try:
                if ext=='.css':
                    from tinycss2.bytes import decode_stylesheet_bytes
                    css,_=decode_stylesheet_bytes(z.read(n))
                    for u in css_urls(tinycss2.parse_component_value_list(css)): add(n,u)
                    continue
                doc=parse(z.read(n))
                for el in doc.iter():
                    if not isinstance(el.tag,str): continue
                    tag=el.tag.rsplit('}',1)[-1].lower()
                    if el.get('{http://www.w3.org/XML/1998/namespace}base') or tag=='base':
                        report['warnings'].append('Base URI requires manual review: '+n)
                    for key,value in el.attrib.items():
                        key=key.rsplit('}',1)[-1].lower()
                        # Manifest entries alone are not evidence of actual use.
                        if tag=='item' and ext=='.opf': continue
                        if key in ('src','href','poster','data','background'): add(n,value)
                        elif key=='style':
                            for u in css_urls(tinycss2.parse_component_value_list(value)): add(n,u)
                        elif key=='srcset':
                            report['warnings'].append('srcset requires manual review: '+n)
                    if tag=='style':
                        for u in css_urls(tinycss2.parse_component_value_list(''.join(el.itertext()))): add(n,u)
                    if tag=='script' and ext in ('.xhtml','.html','.htm','.svg'):
                        report['warnings'].append('Dynamic references require manual review: '+n)
            except Exception as ex:
                report['warnings'].append('Cannot inspect '+n+': '+str(ex))
        for n in sorted(raster):
            report['images_scanned']+=1
            m=image_metadata(z,n)
            if 'error' in m:
                report['warnings'].append('Cannot inspect image '+n+': '+m['error']);continue
            if not is_risky(m,MP,EDGE): continue
            sources=sorted(refs.get(n,[]))
            # Risky PNGs and complex formats are deliberately not converted
            # blindly: transparency, text readability and animation can matter.
            try:
                with z.open(n) as fh, Image.open(fh) as im:
                    animated=getattr(im,'n_frames',1)>1
            except Exception:
                animated=True
            mime=raster_mime.get(n)
            jpeg_ok=(m['format']=='JPEG' and m['mode']=='RGB' and m['orientation']==1
                     and not animated and (mime is None or mime=='image/jpeg')
                     and posixpath.splitext(n.lower())[1] in ('.jpg','.jpeg'))
            action=('AUTO_JPEG' if jpeg_ok else 'MANUAL_REQUIRED') if sources else 'NO_STATIC_REFERENCE_FOUND'
            report['risk_images'].append({'image':n,**m,'estimated_rgba_mib':round(m['width']*m['height']*4/2**20,2),
                'references':sources,'spine_positions':sorted({positions[p] for p in sources if p in positions}),
                'action':action})
        report['warnings']=sorted(set(report['warnings']))
        if report['warnings'] or any(r['action']!='NO_STATIC_REFERENCE_FOUND' for r in report['risk_images']):
            report['status']='BLOCKED'
    return report

def _repair_rasters(src,dst):
    src,dst=Path(src),Path(dst)
    if src.resolve()==dst.resolve() or dst.exists(): raise ValueError('Refusing to overwrite input/existing output')
    before=inspect(src)
    if before['warnings'] or any(r['action']=='MANUAL_REQUIRED' for r in before['risk_images']):
        return {'status':'BLOCKED','before':before,'output':None,'reason':'Resolve manual candidates / inspection warnings before delivery'}
    selected={r['image']:r for r in before['risk_images'] if r['action']=='AUTO_JPEG'}
    changes={};details={};created=False
    try:
        with ZipFile(src) as zi:
            if zi.infolist()[0].filename!='mimetype' or zi.getinfo('mimetype').compress_type!=ZIP_STORED or zi.read('mimetype')!=b'application/epub+zip':
                raise ValueError('Invalid EPUB mimetype')
            for name,r in selected.items():
                bounds=(1280,1707) if r['width']<=r['height'] else (1707,1280)
                changes[name],details[name]=transformed_image(zi.read(name),bounds)
                ow,oh=details[name]['original_size'];nw,nh=details[name]['optimized_size']
                if nw>ow or nh>oh or (nw,nh)==(ow,oh) or details[name]['aspect_relative_error']>0.005:
                    raise ValueError('Unexpected resize: '+name)
                details[name]['rgba_mib_before']=round(ow*oh*4/2**20,2)
                details[name]['rgba_mib_after']=round(nw*nh*4/2**20,2)
            # Exclusive creation; do not remove an existing unrelated output.
            with dst.open('xb') as out:
                created=True
                with ZipFile(out,'w') as zo:
                    for info in zi.infolist():
                        zo.writestr(info,changes.get(info.filename,zi.read(info.filename)))
        with ZipFile(src) as za, ZipFile(dst) as zb:
            if za.namelist()!=zb.namelist() or zb.testzip() is not None or spine(za)!=spine(zb):
                raise ValueError('Archive/spine verification failed')
            actual={n for n in za.namelist() if za.read(n)!=zb.read(n)}
            if actual!=set(selected): raise ValueError('Unexpected changed files')
        after=inspect(dst)
        if after['status']!='PASS': raise ValueError('Decode risk still open after repair')
        return {'status':'PASS','output':str(dst),'before':before,'after':after,'optimized_images':details,
                'changed_files':sorted(actual),'device_validation':'NOT VERIFIED'}
    except Exception:
        if created and dst.exists(): dst.unlink()
        raise


def repair(src,dst):
    """Repair extractable CSS data URLs before applying unchanged decode policy."""
    src,dst=Path(src),Path(dst)
    if src.resolve()==dst.resolve() or dst.exists():
        raise ValueError('Refusing to overwrite input/existing output')
    before=inspect(src)
    needs_css=any(w.startswith('Embedded data image requires manual review: ') and
                  w.lower().endswith('.css') for w in before['warnings'])
    if not needs_css:
        return _repair_rasters(src,dst)
    from kobo_embedded_css import externalize
    from kobo_image_format_gate import sha_file
    src_hash=sha_file(src)
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.kobo-decode-',dir=dst.parent) as d:
        ext=Path(d)/'extracted.epub'
        e=externalize(src,ext)
        if e['status']!='PASS':
            return {'status':'BLOCKED','before':before,'output':None,'embedded_css':e,
                    'reason':'CSS extraction failed; review exact errors'}
        temp=Path(d)/'decode-repaired.epub'
        r=_repair_rasters(ext,temp)
        if r['status']!='PASS':
            return {'status':'BLOCKED','before':before,'output':None,'embedded_css':e,
                    'remaining':r,'reason':'Other decode risks still need repair'}
        if sha_file(src)!=src_hash or inspect(temp)['status']!='PASS':
            raise ValueError('Source changed or final decode re-scan failed')
        os.link(temp,dst)
        with ZipFile(src) as a,ZipFile(dst) as b:
            changed=sorted(n for n in a.namelist() if a.read(n)!=b.read(n))
            added=sorted(set(b.namelist())-set(a.namelist()))
        e.pop('output',None) # intermediate temporary output has been cleaned
        r.update(before=before,after=inspect(dst),output=str(dst),
                 embedded_css=e,changed_files=changed,added_files=added)
        return r

def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('scan').add_argument('epub')
    f=sub.add_parser('fix');f.add_argument('epub');f.add_argument('output')
    a=p.parse_args()
    try:
        r=inspect(a.epub) if a.command=='scan' else repair(a.epub,a.output)
        print(json.dumps(r,ensure_ascii=False,indent=2))
        return 0 if r['status']=='PASS' else 1
    except Exception as ex:
        print('ERROR: '+str(ex),file=sys.stderr);return 2
if __name__=='__main__': sys.exit(main())
