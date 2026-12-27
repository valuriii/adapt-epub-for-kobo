# EPUB 精排转 Kobo · v2.2.3

[English summary](#english-summary)

将**有权转换的无 DRM EPUB**适配到 Kobo 原生阅读器，重点是保留精排，而不是把全书换成统一样式。它提供检查、按页修复和保真验收；真正的 KEPUB 转码由独立工具 Kepubify 完成。

v2.2 新增全书图片编码、后缀、OPF MIME 和实际解码强制校验。明确错配可无损更正路径及声明，统一交付门禁要求所有必需检查及审核通过，否则阻止创建最终文件。

v2.2.3 新增按书独立自动修复及复验：提取可明确识别且解码通过的 CSS 内嵌位图，保留原始图片字节；按需修复格式、封面与语言问题，继续处理其他输入。阶段性工作候选不是最终 KEPUB，仍需通过全部交付门禁。

此前 v2.1 增加了章首小图与标题的比例检查。一类常见问题是小图用了固定像素宽高，窄屏上占掉过多空间，标题又不能换行。对于人工确认可以修复的装饰图，脚本只改这一页的布局规则，保留正文、图片字节和定位锚点。占比阈值是筛选线，不是 Kobo 规范。

![自制 EPUB 样本的布局规则对比示意，非实机截图](docs/title-proportion-diagram.svg)

该示意图对照自制样本修复前后的 CSS 设置，不是截图，也不代表 Kobo 固件效果。

## 快速开始

建议使用 Python 3.10+（本包程序测试使用 Python 3.12）。在仓库根目录运行以下命令；Windows 若使用 Python Launcher，可把 `python` 换为 `py -3`。

```sh
python -m venv .venv
# macOS / Linux：source .venv/bin/activate
# Windows PowerShell：.venv\Scripts\Activate.ps1
python -m pip install -r scripts/requirements.txt
python -m unittest discover -s tests -q
python examples/title_demo.py demo-output
```

演示会现场生成一个小型 EPUB，执行真实的 v2.1 章首修复，并验证只有选中的 XHTML 成员改变。演示不会下载样书，也不会覆盖已有目录。要运行可选的浏览器测量，见 [演示说明](docs/demo.md)。

## 适配自己的文件

先按 [技能手册](SKILL.md) 审计并选择适用的脚本。没有故障的页面不要尝试批量修复。可以运行自动准备流程，每本书独立创建工作副本及诊断报告：

```sh
python scripts/kobo_repair_workflow.py input.epub --work-dir work-candidates
```

候选状态 READY_FOR_LAYOUT_REVIEW 表示可继续布局检查，而非成品；REPAIR_REQUIRED 表示仍需针对错误修复、复扫，同时处理其余书籍。也可只扫描：

```sh
python scripts/kobo_release_gate.py preflight
python scripts/epub_toolkit.py audit input.epub
python scripts/kobo_image_format_gate.py scan input.epub
python scripts/kobo_decode_gate.py scan input.epub
python scripts/kobo_title_proportion.py scan input.epub
```

另行安装 [Kepubify](https://pgaskin.net/kepubify/docs/) 才能生成真正的 KEPUB。假设已得到经检查的工作副本 `repaired.epub`，可执行 `kepubify -o candidate.epub repaired.epub` 取得工作候选；转换完按 [统一交付门禁](SKILL.md#统一发布命令v22) 复扫、验证目录及完成逐页审核，再使用 release 命令创建最终成品。检查失败时继续修复和复验，依赖缺失时先尝试安全恢复；未通过最终门禁时不交付。不要把改扩展名当成转换。

## 在不同 AI 客户端使用

这是一个 [Agent Skills](https://agentskills.io/specification) 目录，不依赖 ChatGPT 插件、MCP 服务器或特定账号。下载 release ZIP，解压后保留整个 `adapt-epub-for-kobo/`，不要只复制 `SKILL.md`。

| 客户端 | 项目内安装路径 | 点名调用 |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/build-skills) | `.agents/skills/adapt-epub-for-kobo/` | `$adapt-epub-for-kobo` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/adapt-epub-for-kobo/` | `/adapt-epub-for-kobo` |
| 其他支持 Agent Skills 的客户端 | 将完整目录放入客户端指定的技能路径，或按它的说明导入 | 选择 `adapt-epub-for-kobo` |

配置后可先用自制样本试跑。调用示例：**“用 adapt-epub-for-kobo 先检查这个 EPUB，再把有问题的页面定向修复。保持原书不变，输出到新文件，并区分结构验证和实机复测。”**

只有能访问输入文件、允许执行 Python，并准备好外部转码工具的客户端才能完成转换。不能执行脚本的 AI 可以读取规则并给出诊断和命令，不能声称已生产 KEPUB。

本项目不包含转换引擎、书籍、嵌入字体、第三方图片或账号连接。实机效果取决于书籍原版式、Kobo 型号、固件与阅读设置。浏览器预览、程序测试和实机检查分别报告。

## 许可证

本项目源码公开，采用 [PolyForm Noncommercial 1.0.0](LICENSE)。允许的用途、修改、分发条件和例外以许可证原文为准；不授权一般商业用途。随软件分发时请保留许可及所需声明。第三方工具和依赖不随本包分发，适用各自的许可。

## English summary

A source-available Agent Skill for noncommercial Kobo-oriented EPUB repair and validation, designed for compatible clients such as Codex and Claude Code. It adds independent per-book repair and rechecks, safe extraction of supported embedded CSS bitmap images, fail-closed whole-archive image-format checks and a unified final release gate, makes targeted layout changes, verifies preservation, and relies on separately installed Kepubify for actual KEPUB conversion. The demo is generated locally and shows Chromium rendering only. See [the demonstration guide](docs/demo.md) and [release notes](CHANGELOG.md).
