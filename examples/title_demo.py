#!/usr/bin/env python3
"""Make a synthetic EPUB fixture and exercise the v2.1 title-proportion repair."""
from __future__ import annotations

import argparse
import base64
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from kobo_title_proportion import fix, gate, inventory

TARGET = "OEBPS/chapter-demo.xhtml"
IMAGE_PATH = "OEBPS/ornament.png"
TITLE = "第一章：沿着有风的小径走到拐角"
ROW = ".bookcrafter-kindle-title-row"
WIDTH, HEIGHT = 176, 128


def make_icon():
    im = Image.new("RGB", (WIDTH, HEIGHT), "#e8eee7")
    d = ImageDraw.Draw(im)
    d.line([(20, 99), (69, 43), (108, 85), (128, 61), (156, 99)], fill="#35655f", width=5)
    d.ellipse((126, 18, 148, 40), fill="#d89c5b")
    stream = io.BytesIO()
    im.save(stream, format="PNG")
    return stream.getvalue()


def make_epub(path):
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""
    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="book-id" version="3.0" xml:lang="zh-CN">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>自制章首排版样本</dc:title><dc:language>zh-CN</dc:language><dc:identifier id="book-id">urn:example:kobo-title-fixture</dc:identifier>
<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>
<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="chapter" href="chapter-demo.xhtml" media-type="application/xhtml+xml"/>
<item id="plain" href="ordinary.xhtml" media-type="application/xhtml+xml"/>
<item id="art" href="ornament.png" media-type="image/png"/></manifest>
<spine><itemref idref="chapter"/><itemref idref="plain"/></spine></package>"""
    nav = f"""<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN" xml:lang="zh-CN">
<head><title>目录</title></head><body><nav epub:type="toc" id="toc"><h1>目录</h1><ol><li><a href="chapter-demo.xhtml">{TITLE}</a></li><li><a href="ordinary.xhtml">普通正文</a></li></ol></nav></body></html>"""
    chapter = f"""<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN" xml:lang="zh-CN"><head><title>{TITLE}</title></head><body><h2><span class="bookcrafter-kindle-title-row" style="white-space:nowrap; width:auto"><img class="bookcrafter-chapter-sticker" alt="" aria-hidden="true" src="ornament.png" width="{WIDTH}" height="{HEIGHT}" style="width:{WIDTH}px !important; height:{HEIGHT}px !important;"/><span class="chapter-title-name" style="font-size:1.25em; white-space:nowrap">{TITLE}</span></span></h2><p>早晨起了风，石板上的水顺着缝隙流向树根。</p></body></html>"""
    plain = """<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN" xml:lang="zh-CN"><head><title>普通正文</title></head><body><p>这是另一个页面，用来检查非目标文档是否保持不变。</p></body></html>"""
    with ZipFile(path, "x", ZIP_DEFLATED) as z:
        z.writestr("mimetype","application/epub+zip",compress_type=ZIP_STORED)
        for name, data in (
            ("META-INF/container.xml", container), ("OEBPS/package.opf", opf),
            ("OEBPS/nav.xhtml", nav), (TARGET, chapter), ("OEBPS/ordinary.xhtml", plain),
            (IMAGE_PATH, make_icon()),
        ):
            z.writestr(name,data)


def chapter_document(path, font_family, fontsize):
    with ZipFile(path) as z:
        page = z.read(TARGET).decode()
        image = base64.b64encode(z.read(IMAGE_PATH)).decode("ascii")
    local = page.replace('src="ornament.png"', 'src="data:image/png;base64,'+image+'"')
    css = "body{margin:24px;color:#263b3a;background:#fff;font-family:"+font_family+f";font-size:{fontsize}px;" + "line-height:1.55}h2{margin:0 0 16px;font-size:1.10em;font-weight:700}p{margin:0}"
    return local.replace("</head>","<style>"+css+"</style></head>")


def visual_review(before, after, out, chromium):
    from playwright.sync_api import sync_playwright
    measurements = []
    with sync_playwright() as p:
        opts = {"headless": True}
        if chromium:
            opts["executable_path"] = chromium
        browser = p.chromium.launch(**opts)
        ctx = browser.new_context(java_script_enabled=False, viewport={"width":392,"height":300})
        ctx.route("**/*", lambda route: route.abort())
        page = ctx.new_page()
        screenshots = []
        for book in (before,after):
            page.set_content(chapter_document(book,"sans-serif",17),wait_until="load")
            screenshots.append(Image.open(io.BytesIO(page.screenshot(type="png"))).convert("RGB"))
        composite = Image.new("RGB",(sum(i.width for i in screenshots)+16,300),"#d9e4df")
        composite.paste(screenshots[0],(0,0))
        composite.paste(screenshots[1],(screenshots[0].width+16,0))
        composite.save(out/"title-proportion-demo.png",optimize=True)
        for w,h in [(392,640),(520,760),(680,900)]:
            for family,fs in [("serif",16),("sans-serif",22),("monospace",28)]:
                page.set_viewport_size({"width":w,"height":h})
                page.set_content(chapter_document(after,family,fs),wait_until="load")
                v = page.locator(ROW).evaluate("""(row) => {
                  const [img, text] = row.children;
                  const r = row.getBoundingClientRect(), i = img.getBoundingClientRect(), t = text.getBoundingClientRect();
                  const isVisible = e => getComputedStyle(e).visibility === "visible";
                  const fit = Boolean(img.complete && img.naturalWidth && isVisible(img) && isVisible(text) &&
                    i.left >= r.left - 1 && t.right <= r.right + 1 && i.right <= t.left + 1 &&
                    i.top >= r.top - 1 && t.top >= r.top - 1 && i.bottom <= r.bottom + 1 &&
                    t.bottom <= r.bottom + 1 && text.scrollWidth <= text.clientWidth + 1 &&
                    document.querySelector("p").getBoundingClientRect().top >= r.bottom - 1);
                  return {row:r.width,image:i.width,height:i.height,title:t.width,title_height:t.height,
                          gap:Math.max(0,t.left-i.right),natural:[img.naturalWidth,img.naturalHeight],fit};
                }""")
                v.update(viewport=[w,h],font_family=family,font_size=fs)
                measurements.append(v)
        browser.close()
    review = inventory(after)
    review["pages"][0].update(decision="reviewed",evidence="测量来自自制样本的离线 Chromium 渲染。",
        groups=[dict(index=1,selector=ROW,decision="visual_pass",evidence="实际 DOM 测量与离线截图；非 Kobo 实机。",measurements=measurements)])
    review["pages"][1].update(decision="none",evidence="自制样本的普通正文，不含章首装饰图。")
    checked = gate(after,review)
    if checked["status"] != "PASS":
        raise RuntimeError(checked)
    (out/"title-review.json").write_text(json.dumps(review,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return dict(layout_gate=checked["status"],measured_combinations=len(measurements),device_tested=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output_directory",type=Path)
    p.add_argument("--preview",action="store_true",help="Measure layouts and render previews with Playwright and Chromium.")
    p.add_argument("--chromium",default=None,help="Optional path to an installed Chromium executable.")
    args = p.parse_args()
    out = args.output_directory
    out.mkdir(parents=True,exist_ok=False)
    before,after = out/"before.epub",out/"after.epub"
    make_epub(before)
    old = inventory(before)["pages"][0]["recognized"][0]
    change = fix(before,after,[TARGET])
    new = inventory(after)["pages"][0]["recognized"][0]
    with ZipFile(before) as a, ZipFile(after) as b:
        assert b.namelist()==a.namelist() and b.testzip() is None
        changed = [n for n in a.namelist() if a.read(n)!=b.read(n)]
        assert changed==[TARGET] and a.read(IMAGE_PATH)==b.read(IMAGE_PATH)
    summary = dict(fixture="synthetic",before=old["width"],after=new["width"],
        changed_members=changed,initial_status=change["status"],device_tested=False)
    if args.preview:
        summary.update(visual_review(before,after,out,args.chromium))
    (out/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
