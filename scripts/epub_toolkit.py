#!/usr/bin/env python3
"""Read-only EPUB audits, safe packaging, limited Kobo fixes, and preservation gates."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import stat
import tempfile
import zipfile
from collections import Counter
from pathlib import Path,PurePosixPath
from urllib.parse import unquote,urlsplit

from lxml import etree,html

H='http://www.w3.org/1999/xhtml';O='http://www.idpf.org/2007/opf'
E='http://www.idpf.org/2007/ops';S='http://www.w3.org/2000/svg';X='http://www.w3.org/1999/xlink'
VOID={'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
ASSETS=('.jpg','.jpeg','.png','.gif','.webp','.svg','.avif','.ttf','.otf','.woff','.woff2')
URL_RE=re.compile(r'url\(\s*(?:"([^"]*)"|\x27([^\x27]*)\x27|([^)]*))\s*\)',re.I)
ASSETS=('.png','.jpg','.jpeg','.gif','.webp','.svg','.ttf','.otf','.woff','.woff2')
VISIBLE_TEXT='.//text()[not(ancestor::*[local-name()="style" or local-name()="script"]) and not(ancestor::*[local-name()="svg"] and ancestor::*[local-name()="title" or local-name()="desc"])]'


def parse(data):
    return etree.fromstring(data,etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False,huge_tree=True))


def safe_name(name):
    p=PurePosixPath(name)
    return bool(name) and not p.is_absolute() and not re.match(r'^[A-Za-z]:',name) and '..' not in p.parts and '\\' not in name and '\x00' not in name


class Book:
    def __init__(self,path):
        self.path=Path(path);self.duplicates=[];self.crc_error=None;self.first_stored=None
        if self.path.is_dir():
            self.files={p.relative_to(self.path).as_posix():p.read_bytes() for p in self.path.rglob('*') if p.is_file()}
        else:
            with zipfile.ZipFile(self.path) as z:
                if any(stat.S_ISLNK(x.external_attr >> 16) for x in z.infolist()):raise ValueError('Symlink entries are not supported in EPUB working copies.')
                counts=Counter(x.filename for x in z.infolist() if not x.is_dir())
                self.duplicates=[n for n,c in counts.items() if c>1]
                self.crc_error=z.testzip()
                first=z.infolist()[0] if z.infolist() else None
                self.first_stored=bool(first and first.filename=='mimetype' and first.compress_type==zipfile.ZIP_STORED)
                self.files={n:z.read(n) for n in z.namelist() if not n.endswith('/')}
        if any(not safe_name(n) for n in self.files):raise ValueError('Unsafe ZIP member path; do not extract this book.')
        container=parse(self.files['META-INF/container.xml'])
        self.opf_name=container.xpath('string(//*[local-name()="rootfile"]/@full-path)')
        self.opf=parse(self.files[self.opf_name]);self.base=posixpath.dirname(self.opf_name)
        self.items=list(self.opf.find(f'{{{O}}}manifest'))
        self.item_paths={x.get('id'):resolve(self.opf_name,x.get('href')) for x in self.items}
        self.xhtml=[self.item_paths[x.get('id')] for x in self.items if x.get('media-type')=='application/xhtml+xml']
        self.roots={};self.xml_errors=[]
        for name,data in self.files.items():
            if name.endswith(('.xhtml','.html','.htm','.opf','.ncx','.xml','.svg')):
                try:self.roots[name]=parse(data)
                except etree.XMLSyntaxError as exc:
                    self.xml_errors.append({'file':name,'line':exc.position[0],'column':exc.position[1],'error':str(exc).split('\n')[0]})


def resolve(source,value):
    u=urlsplit(value or '')
    if u.scheme or u.netloc:return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(source),unquote(u.path))) if u.path else source


def absolute_target(source,value):
    u=urlsplit(value or '')
    target=resolve(source,value)
    if target is None:return value
    return target+('?' + u.query if u.query else '')+('#'+unquote(u.fragment) if u.fragment else '')


def mapped_target(value,mapping):
    u=urlsplit(value)
    return mapping.get(u.path,u.path)+('?' + u.query if u.query else '')+('#'+u.fragment if u.fragment else '')


def toc(book):
    nav_items=[x for x in book.items if 'nav' in x.get('properties','').split()]
    if nav_items:
        name=book.item_paths[nav_items[0].get('id')];root=book.roots.get(name)
        if root is None:return []
        navs=root.xpath('//*[local-name()="nav" and contains(concat(" ",normalize-space(@epub:type)," ")," toc ")]',namespaces={'epub':E})
        if not navs:return []
        return [(absolute_target(name,x.get('href')),''.join(x.itertext()),len(x.xpath('ancestor::*[local-name()="ol"]'))-1)
                for x in navs[0].findall(f'.//{{{H}}}a')]
    items=[x for x in book.items if x.get('media-type')=='application/x-dtbncx+xml']
    if not items:return []
    name=book.item_paths[items[0].get('id')];root=book.roots.get(name)
    if root is None:return []
    return [(absolute_target(name,x.find('{*}content').get('src')),''.join(x.find('{*}navLabel/{*}text').itertext()),
             len(x.xpath('ancestor::*[local-name()="navPoint"]'))) for x in root.xpath('//*[local-name()="navPoint"]')]


def spine(book):
    return [(book.item_paths[x.get('idref')],x.get('linear','yes')) for x in book.opf.find(f'{{{O}}}spine')]


def paragraphs(root):
    b=body(root)
    return [''.join(x.itertext()) for x in b.xpath('.//*[local-name()="p"]')] if b is not None else []


def semantic_fields(root):
    b=body(root)
    if b is None:return []
    blocks={'div','p','h1','h2','h3','h4','h5','h6','td','th','li','section','aside','blockquote','figure','figcaption','nav'}
    fields=[]
    for node in b.iter():
        if not isinstance(node.tag,str) or etree.QName(node).namespace!=H:continue
        tag=etree.QName(node).localname
        if tag not in blocks:continue
        if any(isinstance(child.tag,str) and etree.QName(child).namespace==H and etree.QName(child).localname in blocks for child in node.iterdescendants()):continue
        value=' '.join(''.join(node.xpath(VISIBLE_TEXT)).split())
        if value:fields.append(value)
    return fields


def component_graph(root):
    names={'bc-chat','bc-chat-thread','bc-chat-avatar-row','bc-chat-avatar-content','bc-chat-row','bc-chat-bubble',
           'bc-chat-speaker','bc-chat-failed-line','bc-social-row','bc-social-main','lt_div','lt_divzu','lt_divzu2',
           'lt_border','lt_name','border-xxtz','border-wb','comment-item'}
    classes=lambda node:sorted(names.intersection(node.get('class','').split())) if isinstance(node.tag,str) else []
    return [(node.tag,classes(node),[classes(p) for p in node.iterancestors() if classes(p)]) for node in root.iter() if classes(node)]


def css_urls(css):
    try:
        import tinycss2
        def walk(tokens):
            for token in tokens:
                if token.type=='url':yield token.value
                elif token.type=='function' and token.lower_name=='url':
                    values=[x for x in token.arguments if x.type not in ['whitespace','comment']]
                    if len(values)==1 and values[0].type=='string':yield values[0].value
                    else:yield tinycss2.serialize(values).strip().strip('\"\x27')
                else:
                    yield from walk(getattr(token,'content',None) or getattr(token,'arguments',None) or [])
        yield from walk(tinycss2.parse_component_value_list(css,skip_comments=True))
    except ImportError:
        clean=re.sub(r'/\*.*?\*/','',css,flags=re.S)
        for match in URL_RE.finditer(clean):yield next(v for v in match.groups() if v is not None).strip()
    for match in re.finditer(r'@import\s+[\"\x27]([^\"\x27]+)',css,re.I):yield match.group(1)


def references(book):
    missing=[];remote=[];unsupported=[]
    def check(source,value,embedded=True):
        if not value:return
        u=urlsplit(value)
        if u.scheme or u.netloc:
            if embedded and u.scheme!='data':remote.append({'source':source,'uri':value})
            return
        target=resolve(source,value)
        if target not in book.files:missing.append({'source':source,'uri':value,'reason':'missing file'})
        elif u.fragment and target in book.roots and not book.roots[target].xpath('//*[@id=$id]',id=unquote(u.fragment)):
            missing.append({'source':source,'uri':value,'reason':'missing anchor'})
    for name,root in book.roots.items():
        for node in root.iter():
            if not isinstance(node.tag,str):continue
            local=etree.QName(node).localname
            for attr,value in node.attrib.items():
                if attr in ['src','href',f'{{{X}}}href']:
                    check(name,value,not(local=='a' and attr=='href'))
                if attr=='srcset':unsupported.append({'file':name,'kind':'srcset; review separately'})
            for uri in css_urls(node.get('style','')):check(name,uri)
        for style in root.findall(f'.//{{{H}}}style'):
            for uri in css_urls(style.text or ''):check(name,uri)
    for name,data in book.files.items():
        if name.endswith('.css'):
            for uri in css_urls(data.decode('utf-8-sig')):check(name,uri)
    return missing,remote,unsupported


def body(root):
    return next(iter(root.xpath('//*[local-name()="body"]')),None)


def norm(value):return re.sub(r'\s+','',value)


def readable(root):
    b=body(root)
    if b is None:return ''
    return norm(''.join(b.xpath(VISIBLE_TEXT)))


def paragraphs(root):
    b=body(root)
    return [] if b is None else [norm(''.join(p.itertext())) for p in b.xpath('.//*[local-name()="p"]')]


def image_refs(root):
    return [(etree.QName(x).localname,x.get('src') or x.get(f'{{{X}}}href') or x.get('href')) for x in root.iter()
            if isinstance(x.tag,str) and x.tag in [f'{{{H}}}img',f'{{{S}}}image']]


def safe_raster_wrapper_change(book,name,source,before,after):
    """Permit only a checked one-image SVG -> img transition with the same URI."""
    if not (len(before)==len(after)==1 and before[0][0]=='image' and after[0][0]=='img'
            and before[0][1]==after[0][1]):return False
    from types import SimpleNamespace
    from kobo_svg_art import candidate
    archive=SimpleNamespace(read=book.files.__getitem__,namelist=lambda:list(book.files))
    return candidate(archive,name,source) is not None


def spine(book):
    return [(book.item_paths[x.get('idref')],x.get('linear','yes')) for x in book.opf.find(f'{{{O}}}spine')]


def absolute_target(source,value):
    u=urlsplit(value);p=resolve(source,value)
    return p+('#'+unquote(u.fragment) if u.fragment else '') if p is not None else value


def toc(book):
    nav_item=next((x for x in book.items if 'nav' in x.get('properties','').split()),None)
    if nav_item is not None:
        name=book.item_paths[nav_item.get('id')];root=book.roots[name]
        nodes=root.xpath('//*[local-name()="nav" and @epub:type="toc"]',namespaces={'epub':E})
        if nodes:
            return [(absolute_target(name,x.get('href')),''.join(x.itertext()).strip(),
                     len(x.xpath('ancestor::*[local-name()="ol"]'))-1) for x in nodes[0].xpath('.//*[local-name()="a"]')]
    ncx_item=next((x for x in book.items if x.get('media-type')=='application/x-dtbncx+xml'),None)
    if ncx_item is None:return []
    name=book.item_paths[ncx_item.get('id')]
    return [(absolute_target(name,x.find('{*}content').get('src')),''.join(x.find('{*}navLabel/{*}text').itertext()).strip(),
             len(x.xpath('ancestor::*[local-name()="navPoint"]'))) for x in book.roots[name].xpath('//*[local-name()="navPoint"]')]


def audit(book):
    missing,remote,unsupported=references(book)
    classes=Counter();svg=[];encoded=[];duplicates=[];image_data=[]
    for name,root in book.roots.items():
        ids=Counter(root.xpath('//@id'))
        duplicates.extend({'file':name,'id':key,'count':count} for key,count in ids.items() if count>1)
        for node in root.iter():
            if isinstance(node.tag,str):classes.update(node.get('class','').split())
        if root.find(f'.//{{{S}}}svg') is not None:svg.append(name)
        for style in root.findall(f'.//{{{H}}}style'):
            if re.search(r'&(?:amp;)?(?:gt|lt);',style.text or ''):encoded.append(name)
    try:
        from PIL import Image
        for name,data in book.files.items():
            if name.lower().endswith(('.jpg','.jpeg','.png','.gif','.webp')):
                with Image.open(io.BytesIO(data)) as im:image_data.append({'file':name,'size':list(im.size),'mode':im.mode})
    except ImportError:pass
    metadata=book.opf.find(f'{{{O}}}metadata')
    return {'opf':book.opf_name,'version':book.opf.get('version'),'title':metadata.xpath('string(*[local-name()="title"])'),
            'files':len(book.files),'spine_documents':len(spine(book)),'toc_entries':len(toc(book)),
            'media_types':dict(Counter(x.get('media-type') for x in book.items)),
            'xml_errors':book.xml_errors,'duplicate_zip_members':book.duplicates,'duplicate_ids':duplicates,
            'crc_error':book.crc_error,'mimetype_first_and_stored':book.first_stored,
            'missing_references':missing,'remote_embeds':remote,'additional_reference_checks':unsupported,
            'unsafe_ocf_names':[n for n in book.files if re.search(r'[:*?<>|\"]',n)],
            'font_files':[n for n in book.files if n.lower().endswith(('.ttf','.otf','.woff','.woff2'))],
            'images':image_data,'svg_documents':svg,'classes':dict(classes),'encoded_css_documents':sorted(set(encoded)),
            'has_encryption_xml':'META-INF/encryption.xml' in book.files}


def serialize(root,doctype=None):
    data=etree.tostring(root,encoding='utf-8',xml_declaration=True,doctype=doctype).decode('utf-8')
    def expand(m):
        tag,attrs=m.group(1),m.group(2) or ''
        return m.group(0) if tag.lower() in VOID else f'<{tag}{attrs}></{tag}>'
    data=re.sub(r'<([A-Za-z][\w:.-]*)(\s[^<>]*?)?\s*/>',expand,data)
    return re.sub(r'(<style\b[^>]*>)(.*?)(</style>)',lambda m:m.group(1)+m.group(2).replace('&gt;','>')+m.group(3),data,flags=re.S).encode()


def write_epub(path,files):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.kobo-',suffix='.epub',dir=path.parent);os.close(fd)
    try:
        with zipfile.ZipFile(tmp,'w') as z:
            z.writestr('mimetype',b'application/epub+zip',compress_type=zipfile.ZIP_STORED)
            for name in sorted(files):
                if name!='mimetype':z.writestr(name,files[name],compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def unpack(args):
    book=Book(args.input);dest=Path(args.destination)
    if book.duplicates:raise ValueError('Duplicate ZIP members require manual resolution before extracting.')
    if dest.exists() and any(dest.iterdir()):raise ValueError('Destination must be empty; use a fresh working directory.')
    for name,data in book.files.items():
        path=dest/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    return {'destination':str(dest.resolve()),'files':len(book.files)}


def pack(args):
    source=Path(args.source).resolve();output=Path(args.output).resolve()
    if source==output or source in output.parents:raise ValueError('Output EPUB must be outside the unpacked source tree.')
    book=Book(source)
    if book.xml_errors:raise ValueError('Repair malformed XML before packing: '+json.dumps(book.xml_errors,ensure_ascii=False))
    files=dict(book.files)
    if args.normalize_xhtml:
        for name in book.xhtml:
            root=book.roots[name]
            doctype='<!DOCTYPE html>' if book.opf.get('version','').startswith('3') else root.getroottree().docinfo.doctype or None
            files[name]=serialize(root,doctype)
    write_epub(output,files)
    return {'output':str(output),'files':len(files),'normalized_xhtml':bool(args.normalize_xhtml)}


def style_size(image,key):
    import tinycss2
    pairs=[d for d in tinycss2.parse_declaration_list(image.get('style',''),skip_comments=True,skip_whitespace=True)
           if d.type=='declaration' and d.lower_name==key]
    important=[d for d in pairs if d.important]
    selected=(important or pairs)
    value=tinycss2.serialize(selected[-1].value).strip() if selected else image.get(key)
    if value and re.fullmatch(r'\d+(?:\.\d+)?',value):return value+'px'
    if value and re.fullmatch(r'\d+(?:\.\d+)?(?:px|em|rem)',value):return value
    return None


def extend_selectors(css,kinds):
    import tinycss2
    count=0
    def transform(rules):
        nonlocal count
        for rule in rules:
            if rule.type=='at-rule' and rule.content is not None and rule.lower_at_keyword in ['media','supports','layer']:
                rule.content=tinycss2.parse_component_value_list(tinycss2.serialize(transform(tinycss2.parse_rule_list(rule.content))))
            elif rule.type=='qualified-rule':
                groups=[[]]
                for token in rule.prelude:
                    if token.type=='literal' and token.value==',':groups.append([])
                    else:groups[-1].append(token)
                additions=[]
                for tokens in groups:
                    selector=tinycss2.serialize(tokens).strip()
                    for kind,cls in kinds:
                        extended=re.sub(r'>\s*\.'+re.escape(cls)+r'(?![\w-])',
                                        '> .koboSpan[data-kobo-avatar="'+kind+'"] > .'+cls,selector)
                        if extended!=selector:additions.append(extended)
                if additions:
                    count+=1;rule.prelude=tinycss2.parse_component_value_list(tinycss2.serialize(rule.prelude).rstrip()+', '+', '.join(additions)+' ')
        return rules
    result=tinycss2.serialize(transform(tinycss2.parse_stylesheet(css)))
    return result,count


def finalize(args):
    book=Book(args.input)
    if book.xml_errors:raise ValueError('Final KEPUB contains malformed XML.')
    files=dict(book.files);chat=social=0;skipped=[];kinds=[]
    for name in book.xhtml:
        root=book.roots[name]
        for image in root.findall(f'.//{{{H}}}img'):
            parent=image.getparent();cl=image.get('class','').split()
            if parent.tag!=f'{{{H}}}span' or 'koboSpan' not in parent.get('class','').split():continue
            if parent.get('data-kobo-avatar'):continue
            if 'bc-chat-avatar' in cl:
                rows=[x for x in image.iterancestors() if 'bc-chat-avatar-row' in x.get('class','').split()]
                if not rows:continue
                width=style_size(image,'width') or args.chat_avatar_size
                height=style_size(image,'height') or args.chat_avatar_size or 'auto'
                if not width:raise ValueError('Chat portrait size is ambiguous; inspect CSS and use --chat-avatar-size.')
                side='right' if 'bc-chat-trailing' in rows[0].get('class','').split() else 'left'
                parent.set('data-kobo-avatar','chat');parent.set('style',parent.get('style','')+f';display:block;float:{side};width:{width};height:{height};line-height:0;margin:0;padding:0;')
                chat+=1
            elif 'bc-social-avatar' in cl:
                if not args.social_avatar_width:skipped.append({'file':name,'id':parent.get('id'),'kind':'social width requires review'});continue
                parent.set('data-kobo-avatar','social');parent.set('style',parent.get('style','')+f';display:block;float:left;width:{args.social_avatar_width};line-height:0;margin:0;padding:0;')
                image.set('style',image.get('style','')+';display:block;width:100% !important;height:auto !important;max-width:100% !important;')
                social+=1
    if chat:kinds.append(('chat','bc-chat-avatar'))
    if social:kinds.append(('social','bc-social-avatar'))
    rules=0
    if kinds:
        for name,data in list(files.items()):
            if name.endswith('.css'):
                css,n=extend_selectors(data.decode('utf-8-sig'),kinds);files[name]=css.encode();rules+=n
        for name in book.xhtml:
            root=book.roots[name]
            for style in root.findall(f'.//{{{H}}}style'):
                css,n=extend_selectors(style.text or '',kinds);style.text=css;rules+=n
            files[name]=serialize(root,root.getroottree().docinfo.doctype or '<!DOCTYPE html>')
    output=args.output or args.input
    write_epub(output,files)
    return {'output':str(Path(output).resolve()),'chat_portraits':chat,'social_portraits':social,'selector_rules_extended':rules,
            'needs_manual_layout_review':skipped,'note':'Preview the final output; this does not certify Kobo device rendering.'}


def verify(args):
    old=Book(args.original);new=Book(args.output);baseline=Book(args.baseline) if args.baseline else None
    mapping=json.loads(Path(args.path_map).read_text()) if args.path_map else {}
    if len(mapping.values())!=len(set(mapping.values())):raise ValueError('Path map must be one-to-one.')
    target=lambda name:mapping.get(name,name)
    all_targets=[target(name) for name in old.files]
    if len(all_targets)!=len(set(all_targets)):raise ValueError('A renamed path collides with another original resource.')
    failures=[];repairs=[];raster_repairs=[];assets=paras=chars=docs=0
    def fail(message):failures.append(message)
    declared_assets={old.item_paths[x.get('id')] for x in old.items
                     if x.get('media-type','').startswith(('image/','font/','application/x-font'))}
    for name,data in old.files.items():
        dest=target(name)
        if name in declared_assets or name.lower().endswith(ASSETS) or '/licenses/' in name.lower():
            if new.files.get(dest)!=data:fail('Asset bytes changed or missing: '+name)
            else:assets+=1
    old_navs={old.item_paths[x.get('id')] for x in old.items if 'nav' in x.get('properties','').split()}
    for name in old.xhtml:
        if name in old_navs:continue
        dest=target(name)
        if dest not in new.roots:fail('Missing or malformed document: '+dest);continue
        source=old.roots.get(name)
        if source is None:
            source=baseline.roots.get(name) if baseline else None
            if source is None:fail('Malformed original needs a verified baseline: '+name);continue
            recovered=html.fromstring(old.files[name],parser=html.HTMLParser(encoding='utf-8'))
            if readable(recovered)!=readable(source):fail('XML repair changed source text: '+name)
            repairs.append(name)
        result=new.roots[dest];docs+=1
        if readable(source)!=readable(result):fail('Readable text differs: '+name)
        if paragraphs(source)!=paragraphs(result):fail('Paragraph order/text differs: '+name)
        if semantic_fields(source)!=semantic_fields(result):fail('Label, heading, cell, or whitespace semantics differ: '+name)
        if component_graph(source)!=component_graph(result):fail('Chat/card hierarchy differs: '+name)
        paras+=len(paragraphs(source));chars+=len(readable(source))
        if not set(source.xpath('//@id'))<=set(result.xpath('//@id')):fail('Original anchors lost: '+name)
        before=[(tag,absolute_target(name,uri)) for tag,uri in image_refs(source)]
        before=[(tag,mapped_target(uri,mapping)) for tag,uri in before]
        after=[(tag,absolute_target(dest,uri)) for tag,uri in image_refs(result)]
        if before!=after:
            if safe_raster_wrapper_change(old,name,source,before,after):raster_repairs.append(name)
            else:fail('Image order/references differ: '+name)
    if [(target(name),linear) for name,linear in spine(old)]!=spine(new):fail('Spine order or linear semantics differ.')
    if 'META-INF/encryption.xml' in old.files:
        if new.files.get('META-INF/encryption.xml')!=old.files['META-INF/encryption.xml']:
            fail('Encryption or font-obfuscation manifest changed; review explicitly.')
        def unique_id(book):
            return book.opf.xpath('string(//*[@id=$id])',id=book.opf.get('unique-identifier'))
        if unique_id(old)!=unique_id(new):fail('Book identifier changed while encrypted/obfuscated resources exist.')
    expected=json.loads(Path(args.expected_toc).read_text()) if args.expected_toc else [
        [mapped_target(uri,mapping),label,depth] for uri,label,depth in toc(old)]
    if [list(x) for x in toc(new)]!=expected:fail('TOC targets, labels, or hierarchy differ without a matching plan.')
    inspection=audit(new)
    for key in ['xml_errors','duplicate_zip_members','duplicate_ids','missing_references','remote_embeds','encoded_css_documents']:
        if inspection[key]:fail('Final package has '+key+': '+str(len(inspection[key])))
    if not new.first_stored or new.crc_error:fail('ZIP CRC or mimetype layout is invalid.')
    markers=0
    for name,_ in spine(new):
        if name not in new.xhtml:continue
        root=new.roots.get(name)
        if root is None:continue
        if len(root.xpath('//*[@id="book-columns"]'))!=1 or len(root.xpath('//*[@id="book-inner"]'))!=1:fail('Kobo pagination wrappers missing: '+name)
        spans=root.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," koboSpan ")]');markers+=len(spans)
        html_text=root.xpath('//*[local-name()="body"]//text()[not(ancestor::*[local-name()="style" or local-name()="script" or local-name()="svg"])]')
        if norm(''.join(html_text)) and not spans:fail('Text document has no Kobo locations: '+name)
        if any(not re.fullmatch(r'kobo\.\d+\.\d+',x.get('id','')) for x in spans):fail('Invalid Kobo position ID: '+name)
    return {'passed':not failures,'failures':failures,'documents_compared':docs,'paragraphs_compared':paras,
            'non_whitespace_characters_compared':chars,'binary_assets_preserved':assets,'repaired_xml_documents':repairs,
            'safe_svg_raster_wrapper_changes':raster_repairs,
            'spine_documents':len(spine(new)),'toc_entries':len(toc(new)),'kobo_positions':markers,
            'additional_reference_checks':inspection['additional_reference_checks'],
            'sha256':hashlib.sha256(Path(args.output).read_bytes()).hexdigest(),
            'note':'EPUBCheck and visual review are separate required gates.'}


def emit(result,path=None):
    value=json.dumps(result,ensure_ascii=False,indent=2)
    if path:
        out=Path(path);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(value,encoding='utf-8')
        print(json.dumps({'report':str(out.resolve()),'passed':result.get('passed'),'files':result.get('files')},ensure_ascii=False))
    else:print(value)


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('audit');a.add_argument('input');a.add_argument('--report')
    a=sub.add_parser('unpack');a.add_argument('input');a.add_argument('destination');a.add_argument('--report')
    a=sub.add_parser('pack');a.add_argument('source');a.add_argument('output');a.add_argument('--normalize-xhtml',action='store_true');a.add_argument('--report')
    def css_length(value,percent=False):
        units='px|em|rem|%' if percent else 'px|em|rem'
        if not re.fullmatch(r'\d+(?:\.\d+)?(?:'+units+r')',value):
            raise argparse.ArgumentTypeError('Use an explicit CSS length, such as 42px, 2em, or 9.35% for social portraits.')
        return value
    a=sub.add_parser('finalize');a.add_argument('input');a.add_argument('--output');a.add_argument('--chat-avatar-size',type=css_length);a.add_argument('--social-avatar-width',type=lambda v:css_length(v,True));a.add_argument('--report')
    a=sub.add_parser('verify');a.add_argument('original');a.add_argument('output');a.add_argument('--baseline');a.add_argument('--path-map');a.add_argument('--expected-toc');a.add_argument('--report')
    args=p.parse_args()
    try:
        result=audit(Book(args.input)) if args.command=='audit' else globals()[args.command](args)
        emit(result,getattr(args,'report',None))
        if result.get('passed') is False:return 1
        return 0
    except (ValueError,KeyError,etree.XMLSyntaxError,zipfile.BadZipFile,ImportError) as exc:
        print(json.dumps({'error':str(exc)},ensure_ascii=False),file=__import__('sys').stderr);return 2


if __name__=='__main__':raise SystemExit(main())
