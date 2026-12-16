#!/usr/bin/env python3
"""Read-only risk indicators for vertically shifted EPUB chapter pages.

Not a renderer: a risk flag alone is never proof that a page is shifted.
"""
import argparse
import json
import re
from zipfile import ZipFile
from kobo_svg_art import opf_spine,xml,X,_in_epub

CSS_TOP=re.compile(r'(?<![\w-])(margin-top|padding-top|top|min-height|height|transform)\s*:\s*([^;}]+)',re.I)
NEG_MARGIN=re.compile(r'(?<![\w-])margin(?:-top)?\s*:\s*[^;}]*-\s*\d',re.I)

def audit(epub):
    report=[]
    with ZipFile(epub) as z:
        _,spine=opf_spine(z)
        for i,name in enumerate(spine,1):
            try:
                root=xml(z.read(name));body=root.find(X('body'));head=root.find(X('head'))
                if body is None:raise ValueError('body missing')
                imgs=body.findall('.//'+X('img'))
                text=''.join(body.itertext()).strip()
                kind='text' if text else ('image-only' if imgs else 'other')
                hints=[]
                if body.get('style'):
                    hints+=['body inline '+x[0]+'='+x[1].strip() for x in CSS_TOP.findall(body.get('style'))]
                first=next((c for c in body if isinstance(c.tag,str)),None)
                if first is not None and first.get('style'):
                    hints+=['first-child inline '+x[0]+'='+x[1].strip() for x in CSS_TOP.findall(first.get('style'))]
                css=' '.join((el.text or '') for el in head.findall(X('style'))) if head is not None else ''
                if NEG_MARGIN.search(css):hints.append('inline CSS includes negative margin')
                design_note = ''
                if first is not None and first.get('class'):
                    if re.search(r'(?:toutu|qmp|cover|full|insert)',first.get('class'),re.I):
                        design_note = 'special leading art container: '+first.get('class')
                if hints:report.append({'position':i,'page':name,'type':kind,'risk_hints':hints,'design_note':design_note})
            except Exception as e:
                report.append({'position':i,'page':name,'type':'unreadable','risk_hints':[str(e)]})
    return {'total_spine_pages':len(spine),'pages_with_static_hints':report,
        'interpretation':'仅显示几何风险线索；正常的章节题图不会单独报为风险。仍不能凭此认定某页在 Kobo 上实际下移。'}

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('epub');a=ap.parse_args()
    print(json.dumps(audit(a.epub),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
