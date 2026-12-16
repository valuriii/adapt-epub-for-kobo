#!/usr/bin/env python3
"""v2.1: explicit title-decoration review, targeted BookCrafter repair, bound ledger.
The scan is deliberately narrow; CSS/DOM visual review of all other templates is mandatory.
"""
import argparse
from copy import copy
import hashlib
import html
import io
import json
import math
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile
from lxml import etree as E
from PIL import Image
from tinycss2 import parse_declaration_list, serialize
from kobo_large_image import spine

ROW = 'bookcrafter-kindle-title-row'
NUMBER_ROW = 'bookcrafter-title-decoration-layout'
NUMBER_TITLE = 'chapter-title-number'
STICKER = 'bookcrafter-chapter-sticker'
TITLE = 'chapter-title-name'
PATTERN = re.compile(r'(<span class="(?:bookcrafter-kindle-title-row|bookcrafter-title-decoration-layout)"[^>]*>)(<img[^>]*?/>)(<span class="(?:chapter-title-name|chapter-title-number)"[^>]*>)')
ROW_STYLE = {'display':'block !important','width':'100% !important','box-sizing':'border-box !important','white-space':'normal !important','overflow-wrap':'break-word','word-wrap':'break-word','line-height':'1.2 !important'}
IMG_STYLE = {'display':'inline-block !important','width':'25% !important','max-width':'25% !important','height':'auto !important','margin':'0 3% 0 0 !important','vertical-align':'middle !important','box-sizing':'border-box !important','float':'none !important'}
TITLE_STYLE = {'display':'inline-block !important','width':'72% !important','max-width':'72% !important','box-sizing':'border-box !important','white-space':'normal !important','overflow-wrap':'break-word','word-wrap':'break-word','vertical-align':'middle !important','float':'none !important','word-break':'normal'}


def digest(path):
    with open(path,'rb') as f:
        h=hashlib.sha256()
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def parse(data):
    return E.fromstring(data, E.XMLParser(resolve_entities=False,no_network=True))


def rows(root):
    return root.xpath('//*[contains(concat(" ",normalize-space(@class)," "), $token) or (contains(concat(" ",normalize-space(@class)," "), $num) and .//*[contains(concat(" ",normalize-space(@class)," "), $sticker)] and not(.//*[contains(concat(" ",normalize-space(@class)," "), $token)]))]', token=' '+ROW+' ',num=' '+NUMBER_ROW+' ',sticker=' '+STICKER+' ')


def cls(el, name):
    return name in (el.get('class') or '').split()


def declarations(el):
    result={}
    for d in parse_declaration_list(el.get('style',''),skip_comments=True,skip_whitespace=True):
        if d.type=='declaration' and (d.lower_name not in result or d.important or not result[d.lower_name][1]):
            result[d.lower_name]=(serialize(d.value).strip(),d.important)
    return {k:v[0] for k,v in result.items()}


def px(v):
    m=re.fullmatch(r'(\d+(?:\.\d+)?)px',v or '')
    return float(m[1]) if m else None


def inspect_row(row,z,page):
    # Strict structure for automatic edits; all recognized rows still need review.
    r={'shape':'manual','risk':'manual_structure_review'}
    if len(row)!=2 or any(not isinstance(x.tag,str) for x in row):return r
    im,t=row
    target=TITLE if cls(row,ROW) else NUMBER_TITLE
    if E.QName(im).localname!='img' or not cls(im,STICKER) or E.QName(t).localname!='span' or not cls(t,target):return r
    r['shape']='bookcrafter_image_title';r['template']=ROW if cls(row,ROW) else NUMBER_ROW;r['title']=''.join(t.itertext());r['src']=im.get('src')
    d=declarations(im);td=declarations(t);rd=declarations(row)
    r.update(width=d.get('width'),height=d.get('height'),row_white_space=rd.get('white-space'),title_white_space=td.get('white-space'))
    p=urlsplit(im.get('src',''))
    ref=posixpath.normpath(posixpath.join(posixpath.dirname(page),unquote(p.path)))
    if p.scheme or p.netloc or not p.path or p.query or p.fragment or ref.startswith('../') or ref not in z.namelist():
        r['risk']='unresolved_image';return r
    try:
        with Image.open(io.BytesIO(z.read(ref))) as image:
            r['natural']=[image.width,image.height];image.verify()
    except Exception:
        r['risk']='unreadable_image';return r
    r['risk']='fixed_geometry_review' if px(d.get('width')) or px(d.get('height')) or rd.get('white-space')=='nowrap' or td.get('white-space')=='nowrap' else 'visual_proportion_review'
    return r


def inventory(epub):
    out={'sha256':digest(epub),'pages':[]}
    with ZipFile(epub) as z:
        for position,p in enumerate(spine(z),1):
            rec={'position':position,'page':p,'recognized':[],'warning':None,'decision':'pending','evidence':'','groups':[]}
            try:
                x=parse(z.read(p));rec['recognized']=[dict(inspect_row(r,z,p),index=i) for i,r in enumerate(rows(x),1)]
            except Exception as e:rec['warning']=str(e)
            out['pages'].append(rec)
    return out


def number(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)


def measurements_ok(ms,decision):
    if not isinstance(ms,list):return False
    combos=set();viewports=set();fonts=set();sizes=set();font_pairs=set()
    for m in ms:
        if not isinstance(m,dict):return False
        vp=m.get('viewport');f=m.get('font_family');size=m.get('font_size')
        if not isinstance(vp,list) or len(vp)!=2 or not all(number(v) and v>0 for v in vp) or not isinstance(f,str) or not f.strip() or not number(size) or size<=0:return False
        vals=[m.get(k) for k in ('row','image','height','title','gap','title_height')]
        if not all(number(v) for v in vals):return False
        w,i,h,t,g,th=vals
        n=m.get('natural')
        if not isinstance(n,list) or len(n)!=2 or not all(number(v) and v>0 for v in n):return False
        if min(w,i,h,t,th)<=0 or g<0 or i+t+g>w+1 or m.get('fit') is not True or abs((i/h)/(n[0]/n[1])-1)>.02:return False
        # Screening heuristic, not an aesthetic verdict. Intentional proportions need evidence.
        if decision=='visual_pass' and i/w>.35:return False
        combos.add((tuple(vp),f,size));viewports.add(tuple(vp));fonts.add(f);sizes.add(size);font_pairs.add((f,size))
    return len(combos)>=9 and len(viewports)>=3 and len(fonts)>=3 and len(sizes)>=3


def gate(epub,ledger):
    current=inventory(epub);errors=[]
    if ledger.get('sha256')!=current['sha256']:errors.append('EPUB hash mismatch; regenerate title inventory')
    rr=ledger.get('pages',[])
    if not isinstance(rr,list):rr=[]
    if len(rr)!=len(current['pages']):errors.append('Incomplete spine coverage')
    for i,e in enumerate(current['pages']):
        r=rr[i] if i<len(rr) and isinstance(rr[i],dict) else {}; label=f"{e['position']}: {e['page']}"
        if (r.get('position'),r.get('page'))!=(e['position'],e['page']):errors.append(label+': page mismatch');continue
        if e['warning']:errors.append(label+': scan error');continue
        d=r.get('decision');evidence=r.get('evidence','');groups=r.get('groups')
        if not isinstance(evidence,str) or not evidence.strip() or d not in {'none','reviewed'}:errors.append(label+': unresolved title classification');continue
        if any(x['risk'] in {'unresolved_image','unreadable_image'} for x in e['recognized']):errors.append(label+': unresolved title image');continue
        if d=='none':
            if e['recognized'] or groups!=[]:errors.append(label+': recognized title cannot be marked none')
            continue
        if not isinstance(groups,list) or not groups:errors.append(label+': missing title groups');continue
        ids=[]
        for g in groups:
            if not isinstance(g,dict):errors.append(label+': invalid group');continue
            idx=g.get('index');desc=g.get('evidence','');decision=g.get('decision');selector=g.get('selector','')
            if not isinstance(idx,int) or isinstance(idx,bool) or idx<1 or idx in ids or not isinstance(selector,str) or not selector.strip():errors.append(label+': invalid group identity');continue
            ids.append(idx)
            if decision not in {'visual_pass','intentional_proportion'} or not isinstance(desc,str) or not desc.strip() or not measurements_ok(g.get('measurements'),decision):errors.append(label+f': unresolved visual group {idx}')
            elif idx<=len(e['recognized']) and e['recognized'][idx-1].get('natural') and any(m['natural']!=e['recognized'][idx-1]['natural'] for m in g['measurements']):errors.append(label+f': natural dimensions mismatch for group {idx}')
        if not set(range(1,len(e['recognized'])+1)).issubset(ids):errors.append(label+': missing recognized title group')
    return {'status':'BLOCKED' if errors else 'PASS','pages':len(current['pages']),'errors':errors,'scope':'Ledger and measured geometry checks only; verify visual evidence independently. Not a Kobo renderer.'}


def rewrite_style(tag,changes):
    m=re.search(r'\bstyle="([^"]*)"',tag)
    if not m:raise ValueError('Missing explicit inline style')
    ds=parse_declaration_list(html.unescape(m[1]),skip_comments=True,skip_whitespace=True)
    if any(d.type!='declaration' for d in ds):raise ValueError('Complex inline style; review manually')
    old=[f'{d.name}:{serialize(d.value).strip()}'+(' !important' if d.important else '') for d in ds if d.lower_name not in changes]
    new='; '.join(old+[f'{k}:{v}' for k,v in changes.items()])+';'
    return tag[:m.start(1)]+html.escape(new,quote=True)+tag[m.end(1):]


def patch_page(data,z,page):
    x=parse(data);rr=rows(x)
    if len(rr)!=1:raise ValueError('Only one exact title row per selected page is supported')
    r=rr[0];rec=inspect_row(r,z,page)
    if rec['shape']!='bookcrafter_image_title' or rec['risk']!='fixed_geometry_review':raise ValueError('Not the reviewed fixed-size BookCrafter pattern')
    im,t=r;w=px(rec['width']);h=px(rec['height']);n=rec.get('natural')
    if not (w and h and n and abs((w/h)/(n[0]/n[1])-1)<=.02 and im.get('aria-hidden')=='true' and im.get('alt')==''):
        raise ValueError('Not a confirmed decorative image with natural aspect ratio')
    if any((k in declarations(el) and not all(v=='none' or re.fullmatch(r'0(?:\.0+)?(?:px|em|rem|%)?',v) for v in declarations(el)[k].split()) ) for el in (r,im,t) for k in ('padding','border')):
        raise ValueError('Nonzero padding or border; manual repair needed')
    def sub(m):
        a,b,c=m.groups()
        b=re.sub(r'\s(?:width|height)="\d+(?:\.\d+)?"','',b)
        return rewrite_style(a,ROW_STYLE)+rewrite_style(b,IMG_STYLE)+rewrite_style(c,TITLE_STYLE)
    text=data.decode('utf-8');new,count=PATTERN.subn(sub,text)
    if count!=1:raise ValueError('Lexical pattern differs; manual repair needed')
    y=parse(new.encode());rr2=rows(y)
    if len(rr2)!=1 or len(rr2[0])!=2:raise ValueError('Unexpected changed structure')
    for a,b in zip([r,*r],[rr2[0],*rr2[0]]):
        b.attrib.clear();b.attrib.update(a.attrib)
    if E.tostring(x)!=E.tostring(y):raise ValueError('Non-target DOM changed')
    return new.encode()


def fix(src,dst,selected):
    if not selected or len(selected)!=len(set(selected)):raise ValueError('Select distinct reviewed pages explicitly')
    if Path(dst).exists() or Path(src).resolve()==Path(dst).resolve():raise ValueError('Refusing to overwrite input or existing output')
    with ZipFile(src) as z:
        if not set(selected).issubset(spine(z)):raise ValueError('Selected page not in spine')
        changes={p:patch_page(z.read(p),z,p) for p in selected}
        created=False
        try:
            with ZipFile(dst,'x') as out:
                created=True
                for info in z.infolist():out.writestr(copy(info),changes.get(info.filename,z.read(info.filename)))
            with ZipFile(dst) as out:
                if out.testzip() is not None or out.namelist()!=z.namelist() or spine(out)!=spine(z):raise ValueError('Archive integrity check failed')
                if any(out.read(p)!=changes.get(p,z.read(p)) for p in z.namelist()):raise ValueError('Unexpected byte changes')
        except Exception:
            if created and Path(dst).exists():Path(dst).unlink()
            raise
    return {'modified_pages':len(changes),'pages':list(changes),'output':str(dst),'status':'REVIEW_REQUIRED'}


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    for cmd in ('scan','inventory'):s.add_parser(cmd).add_argument('epub')
    g=s.add_parser('gate');g.add_argument('epub');g.add_argument('ledger')
    f=s.add_parser('fix');f.add_argument('epub');f.add_argument('output');f.add_argument('--reviewed-page',action='append',required=True)
    a=p.parse_args()
    if a.cmd in {'scan','inventory'}:result=inventory(a.epub)
    elif a.cmd=='gate':result=gate(a.epub,json.loads(Path(a.ledger).read_text(encoding='utf-8')))
    else:result=fix(a.epub,a.output,a.reviewed_page)
    print(json.dumps(result,ensure_ascii=False,indent=2));return int(result.get('status')=='BLOCKED')

if __name__=='__main__':raise SystemExit(main())
