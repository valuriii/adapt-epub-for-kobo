#!/usr/bin/env python3
"""Start each input independently, run repairable image/decoding fixes and rescan.
The produced files are private work candidates, never released KEPUBs.
"""
from __future__ import annotations
import argparse,json,sys,tempfile,shutil
from pathlib import Path
from kobo_release_gate import preflight,invoke,text_compare
from kobo_image_format_gate import sha_file

def prepare(source,root):
    source=Path(source).resolve()
    directory=Path(tempfile.mkdtemp(prefix='book-',dir=root))
    candidate=source
    report={'source':str(source),'work_dir':str(directory),'source_sha256':sha_file(source),
            'status':'BLOCKED','candidate':None,'checks':{},'next_steps':[]}
    checks=report['checks']
    def run(key,script,args,expected='PASS'):
        r=invoke(script,args,expected);checks[key]=r
        return r
    first=run('source_image','kobo_image_format_gate.py',['scan',source])
    if first['status']!='PASS':
        target=directory/'01-image-repaired.epub'
        fixed=run('image_fix','kobo_image_format_gate.py',['fix',candidate,target])
        if fixed['status']=='PASS' and target.is_file():candidate=target
        else:report['next_steps'].append('Resolve image-format errors and rerun scan/fix.')
    decode=run('source_decode','kobo_decode_gate.py',['scan',candidate])
    if decode['status']!='PASS':
        target=directory/'02-decode-repaired.epub'
        fixed=run('decode_fix','kobo_decode_gate.py',['fix',candidate,target])
        if fixed['status']=='PASS' and target.is_file():candidate=target
        else:report['next_steps'].append('Inspect decode errors; perform targeted manual repair, then rescan.')
    # Cover/navigation and language are also repairable, not terminal conditions.
    for key,script,repairable,expected,fix,verify in [
        ('cover','kobo_cover_page.py',{'REPAIR_NAV','INSERT_EXISTING','MOVE_EXISTING','ADD_COVER'},'OK',
         __import__('kobo_cover_page').make_fix,__import__('kobo_cover_page').verify),
        ('language','kobo_chinese_language.py',{'NEEDS_FIX'},('OK','NON_CHINESE'),
         __import__('kobo_chinese_language').change,__import__('kobo_chinese_language').verify),
    ]:
        result=run('initial_'+key,script,['scan',candidate],expected)
        if result.get('reported_status') in repairable:
            target=directory/('03-'+key+'-repaired.epub')
            try:
                repair_result=fix(candidate,target); verified=verify(candidate,target)
                recheck=run(key+'_postfix',script,['scan',target],expected)
                if recheck['status']!='PASS':raise ValueError('Repair verification scan did not pass')
                checks[key+'_fix']={'status':'PASS','report':repair_result,'verification':verified}
                candidate=target
            except Exception as e:
                checks[key+'_fix']={'status':'BLOCKED','error':f'{type(e).__name__}: {e}'}
    # Other scans proceed even if a repair failed. Do not confuse this with final release.
    if candidate==source:
        candidate=directory/'03-work-copy.epub';shutil.copyfile(source,candidate)
    for key,script,args,expected in [
        ('candidate_image','kobo_image_format_gate.py',['scan',candidate],'PASS'),
        ('candidate_decode','kobo_decode_gate.py',['scan',candidate],'PASS'),
        ('legacy_font_image','kobo_font_image_integrity.py',['scan',candidate],'PASS'),
        ('structure','audit_epub.py',[candidate],True),
        ('cover','kobo_cover_page.py',['scan',candidate],'OK'),
        ('language','kobo_chinese_language.py',['scan',candidate],('OK','NON_CHINESE')),
    ]:
        if run(key,script,args,expected)['status']!='PASS':
            report['next_steps'].append('Resolve '+key+' findings and rerun the corresponding gate.')
    checks['source_text']=text_compare(source,candidate)
    if checks['source_text']['status']!='PASS':
        report['next_steps'].append('Resolve source text/spine mismatch.')
    if sha_file(source)!=report['source_sha256']:raise ValueError('Source modified')
    report['candidate']=str(candidate);report['candidate_sha256']=sha_file(candidate)
    if checks['candidate_image'].get('report',{}).get('sha256')!=report['candidate_sha256']:
        report['next_steps'].append('Candidate image report hash mismatch.')
    report['status']='READY_FOR_LAYOUT_REVIEW' if not report['next_steps'] else 'REPAIR_REQUIRED'
    report['next_steps'].append('Continue per-page layout classification, KEPUB conversion, visual review, final gate and release; not a finished book.')
    (directory/'repair-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report

def batch(sources,root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    pf=preflight();results=[]
    if pf['status']!='PASS':return {'status':'BLOCKED','preflight':pf,'books':[]}
    for source in sources:
        try:results.append(prepare(source,root))
        except Exception as e:results.append({'source':str(source),'status':'REPAIR_REQUIRED','error':f'{type(e).__name__}: {e}'})
    return {'status':'READY_FOR_LAYOUT_REVIEW' if all(r['status']=='READY_FOR_LAYOUT_REVIEW' for r in results) else 'REPAIR_REQUIRED','preflight':pf,'books':results}

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('sources',nargs='+');a.add_argument('--work-dir',required=True)
    p=a.parse_args();r=batch(p.sources,p.work_dir)
    print(json.dumps(r,ensure_ascii=False,indent=2));return 0 if r['status']=='READY_FOR_LAYOUT_REVIEW' else 1

if __name__=='__main__':raise SystemExit(main())
