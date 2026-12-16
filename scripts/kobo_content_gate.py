#!/usr/bin/env python3
"""v2.0: require explicit full-spine review; never infer visual success from scan alone."""
import argparse, hashlib, json
from pathlib import Path
from zipfile import ZipFile
from kobo_large_image import spine
from kobo_art_content import scan


def inventory(epub):
    digest=hashlib.sha256()
    with open(epub,'rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
    with ZipFile(epub) as z: pages=spine(z)
    report=scan(epub)
    records={r['spine_position']:r for r in report['records']}
    warnings={w['page']:w['reason'] for w in report['warnings']}
    return {'sha256':digest.hexdigest(),'pages':[
        {'position':i,'page':p,'scan':records.get(i), 'warning':warnings.get(p),
         'decision':'pending','evidence':''} for i,p in enumerate(pages,1)]}


def gate(epub,ledger):
    current=inventory(epub); errors=[]
    if ledger.get('sha256')!=current['sha256']:errors.append('EPUB hash mismatch; regenerate inventory')
    rows=ledger.get('pages',[])
    if not isinstance(rows,list):rows=[]
    if len(rows)!=len(current['pages']):errors.append('Incomplete spine coverage')
    for i,expected in enumerate(current['pages']):
        row=rows[i] if i<len(rows) and isinstance(rows[i],dict) else {}
        label=f"{expected['position']}: {expected['page']}"
        if (row.get('position'),row.get('page'))!=(expected['position'],expected['page']):
            errors.append(label+': missing or mismatched page');continue
        decision=row.get('decision'); evidence=row.get('evidence','')
        if decision not in {'ordinary','visual_pass','intentional_whitespace'} or not isinstance(evidence,str) or not evidence.strip():
            errors.append(label+': unresolved review');continue
        if expected['warning']:
            errors.append(label+': scan error; resolve and rescan');continue
        rec=expected['scan']
        if rec and decision=='ordinary':errors.append(label+': recognized artwork cannot be marked ordinary')
        if rec and rec['candidate'] and decision!='intentional_whitespace':
            errors.append(label+': excessive white band unresolved')
    return {'status':'BLOCKED' if errors else 'PASS','errors':errors,'pages':len(current['pages']),
            'scope':'Review ledger completeness only; evidence must be independently verified. Not a rendering or device test.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);s=p.add_subparsers(dest='cmd',required=True)
    s.add_parser('inventory').add_argument('epub');g=s.add_parser('gate');g.add_argument('epub');g.add_argument('ledger')
    a=p.parse_args()
    out=inventory(a.epub) if a.cmd=='inventory' else gate(a.epub,json.loads(Path(a.ledger).read_text(encoding='utf-8')))
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return int(out.get('status')=='BLOCKED')
if __name__=='__main__':raise SystemExit(main())
