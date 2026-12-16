# 章首小图演示

运行 `python examples/title_demo.py demo-output`，脚本会生成两本很小的自制 EPUB，原版使用固定宽度的装饰图与不换行的长标题，修复版改为等比的小图与可换行的标题。它还会写入 `summary.json`。修复后，只有目标 XHTML 成员改变，图片字节和其他页面按原样保留。

如要生成浏览器截图并查看实际测量，安装可选依赖后运行：

```sh
python -m pip install playwright
python -m playwright install chromium
python examples/title_demo.py demo-with-preview --preview
```

如果已经有 Chromium，也可以用 `--chromium` 指定可执行文件。结果目录须尚未存在。预览只使用离线生成的文字和几何图形，不访问网络。在三个视口与三组不同字体和字号组合中，实际读取屏幕盒子和章首审核需要的尺寸字段；通过后写出 `title-review.json` 和前后图。左图为固定宽度版本，右图为修复后；两者均由 Chromium 渲染，不是 Kobo 实机。演示不会把 EPUB 伪装成 KEPUB，也不替代完整的全书验收。
