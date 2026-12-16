#!/usr/bin/env python3
"""Structural and text-preservation audit for EPUB / KEPUB.

Usage: python scripts/audit_epub.py output.kepub.epub [--compare original.epub]
Returns exit code 1 on errors. Does not assert actual Kobo visual appearance.
Requires lxml. No mutation.
"""
import argparse
import json
import posixpath
import re
from urllib.parse import unquote,urlsplit
from zipfile import ZipFile, ZIP_STORED
from lxml import etree
from pathlib import Path

OPF='http://www.idpf.org/2007/opf'
XHTML='http://www.w3.org/1999/xhtml'
CONTAINER='urn:oasis:names:tc:opendocument:xmlns:container'
XLINK='{http://www.w3.org/1999/xlink}href'
CSS_URL=re.compile(r'url\(\s*[\'\"]?([^\)\'\"]+)[\'\"]?\s*\)',re.I)

def doc(z,path):
    return etree.fromstring(z.read(path), etree.XMLParser(no_network=True,resolve_entities=False,recover=False,huge_tree=True))

def manifest(z):
    c=doc(z,'META-INF/container.xml')
    root=c.find('.//{%s}rootfile'%CONTAINER)
    if root is None: raise ValueError('No OPF rootfile')
    opf=root.get('full-path')
    package=doc(z,opf)
    base=posixpath.dirname(opf)
    files={}
    for item in package.findall('.//{%s}manifest/{%s}item'%(OPF,OPF)):
        h=item.get('href')
        if h:
            files[item.get('id')]=posixpath.normpath(posixpath.join(base,unquote(urlsplit(h).path)))
    spine=[]
    for n in package.findall('.//{%s}spine/{%s}itemref'%(OPF,OPF)):
        spine.append(files.get(n.get('idref')))
    return opf,files,spine

def pathref(source,ref):
    ref=ref.strip()
    if not ref or ref.startswith('#'):return None
    u=urlsplit(ref)
    if u.scheme or u.netloc or not u.path or u.path.startswith('/'):return None
    p=posixpath.normpath(posixpath.join(posixpath.dirname(source),unquote(u.path)))
    return p

def visible_text(z,spine):
    results=[]
    for p in spine:
        root=doc(z,p)
        b=root.find('{%s}body'%XHTML)
        if b is None: results.append('');continue
        # Collect visible textual nodes; CSS and JavaScript are ignored.
        for bad in b.xpath('.//*[local-name()="script" or local-name()="style"]'):
            bad.clear()
        results.append(''.join(b.itertext()).strip())
    return results

def audit(file,compare=None):
    errors=[];warnings=[];stats={}
    with ZipFile(file) as z:
        names=set(z.namelist())
        if z.testzip() is not None:errors.append('ZIP CRC failure')
        if not z.infolist() or z.infolist()[0].filename!='mimetype':warnings.append('mimetype is not first ZIP entry')
        if 'mimetype' not in names or z.read('mimetype')!=b'application/epub+zip':errors.append('Invalid mimetype')
        elif z.getinfo('mimetype').compress_type != ZIP_STORED:errors.append('EPUB mimetype must be uncompressed')
        opf,items,spine=manifest(z)
        stats['manifest_items']=len(items)
        stats['reading_pages']=len(spine)
        for p in items.values():
            if p not in names:errors.append('OPF resource missing: '+str(p))
        for p in spine:
            if not p or p not in names:errors.append('Spine resource missing: '+str(p))
        for p in names:
            if not p.lower().endswith(('.xhtml','.html','.htm','.ncx','.opf','.svg','.css')):continue
            if p.lower().endswith('.css'):
                data=z.read(p).decode('utf8',errors='replace')
                refs=CSS_URL.findall(re.sub(r'/\*.*?\*/','',data,flags=re.S))
            else:
                try: root=doc(z,p)
                except Exception as exc:
                    errors.append('XML malformed '+p+': '+str(exc)[:150]);continue
                refs=[]
                for el in root.iter():
                    for attr in ('href','src','poster',XLINK):
                        if attr in el.attrib:refs.append(el.get(attr))
            for r in refs:
                dest=pathref(p,r)
                if dest and dest not in names:
                    errors.append('Broken reference '+p+' -> '+r)
        if compare:
            with ZipFile(compare) as b:
                _,_,before_spine=manifest(b)
                if len(before_spine)!=len(spine):errors.append('Source and output reading page counts differ')
                else:
                    try:
                        atext=visible_text(b,before_spine)
                        otext=visible_text(z,spine)
                        mismatches=[i+1 for i,(a,o) in enumerate(zip(atext,otext)) if a!=o]
                        stats['text_mismatched_pages']=len(mismatches)
                        if mismatches:errors.append('Visible reading text changed at spine indices '+str(mismatches[:12]))
                    except Exception as e:errors.append('Text compare failed: '+str(e))
    return {'file':str(file),'stats':stats,'errors':errors,'warnings':warnings,
            'structure_passed':not errors,'kobo_screen_verified':False}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('epub');ap.add_argument('--compare',help='Original EPUB for reading-text comparison')
    a=ap.parse_args()
    try:r=audit(a.epub,a.compare)
    except Exception as e:r={'errors':[str(e)],'structure_passed':False}
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 1 if r['errors'] else 0

if __name__=='__main__':raise SystemExit(main())
