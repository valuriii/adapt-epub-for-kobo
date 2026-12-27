#!/usr/bin/env python3
"""v1.8: raster signature, font inheritance and chapter-title layout audit.
Scan is read-only. Fixes require explicit reviewed paths; not a general CSS renderer.
"""
from __future__ import annotations
import argparse, io, json, posixpath, re, sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, quote
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from PIL import Image
from lxml import etree as ET
from kobo_large_image import parse, resolve, spine, OPF, C, XHTML

FORMATS={'JPEG':('image/jpeg',{'.jpg','.jpeg'} ,'.jpg'),'PNG':('image/png',{'.png'},'.png'),'GIF':('image/gif',{'.gif'},'.gif'),'WEBP':('image/webp',{'.webp'},'.webp'),'BMP':('image/bmp',{'.bmp'},'.bmp'),'TIFF':('image/tiff',{'.tif','.tiff'},'.tif')}
EXT={x for _,es,_ in FORMATS.values() for x in es}
XML_EXT={'.opf','.ncx','.xhtml','.html','.htm','.svg','.xml'}
URL=re.compile(r'url\(\s*(?:("|\')(.*?)\1|([^\s)]+))\s*\)',re.I)
ATTR={'href','src','poster','data','background','full-path'}
STYLE='''/* Kobo v1.8: scoped chapter artwork, independent of font size */
div.title-num.kobo-v18-title {display:block !important;width:100% !important;margin:0.5em 0;padding:0;text-indent:0;text-align:left;overflow:visible !important;page-break-inside:avoid;break-inside:avoid;}
div.title-num.kobo-v18-title > .kobo-v18-art {display:inline-block !important;width:18% !important;margin:0;padding:0;vertical-align:middle;line-height:0;text-align:left;}
div.title-num.kobo-v18-title > .kobo-v18-art > img.logo-head {display:block !important;float:none !important;width:100% !important;max-width:100% !important;height:auto !important;margin:0 !important;padding:0;}
div.title-num.kobo-v18-title > div.word {display:inline-block !important;width:76% !important;box-sizing:border-box;padding:0 0 0 4% !important;margin:0;vertical-align:middle;text-align:left;overflow:visible !important;}
div.title-num.kobo-v18-title h2,div.title-num.kobo-v18-title h2.s1 {line-height:1.25 !important;margin:0.2em 0;text-align:left;}
div.title-num.kobo-v18-title span.num {line-height:inherit !important;}
'''
def suffix(n): return posixpath.splitext(n)[1].lower()
def opf_data(z):
    p=parse(z.read('META-INF/container.xml')).find('.//{%s}rootfile'%C).get('full-path')
    root=parse(z.read(p)); return p,root

def raster(data):
    with Image.open(io.BytesIO(data)) as im:
        fmt=im.format; size=im.size; im.verify()
    # verify() is shallow for some formats (notably JPEG); also decode pixels.
    with Image.open(io.BytesIO(data)) as im: im.load()
    return fmt,size

def rules(nodes, context=''):
    import tinycss2 as css
    for r in nodes:
        if r.type=='qualified-rule': yield context,r
        elif r.type=='at-rule' and r.content is not None and r.lower_at_keyword in {'media','supports','layer','document','container'}:
            yield from rules(css.parse_rule_list(r.content),context+'@'+r.lower_at_keyword+' ')

def decls(r):
    import tinycss2 as css
    return css.parse_declaration_list(r.content,skip_comments=False,skip_whitespace=False)
def font_candidates(source):
    import tinycss2 as css
    out=[]
    for context,r in rules(css.parse_stylesheet(source)):
        sel=css.serialize(r.prelude).strip()
        for d in decls(r):
            if d.type=='declaration' and d.lower_name in {'font','font-family'}:
                val=css.serialize(d.value).strip()
                if d.lower_name=='font-family' and val.lower() in {'inherit','unset'}: continue
                out.append({'selector':sel,'context':context,'property':d.lower_name,'value':val,'important':d.important,'line':d.source_line,'simple_body_p':not context and sel in {'body','p','html','body p'}})
    return out

def hasclass(e,c): return c in e.get('class','').split()
def title_candidates(root):
    for el in root.iter('{%s}div'%XHTML):
        if not hasclass(el,'title-num') or hasclass(el,'kobo-v18-title'): continue
        kids=[k for k in el if isinstance(k.tag,str)]
        if len(kids)==2 and kids[0].tag=='{%s}img'%XHTML and hasclass(kids[0],'logo-head') and kids[1].tag=='{%s}div'%XHTML and hasclass(kids[1],'word'):
            yield el,kids[0],kids[1]

def scan(z):
    import tinycss2 as css
    p,root=opf_data(z); report={'raster_issues':[],'font_candidates':[],'inline_font_candidates':[],'chapter_title_candidates':[],'layout_css_candidates':[],'parse_errors':[]}
    for e in root.findall('.//{%s}manifest/{%s}item'%(OPF,OPF)):
        n=resolve(p,e.get('href','')); mime=e.get('media-type','')
        if not n or not (suffix(n) in EXT or mime in {x[0] for x in FORMATS.values()}): continue
        try:
            fmt,size=raster(z.read(n)); expected,exts,_=FORMATS[fmt]
            if mime!=expected or suffix(n) not in exts: report['raster_issues'].append(dict(path=n,declared=mime,actual=fmt,expected=expected,size=size))
        except Exception as exc: report['raster_issues'].append(dict(path=n,error=str(exc)))
    for n in z.namelist():
        if suffix(n)=='.css':
            try:
                src=z.read(n).decode('utf-8-sig'); fs=font_candidates(src)
                if fs: report['font_candidates'].append({'path':n,'rules':fs})
                for context,r in rules(css.parse_stylesheet(src)):
                    sel=css.serialize(r.prelude).strip(); ds=[d for d in decls(r) if d.type=='declaration' and d.lower_name in {'float','display','width','height','line-height','overflow'}]
                    if ds and (re.search(r'logo-head|title-num|chapter-title',sel,re.I) or ('img' in sel and any(d.lower_name=='float' for d in ds))):
                        report['layout_css_candidates'].append({'path':n,'selector':sel,'context':context,'declarations':css.serialize(ds)})
            except Exception as exc: report['parse_errors'].append({'path':n,'error':str(exc)})
        elif suffix(n) in {'.xhtml','.html','.htm'}:
            try:
                rt=parse(z.read(n)); count=sum(1 for _ in title_candidates(rt))
                if count: report['chapter_title_candidates'].append({'path':n,'count':count})
                for el in rt.iter():
                    if not isinstance(el.tag,str): continue
                    if el.get('style') and re.search(r'\bfont(?:-family)?\s*:',el.get('style'),re.I) or el.tag=='{%s}font'%XHTML and el.get('face'):
                        report['inline_font_candidates'].append({'path':n,'tag':ET.QName(el).localname,'class':el.get('class'),'style':el.get('style'),'face':el.get('face')})
                    if el.tag=='{%s}style'%XHTML and el.text:
                        fs=font_candidates(el.text)
                        if fs: report['font_candidates'].append({'path':n,'rules':fs,'embedded':True})
            except Exception as exc: report['parse_errors'].append({'path':n,'error':str(exc)})
    return report

def xmlbytes(rt): return ET.tostring(rt,encoding='utf-8',xml_declaration=True)
def ref(base,href,old,new):
    if resolve(base,href)!=old:return href
    u=urlsplit(href); return urlunsplit(('','',quote(posixpath.relpath(new,posixpath.dirname(base) or '.'),safe='/'),u.query,u.fragment))
def urls(base,src,old,new):
    def repl(m):
        href=m.group(2) if m.group(1) else m.group(3); updated=ref(base,href,old,new)
        return m.group(0) if updated==href else 'url("'+updated+'")'
    return URL.sub(repl,src)
def rename_raster(data,opf,old):
    fmt,_=raster(data[old]); mime,exts,ext=FORMATS[fmt]; new=old if suffix(old) in exts else posixpath.splitext(old)[0]+ext
    if new!=old and new in data: raise ValueError('Target collision: '+new)
    rt=parse(data[opf]); items=[e for e in rt.findall('.//{%s}manifest/{%s}item'%(OPF,OPF)) if resolve(opf,e.get('href',''))==old]
    if len(items)!=1: raise ValueError('Expected exactly one manifest item for '+old)
    if new==old and items[0].get('media-type')==mime: raise ValueError('No raster mismatch: '+old)
    # Preserve the item ID (including old extension), so all IDREFs/cover metadata remain valid.
    items[0].set('media-type',mime); data[opf]=xmlbytes(rt)
    if new==old:return new
    for n in list(data):
        if suffix(n) in XML_EXT:
            rt=parse(data[n]); changed=False
            for el in rt.iter():
                if not isinstance(el.tag,str):continue
                for k,v in list(el.attrib.items()):
                    name=ET.QName(k).localname
                    v2=ref(n,v,old,new) if name in ATTR else urls(n,v,old,new) if 'url(' in v.lower() else v
                    if v!=v2:el.set(k,v2);changed=True
                if ET.QName(el).localname=='style' and el.text:
                    v=urls(n,el.text,old,new)
                    if v!=el.text:el.text=v;changed=True
            if changed:data[n]=xmlbytes(rt)
        elif suffix(n)=='.css':
            src=data[n].decode('utf-8'); out=urls(n,src,old,new)
            if out!=src:data[n]=out.encode('utf-8')
    # Refuse unresolved references in uncommon text containers / attributes rather than silently breaking them.
    for n,b in data.items():
        if n==opf or suffix(n) not in XML_EXT|{'.css','.js','.json','.smil','.txt'}:continue
        if posixpath.basename(old).encode() in b: raise ValueError('Review residual old image name in '+n)
    data[new]=data.pop(old);return new

def unlock(source):
    import tinycss2 as css
    nodes=css.parse_stylesheet(source); count=0
    for r in nodes:
        if r.type!='qualified-rule' or css.serialize(r.prelude).strip() not in {'html','body','p','body p'}:continue
        ds=decls(r)
        if any(d.type=='error' for d in ds):raise ValueError('Invalid CSS declarations in body rule')
        keep=[]
        for d in ds:
            if d.type=='declaration' and d.lower_name=='font-family' and css.serialize(d.value).strip().lower() not in {'inherit','unset'}:count+=1
            else:keep.append(d)
        r.content=css.parse_component_value_list(css.serialize(keep))
    if not count:raise ValueError('No reviewed simple font-family declaration')
    return css.serialize(nodes),count

def title_fix(raw):
    rt=parse(raw); cand=list(title_candidates(rt))
    if len(cand)!=1:raise ValueError('Expected one simple title-num/logo-head/word layout')
    el,img,word=cand[0]
    if any(x.get('style') for x in (el,img,word)) or not img.get('src') or (el.text or '').strip() or (img.tail or '').strip() or (word.tail or '').strip():raise ValueError('Complex title layout: review manually')
    head=rt.find('{%s}head'%XHTML)
    if head is None:raise ValueError('Missing XHTML head')
    el.set('class',el.get('class')+' kobo-v18-title'); wrapper=ET.Element('{%s}div'%XHTML,{'class':'kobo-v18-art'}); idx=el.index(img); tail=img.tail; img.tail=None; el.remove(img); wrapper.append(img); wrapper.tail=tail;el.insert(idx,wrapper)
    style=ET.SubElement(head,'{%s}style'%XHTML,{'type':'text/css'});style.text=STYLE
    return xmlbytes(rt)

def transform(z,images,font_css,title_pages):
    data={n:z.read(n) for n in z.namelist()}; opf,_=opf_data(z); info={'renames':{},'font_rules':{},'title_pages':[]}
    if len(data)!=len(z.namelist()):raise ValueError('Duplicate ZIP entries')
    for n in images:info['renames'][n]=rename_raster(data,opf,n)
    for n in font_css:
        if suffix(n)!='.css':raise ValueError('Explicit external CSS path required')
        s,c=unlock(data[n].decode('utf-8'));data[n]=s.encode();info['font_rules'][n]=c
    valid=set(spine(z))
    for n in title_pages:
        if n not in valid:raise ValueError('Title page not in spine: '+n)
        data[n]=title_fix(data[n]);info['title_pages'].append(n)
    return data,info

def main():
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('scan');s.add_argument('input')
    for cmd in ('fix','verify'):
        s=sub.add_parser(cmd);s.add_argument('input');s.add_argument('output');s.add_argument('--image',action='append',default=[]);s.add_argument('--font-css',action='append',default=[]);s.add_argument('--title-page',action='append',default=[])
    a=ap.parse_args()
    with ZipFile(a.input) as z:
        if a.cmd=='scan':
            try:
                report=scan(z)
                report['status']='BLOCKED' if report['raster_issues'] or report['parse_errors'] else 'PASS'
            except Exception as exc:
                report={'status':'BLOCKED','error':f'{type(exc).__name__}: {exc}'}
            print(json.dumps(report,ensure_ascii=False,indent=2))
            return 0 if report['status']=='PASS' else 1
        if not(a.image or a.font_css or a.title_page):raise ValueError('Explicit reviewed targets required')
        data,info=transform(z,a.image,a.font_css,a.title_page)
        if a.cmd=='fix':
            with ZipFile(a.output,'x') as out:
                out.writestr('mimetype',data['mimetype'],compress_type=ZIP_STORED)
                for n,b in data.items():
                    if n!='mimetype':out.writestr(n,b,compress_type=ZIP_DEFLATED)
        else:
            with ZipFile(a.output) as out:
                if out.testzip() or set(out.namelist())!=set(data) or any(out.read(n)!=b for n,b in data.items()):raise ValueError('Output differs from expected scoped transformation')
        print(json.dumps(info,ensure_ascii=False,indent=2))
if __name__=='__main__':raise SystemExit(main())
