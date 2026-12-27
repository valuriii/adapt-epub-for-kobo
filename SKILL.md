---
name: adapt-epub-for-kobo
description: 将无 DRM 的精排 EPUB 适配 Kobo KEPUB，保留正文、字体、目录和特殊版式，修复并校验封面、全页插图及章首图文比例，强制执行图片编码与统一交付门禁。 Adapt
  DRM-free EPUBs for Kobo and verify KEPUB layout, navigation, images, and text preservation.
metadata:
  version: 2.2.3
license: PolyForm-Noncommercial-1.0.0
---

# EPUB 精排转 Kobo v2.2.3

只在副本上工作，不覆盖原书。只有确实需要修复的文件或资源才改动。保留正文、目录结构、定位锚点、作者有意安排的大小和留白、字体、原图以及特殊版式。没有明确故障时，不全书替换图像规则，不统一裁图或压缩。只处理用户有权转换且未受 DRM 保护的文件；不联网获取缺失的书籍资源。

## v2.2 强制工作流程：不通过不交付

先运行 `python scripts/kobo_release_gate.py preflight`，依赖和必需脚本均须通过。独立图片扫描仅需 Pillow，可以在其他依赖缺失时用于诊断，但不能解除交付阻断。原始输入及所有最终候选均须运行 `python scripts/kobo_image_format_gate.py scan INPUT`；要求退出码 0、JSON status 为 PASS、报告 SHA-256 与候选实际一致。输入有错时保留原书并修复工作候选，不能把原始文件标为通过。扫描覆盖申报、已知扩展名、真实位图签名及未引用的图片；逐图完全解码，包括多帧。

若实际编码、后缀和 OPF MIME 存在明确且唯一的位图错配，可运行 `python scripts/kobo_image_format_gate.py fix INPUT WORKING.epub`。该命令更正声明、必要时重命名并同步静态引用，保留图片字节、manifest ID 和封面元数据指向。未声明、损坏、未知格式、重名碰撞、残留引用和歧义必须人工安全处理；禁止强行转换或重新压缩掩盖错配。修复后独立复扫并核对 SHA-256。SVG 单独检查。

所有检查失败、无法执行、报告缺失、视觉证据未完成或哈希不一致必须阻止最终文件交付，但不妨碍继续可行的诊断、修复和其他书籍的处理。即使用户选择旧版布局规则，也不得跳过 v2.2 门禁；不能以“待验收版”绕过。最终交付只通过下述 release 命令。

## v2.2.3 自动准备与持续修复

先从本 Skill 目录定位完整 scripts/；如缺少，恢复完整发布 ZIP，校验 references/runtime-manifest-v2.2.3.json 中的 SHA-256，再运行预检。无需任何特定账号、私有资料库或插件。

```sh
python scripts/kobo_repair_workflow.py book1.epub book2.epub --work-dir work-candidates
```

每本书独立处理，针对明确的图片编码错配、可安全提取的 CSS 位图 data URI、封面导航及中文语言标识执行修复和复扫。CSS 提取仅限可严格解析的 UTF-8 样式表、真实编码与 MIME 一致且完整解码的 JPEG/PNG/GIF base64 URL；保持位图字节，更新 OPF 声明和相对引用。损坏、歧义、内联 XHTML 或不支持的格式仍需针对性处理。原书不覆盖。

READY_FOR_LAYOUT_REVIEW 只是完成准备，必须继续全书布局分类、视觉核查、KEPUB 转换和最终门禁。REPAIR_REQUIRED 是下一步修复清单，不是自动结束任务的理由；逐项定位、修复、复扫，处理其余独立输入。仅当可行的修复已用尽、确实需要用户介入时报告阻塞；不得降低交付标准、伪造审核记录或将工作候选标为成品。

## 先审计，再分类

从包含此 SKILL.md 的技能目录解析 `scripts/` 和 `references/`。输入与输出可在工作目录中，传入明确路径；`scripts/requirements.txt` 列明 Python 依赖。先用 `epub_toolkit.py audit` 检查 ZIP、mimetype、OPF、manifest、spine、导航、文字、资源引用和结构。对每个 spine 文档分类：封面、普通正文、章节大题图、小装饰图、章末分隔横幅、纯图片插页、带文字或矢量的 SVG、聊天/社交组件等。反复检查阅读顺序、资源链接、字体、真实图像编码与 MIME 是否一致。用以下只读命令辅助定位，不把候选当成故障，也不把无命中当成已审核：

- `kobo_cover_page.py scan INPUT`：同时检查书架封面图片与独立的首个线性阅读页；两者不能互相替代。纯位图 SVG 的百分比高度、大图解码、阅读顺序需分别检查。
- `kobo_chinese_language.py scan INPUT`：检查 OPF、nav 和 NCX 的语言一致性；区分简体与繁体或多语书。核对目录和书名 Unicode，不猜测、不擅改可疑字符。
- `kobo_font_image_integrity.py scan INPUT` 和 `kobo_large_image.py scan INPUT`：核对真实编码、扩展名、MIME、目录缺字风险所需字体、尺寸与引用；普通正文可继承用户字体，不动专用艺术字体。
- `kobo_svg_art.py scan INPUT`、`kobo_nonfront_art.py scan INPUT`、`kobo_vertical_audit.py INPUT`、`kobo_image_aspect.py scan INPUT`：检查纯图组、书前组以外的插页、纵向完整性、章末横幅。优先逐页检查封面、书前连续图片、高风险图、番外前后插页与章节尾的残片。
- `kobo_decode_gate.py scan INPUT`：审计全书已引用或潜在引用的大图，包括 CSS 引用；达到 12 MP 或最长边 4000 px 的候选不能仅预警交付。未引用图不自动改动。引用无法可靠解析时保留待核。
- `kobo_art_content.py scan INPUT` 和 `kobo_title_proportion.py scan INPUT`：前者看独立插页图片内部的内容边界与有效比例；后者定位已知章首小图模板，不代替全 spine 的实际分类。

## 定向修复

- 纯图片 SVG 只有一个位图，不含变换、矢量、遮罩、文字或复杂图层，且资源与比例可确认时，才考虑局部替换为居中的等比 `img`。保持锚点和原始图片字节。默认前部组不代表全书，其余候选逐页人工分类。独立竖图不能仅居中，还检查有无下一页残片；复杂 SVG 原样保留或定向审查。
- 章末横幅宽度缩小时，不能仍保留固定高度。仅针对已核对的容器或页面等比修正，不动封面、聊天头像、正文大图、章首题图。聊天组件按实际宽度、换行、渲染和定位锚点修正，不重写气泡内容。
- 已引用超大 RGB JPEG 可用 `kobo_decode_gate.py fix INPUT OUTPUT` 安全等比降采样；其他格式、透明图、找不到真实引用和复杂布局应人工处理。复扫必须 `PASS`；核对每张改动图片的尺寸及非目标字节一致性。不要把降采样过的图片描述为原字节保留。
- 全页图片内部留白只在确认是多余边带、真实内容过小、裁切不会删掉正文或设计时，使用 `kobo_art_content.py fix INPUT OUTPUT --reviewed-page 路径` 局部修复。保留源图，不改有意留白、背景或正文图片。图像盒子合规并不等于有效内容大小合适。
- 章首小图 v2.1 仅定向识别两种结构：`bookcrafter-kindle-title-row` 配标题名，或 `bookcrafter-title-decoration-layout` 配章号。固定尺寸图需确认为装饰性且尺寸匹配原图。用 `kobo_title_proportion.py fix INPUT OUTPUT --reviewed-page 路径` 选择已审页面；符合条件时采用图宽 25%、间距 3%、标题区域 72%，图像等比，标题可自然换行，保留字体、字号、颜色、正文、章号和锚点。这个比例不是通用审美标准；超过可用版心 35% 触发人工审核。复杂布局、多组、非装饰图片、顶部大题图、真实内容图不能盲改。
- 图片路径、正文继承字体、章首固定高度或行距问题用第一个发现该问题的扫描定位后，按 `kobo_font_image_integrity.py --help` 的明确目标修复并验证；不全局替换破坏精排。其他脚本参数和边界参照 `references/`。

## 转成 KEPUB

先备份，依实际问题选择处理顺序，用可验证的 KEPUB 转换工具（例如独立安装的 Kepubify）生成 Kobo 定位标记与导航。不把 EPUB 改扩展名当作转换，不重复注入已有定位标记。只有确实生成了 KEPUB 才使用 `.kepub.epub`。若转换工具不可用，只报告检查结果和阻塞原因，不虚报或交付 KEPUB 成品。

## 最终交付门禁

1. 成品必须通过独立图片格式扫描和旧字体/图片扫描（退出码为 0，状态 PASS），并复扫封面、语言、真实编码和 MIME、解码风险。对原书与成品按阅读顺序比较正文、目录、锚点、资源与变更范围；预期改动的图片及路径显式记录，不把视觉模拟或静态通过当作实机复测。可用时运行 EPUBCheck，未运行不宣称通过。
2. 解码门禁 `kobo_decode_gate.py scan FINAL` 返回 `PASS`，并单独检查开头封面、前部及全书风险页。
3. 有效内容门禁：`kobo_content_gate.py inventory FINAL` 生成绑定成品哈希的整部 spine 清单。逐页核对候选与有效比例，按命令实际输出填写 decision / evidence，然后 `kobo_content_gate.py gate FINAL REVIEW.json`。未核对保持待审；若发现视口内内容过小、裁切不当或有分页残片，不得标合格。
4. 章首门禁：`kobo_title_proportion.py inventory FINAL`，每页填写 `none`（已人工核查无小图组）或 `reviewed`，以及 evidence；发现的小图组按实际的 DOM 分类。逐组记录 index、selector、decision（`visual_pass` 或有理由的 `intentional_proportion`）、evidence 及 measurements。每条实测包含 viewport、font_family、font_size、row、image、height、title、title_height、gap、natural 与 fit。至少九组且各覆盖至少三种视口、字体及字号；实际检查不重叠、不裁切、不挤出正文，宽高比误差不超过 2%。`kobo_title_proportion.py gate FINAL REVIEW.json`。固定阈值只辅助判断，不替代视觉和实机分页。不得编造测量。
5. 布局预览限本地材料，禁止脚本、外部网络请求，避免把外链或可执行内容带入测试环境。浏览器只能核查近似布局；无 Kobo 实机验证时明确写「未实机复测」。最终文件有任何变更，重新生成绑定哈希的验收记录，未解决项标明路径和原因。


## 统一发布命令（v2.2）

先完成原书的资源、目录、锚点、结构、文字和实际视觉核查，再填写连续 spine 与章首审核记录。对于经过真实 KEPUB 转码的候选，不要伪造、自动填充视觉证据或使用旧报告。命令示例：

```sh
python scripts/kobo_release_gate.py preflight
python scripts/kobo_image_format_gate.py scan candidate.epub
python scripts/kobo_content_gate.py inventory candidate.epub > content_review.json
python scripts/kobo_title_proportion.py inventory candidate.epub > title_review.json
# 人工完成对实际候选的完整审核与实测，再运行：
python scripts/kobo_release_gate.py release candidate.epub --source input.epub --content-ledger content_review.json --title-ledger title_review.json --output final.kepub.epub
```

release 重新运行独立图片格式、依赖、字体图片、高清解码、结构、封面、语言、有效内容及章首门禁，比较源文件与候选阅读文字和页数，检查退出码、状态、错误字段和哈希；任一失败不创建最终文件。成功只复制相同候选字节，不覆盖已有文件。机器门禁不能代替独立内容与视觉验收，也不能证明 Kobo 实机验证。未通过时先按原因、路径和下一步继续可行的修复与复验，不上传或提供可导入的成品；只有用户明确要求故障复现诊断材料时才可提供并标明不是成品。
