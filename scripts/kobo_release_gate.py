#!/usr/bin/env python3
"""v2.2: strict release gate. Run actual validators on the exact candidate.
An absent dependency, timeout, nonzero exit, malformed JSON, unexpected status,
missing review or changed hash blocks publication. No override/force option.
"""
from __future__ import annotations
import argparse, importlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from kobo_image_format_gate import sha_file

HERE=Path(__file__).resolve().parent
REQUIRED={
 'image_format':('kobo_image_format_gate.py','PASS'),
 'legacy_font_image':('kobo_font_image_integrity.py','PASS'),
 'decode':('kobo_decode_gate.py','PASS'),
 'structure':('audit_epub.py',True),
 'cover':('kobo_cover_page.py','OK'),
 'language':('kobo_chinese_language.py',('OK','NON_CHINESE')),
 'content':('kobo_content_gate.py','PASS'),
 'title':('kobo_title_proportion.py','PASS'),
}
def preflight():
    errors=[]
    for name in ('PIL','lxml.etree','tinycss2'):
        try:importlib.import_module(name)
        except Exception as exc:errors.append(f'{name}: {type(exc).__name__}: {exc}')
    for script,_ in REQUIRED.values():
        if not (HERE/script).is_file():errors.append('Missing validator: '+script)
    for script in ('kobo_embedded_css.py','kobo_repair_workflow.py'):
        if not (HERE/script).is_file():errors.append('Missing repair workflow: '+script)
    return {'status':'BLOCKED' if errors else 'PASS','errors':errors,'python':sys.executable}
def invoke(script,args,expected):
    """Require both successful process execution and exact, well-formed evidence."""
    try:
        run=subprocess.run([sys.executable,str(HERE/script),*map(str,args)],capture_output=True,text=True,timeout=600,check=False)
        try:report=json.loads(run.stdout)
        except Exception:report=None
        if not isinstance(report,dict):
            return {'status':'BLOCKED','exit_code':run.returncode,'error':'Missing or invalid validator JSON','stderr':run.stderr[-2000:]}
        actual=report.get('structure_passed') if expected is True else report.get('status')
        good=actual in expected if isinstance(expected,tuple) else actual is expected if expected is True else actual==expected
        # Defend against success-shaped payloads containing explicit errors.
        if report.get('error') or report.get('errors'):good=False
        if script=='kobo_font_image_integrity.py' and (report.get('raster_issues') or report.get('parse_errors')):good=False
        return {'status':'PASS' if run.returncode==0 and good else 'BLOCKED',
                'exit_code':run.returncode,'reported_status':actual,'report':report,
                **({'stderr':run.stderr[-2000:]} if run.stderr.strip() else {})}
    except Exception as exc:return {'status':'BLOCKED','error':f'{type(exc).__name__}: {exc}'}
def text_compare(source,candidate):
    """Compare per-spine text, tolerating layout whitespace and cover-only insertion/move."""
    from audit_epub import manifest,visible_text
    from zipfile import ZipFile
    with ZipFile(source) as old,ZipFile(candidate) as new:
        _,_,s=manifest(old);_,_,d=manifest(new)
        original=[re.sub(r'\s+','',x) for x in visible_text(old,s)]
        final=[re.sub(r'\s+','',x) for x in visible_text(new,d)]
        counts_ok=len(d)==len(s) or (len(d)==len(s)+1 and not final[0])
        valid=counts_ok and [x for x in original if x]==[x for x in final if x]
    return {'status':'PASS' if valid else 'BLOCKED','source_pages':len(s),'candidate_pages':len(d),
            'scope':'Per-spine non-whitespace text and page-count check; ordered images, metadata and layout require the other acceptance steps.'}
def check(candidate,source,content_ledger,title_ledger):
    result={'gate':'release-v2.2','status':'BLOCKED','file':str(candidate),'sha256':None,'source_sha256':None,'checks':{},'errors':[],'output':None,'device_validation':'NOT VERIFIED'}
    try:
        candidate,source=Path(candidate),Path(source)
        result['sha256']=sha_file(candidate);result['source_sha256']=sha_file(source)
        if candidate.resolve()==source.resolve():raise ValueError('Source and working candidate must be separate files')
        # Image scan runs first even when some old CSS dependency is unavailable.
        script,expected=REQUIRED['image_format']
        im=invoke(script,['scan',candidate],expected);result['checks']['image_format']=im
        if im['status']!='PASS' or im.get('report',{}).get('sha256')!=result['sha256']:
            result['errors'].append('Image gate failed or report hash mismatch');return result
        pf=preflight();result['checks']['preflight']=pf
        if pf['status']!='PASS':
            result['errors'].append('Missing dependency or validator; no delivery');return result
        params={'legacy_font_image':['scan',candidate],'decode':['scan',candidate],
                'structure':[candidate],'cover':['scan',candidate],'language':['scan',candidate],
                'content':['gate',candidate,content_ledger],'title':['gate',candidate,title_ledger]}
        for key,args in params.items():
            script,expected=REQUIRED[key];r=invoke(script,args,expected);result['checks'][key]=r
            if r['status']!='PASS':result['errors'].append(key+' gate blocked')
        tc=text_compare(source,candidate);result['checks']['source_text']=tc
        if tc['status']!='PASS':result['errors'].append('Source text/spine comparison blocked')
        if sha_file(candidate)!=result['sha256'] or sha_file(source)!=result['source_sha256']:
            result['errors'].append('Source or candidate changed during validation')
        if not result['errors']:result['status']='PASS'
    except Exception as exc:result['errors'].append(f'{type(exc).__name__}: {exc}')
    return result
def release(candidate,source,content_ledger,title_ledger,output):
    result=check(candidate,source,content_ledger,title_ledger);tmp=None
    if result['status']!='PASS':return result
    try:
        candidate,output=Path(candidate),Path(output)
        if output.exists() or output.resolve() in {candidate.resolve(),Path(source).resolve()}:
            raise ValueError('Refusing to overwrite existing output or source')
        if not output.name.lower().endswith('.kepub.epub'):raise ValueError('Final output must use .kepub.epub')
        output.parent.mkdir(parents=True,exist_ok=True)
        fd,temp=tempfile.mkstemp(prefix='.kobo-release-',suffix='.epub',dir=output.parent);os.close(fd);tmp=Path(temp)
        shutil.copyfile(candidate,tmp)
        if sha_file(tmp)!=result['sha256'] or sha_file(candidate)!=result['sha256']:
            raise ValueError('Candidate changed after validation')
        os.link(tmp,output) # atomic, no overwrite even if destination appears concurrently
        result['output']=str(output)
    except Exception as exc:result['status']='BLOCKED';result['errors'].append(f'{type(exc).__name__}: {exc}')
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)
    return result
def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    s.add_parser('preflight')
    for cmd in ['check','release']:
        a=s.add_parser(cmd);a.add_argument('candidate');a.add_argument('--source',required=True)
        a.add_argument('--content-ledger',required=True);a.add_argument('--title-ledger',required=True)
        if cmd=='release':a.add_argument('--output',required=True)
    a=p.parse_args()
    if a.cmd=='preflight':r=preflight()
    elif a.cmd=='check':r=check(a.candidate,a.source,a.content_ledger,a.title_ledger)
    else:r=release(a.candidate,a.source,a.content_ledger,a.title_ledger,a.output)
    print(json.dumps(r,ensure_ascii=False,indent=2));return 0 if r['status']=='PASS' else 1
if __name__=='__main__':raise SystemExit(main())
