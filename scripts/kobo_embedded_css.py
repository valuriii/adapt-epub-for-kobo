#!/usr/bin/env python3
"""Extract explicitly parsed CSS bitmap data URLs without changing image bytes.
Only a uniquely located simple JPEG/PNG/GIF base64 url() is auto-repairable.
Unsupported syntax/format, corruption, ambiguity, or unresolved references
remain blocked; this is not a release command.
"""
from __future__ import annotations
import base64, hashlib, io, os, posixpath, re, tempfile, warnings
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED
from lxml import etree
from PIL import Image
import tinycss2
from kobo_large_image import parse, spine, OPF, C
from kobo_image_format_gate import sha_file, inspect as image_scan

FORMATS={'JPEG':('image/jpeg','.jpg'),'PNG':('image/png','.png'),'GIF':('image/gif','.gif')}
DATA=re.compile(r'data:(image/(?:jpeg|png|gif));base64,([A-Za-z0-9+/]+={0,2})',re.I)
URL=re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^\s)]+))\s*\)""",re.I)

def embedded_tokens(tokens):
    for t in tokens:
        if t.type=='url':
            url=t.value
        elif t.type=='function' and t.lower_name=='url':
            parts=[p for p in t.arguments if p.type not in ('whitespace','comment')]
            if len(parts)!=1 or parts[0].type!='string':
                raise ValueError('Unsupported CSS url()')
            url=parts[0].value
        else:
            for attr in ('arguments','content'):
                child=getattr(t,attr,None)
                if child is not None:
                    yield from embedded_tokens(child)
            continue
        if url.lstrip().lower().startswith('data:image/'):
            yield t,url

def bitmap(url):
    match=DATA.fullmatch(url)
    if not match:
        raise ValueError('Unsupported data-image URI (only simple JPEG/PNG/GIF base64)')
    raw=base64.b64decode(match[2],validate=True)
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(raw)) as im:
            fmt=im.format;size=im.size;im.verify()
        with Image.open(io.BytesIO(raw)) as im:
            for i in range(getattr(im,'n_frames',1)):
                im.seek(i);im.load()
    if fmt not in FORMATS or FORMATS[fmt][0]!=match[1].lower():
        raise ValueError('Embedded image MIME does not match decoded bitmap')
    mime,ext=FORMATS[fmt]
    return raw,mime,ext,size

def externalize(source,output):
    source,output=Path(source),Path(output)
    if source.resolve()==output.resolve() or output.exists():
        raise ValueError('Refusing to overwrite input/existing output')
    src_sha=sha_file(source)
    report={'status':'BLOCKED','source_sha256':src_sha,'output':None,'assets':[],
            'changed_files':[],'errors':[]}
    tmp=None
    try:
        original=image_scan(source)
        if original['status']!='PASS':
            raise ValueError('Run independent image-format repair before CSS extraction')
        with ZipFile(source) as z:
            names=z.namelist()
            if len(names)!=len(set(names)) or z.testzip() is not None:
                raise ValueError('Invalid ZIP')
            if z.infolist()[0].filename!='mimetype' or z.getinfo('mimetype').compress_type!=ZIP_STORED:
                raise ValueError('Invalid EPUB mimetype placement')
            cont=parse(z.read('META-INF/container.xml'))
            roots=cont.findall('.//{%s}rootfile'%C)
            if len(roots)!=1:raise ValueError('Multiple OPF renditions require manual review')
            opf=roots[0].get('full-path')
            pkg=parse(z.read(opf));manifest=pkg.find('{%s}manifest'%OPF)
            if manifest is None:raise ValueError('Missing manifest')
            ids={e.get('id') for e in manifest}
            updates={};added={};assets={}
            for name in names:
                if not name.lower().endswith('.css'):continue
                raw_css=z.read(name)
                from tinycss2.bytes import decode_stylesheet_bytes
                css,encoding=decode_stylesheet_bytes(raw_css)
                if encoding.name!='utf-8':
                    raise ValueError('Non-UTF8 stylesheet requires manual review: '+name)
                bom=b'\xef\xbb\xbf' if raw_css.startswith(b'\xef\xbb\xbf') else b''
                if bom+css.encode('utf-8')!=raw_css:
                    raise ValueError('CSS decoding is not lossless: '+name)
                # tinycss2 normalizes line endings; map its line/column to original text.
                line_starts=[0]+[m.end() for m in re.finditer(r'\r\n|\r|\n|\f',css)]
                replacements=[]
                for tok,url in embedded_tokens(tinycss2.parse_component_value_list(css)):
                    i=line_starts[tok.source_line-1]+tok.source_column-1
                    match=URL.match(css,i)
                    if not match or next(g for g in match.groups() if g is not None)!=url:
                        raise ValueError('Cannot locate exact CSS URL token: '+name)
                    raw,mime,ext,size=bitmap(url)
                    digest=hashlib.sha256(raw).hexdigest()
                    if digest not in assets:
                        iid='kobo-css-image-'+digest
                        path=posixpath.join(posixpath.dirname(opf),'kobo-embedded',digest+ext)
                        if iid in ids or path in names or path in added:
                            raise ValueError('New manifest ID or image path collision: '+path)
                        ids.add(iid);added[path]=raw
                        entry=etree.SubElement(manifest,'{%s}item'%OPF)
                        entry.set('id',iid);entry.set('href',posixpath.relpath(path,posixpath.dirname(opf) or '.'));entry.set('media-type',mime)
                        assets[digest]={'path':path,'sha256':digest,'mime':mime,'size':list(size),'bytes':len(raw),'references':[]}
                    info=assets[digest];info['references'].append({'stylesheet':name,'line':tok.source_line,'column':tok.source_column})
                    rel=posixpath.relpath(info['path'],posixpath.dirname(name) or '.')
                    replacements.append((i,match.end(),'url("'+rel+'")'))
                if replacements:
                    for start,end,value in sorted(replacements,reverse=True):
                        css=css[:start]+value+css[end:]
                    if list(embedded_tokens(tinycss2.parse_component_value_list(css))):
                        raise ValueError('Residual embedded CSS image: '+name)
                    updates[name]=bom+css.encode('utf-8')
            if not assets:raise ValueError('No safely extractable CSS bitmap data URLs')
            updates[opf]=etree.tostring(pkg.getroottree(),encoding='UTF-8',xml_declaration=True)
            output.parent.mkdir(parents=True,exist_ok=True)
            fd,t=tempfile.mkstemp(prefix='.kobo-css-',suffix='.epub',dir=output.parent);os.close(fd);tmp=Path(t)
            with ZipFile(tmp,'w') as out:
                for entry in z.infolist():
                    out.writestr(entry,updates.get(entry.filename,z.read(entry.filename)))
                for path,raw in added.items():out.writestr(path,raw,compress_type=ZIP_DEFLATED)
        with ZipFile(source) as a,ZipFile(tmp) as b:
            if spine(a)!=spine(b) or b.testzip() is not None:raise ValueError('Spine/CRC changed')
            if set(b.namelist())!=set(a.namelist())|set(added):raise ValueError('Unexpected ZIP members')
            if {n for n in a.namelist() if a.read(n)!=b.read(n)}!=set(updates):
                raise ValueError('Unexpected existing-member edits')
            for path,raw in added.items():
                if b.read(path)!=raw:raise ValueError('Extracted bitmap bytes changed')
        after=image_scan(tmp)
        if after['status']!='PASS':raise ValueError('Independent image-format re-scan failed')
        if sha_file(source)!=src_sha:raise ValueError('Source changed during repair')
        os.link(tmp,output)
        report.update(status='PASS',output=str(output),assets=list(assets.values()),
                      changed_files=sorted(updates),output_sha256=sha_file(output))
    except Exception as exc:report['errors'].append(f'{type(exc).__name__}: {exc}')
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)
    return report
