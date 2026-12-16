#!/usr/bin/env python3
"""Optional Chromium geometry smoke test for page-local portrait and non-front art repairs.

This is a viewport approximation, NOT Kobo firmware rendering. Installs:
  python -m pip install playwright
  python -m playwright install chromium
Example:
  python scripts/kobo_page_preview.py book.kepub.epub --page OEBPS/text/ins1.xhtml
"""
import argparse
import base64
import json
import mimetypes
import posixpath
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from kobo_svg_art import xml, X, _in_epub

VIEWPORTS=[(570,750),(600,800),(750,570)]

def _html(z,name):
    root=xml(z.read(name))
    head=root.find(X('head'))
    # Flatten in-book stylesheet and image links for an offline browser preview.
    for el in list(root.iter()):
        if el.tag==X('link') and el.get('rel')=='stylesheet':
            dest=_in_epub(name,el.get('href',''))
            if dest and dest in z.namelist():
                st=etree.Element(X('style'));st.text=z.read(dest).decode('utf-8-sig')
                el.getparent().replace(el,st)
        if el.tag==X('img'):
            dest=_in_epub(name,el.get('src',''))
            if dest and dest in z.namelist():
                t=mimetypes.guess_type(dest)[0] or 'application/octet-stream'
                el.set('src','data:'+t+';base64,'+base64.b64encode(z.read(dest)).decode('ascii'))
    return etree.tostring(root,encoding='unicode',method='html')

def inspect(epub,pages,viewports=VIEWPORTS,chromium=None):
    try:from playwright.sync_api import sync_playwright
    except ImportError as e:raise RuntimeError('Missing optional playwright dependency') from e
    result=[]
    with ZipFile(epub) as z, sync_playwright() as p:
        args={'headless':True}
        if chromium:args['executable_path']=chromium
        browser=p.chromium.launch(**args)
        try:
            for name in pages:
                if name not in z.namelist():raise ValueError('Missing XHTML page '+name)
                html=_html(z,name)
                for w,h in viewports:
                    page=browser.new_page(viewport={'width':w,'height':h},device_scale_factor=1,java_script_enabled=False)
                    try:
                        page.route('**/*',lambda route:route.abort())
                        page.set_content(html,wait_until='load')
                        info=page.evaluate('''() => {
                          const el=document.querySelector('img.kobo-portrait-image, .kobo-single-art img');
                          if(!el) return {error:'No supported patched image'};
                          const r=el.getBoundingClientRect();
                          return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom,
                             naturalWidth:el.naturalWidth,naturalHeight:el.naturalHeight,
                             scrollHeight:document.documentElement.scrollHeight};
                        }''')
                        if 'error' not in info:
                            info.update({'width_limit':w,'height_limit':h})
                            loaded=all(info.get(k,0)>0 for k in ('width','height','naturalWidth','naturalHeight'))
                            info['aspect_error']=abs((info['width']/info['height'])/(info['naturalWidth']/info['naturalHeight'])-1) if loaded else None
                            info['within_page']=(loaded and -1<=info['x'] and -1<=info['y'] and info['right']<=w+1 and info['bottom']<=h+1 and info['scrollHeight']<=h+1)
                            info['center_error_px']=abs(info['x']-(w-info['width'])/2)
                            info['horizontally_centered']=info['center_error_px']<=2
                        result.append({'page':name,'viewport':[w,h],**info})
                    finally:page.close()
        finally:browser.close()
    return {'records':result,'all_within_page':all(x.get('within_page') and x.get('aspect_error',1)<=.01 and x.get('horizontally_centered') for x in result),
            'disclaimer':'Chromium smoke test only; not Kobo firmware pagination or real device verification'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('epub');p.add_argument('--page',action='append',required=True);p.add_argument('--chromium',default=None)
    a=p.parse_args()
    r=inspect(a.epub,a.page,chromium=a.chromium)
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 0 if r['all_within_page'] else 1
if __name__=='__main__':raise SystemExit(main())
