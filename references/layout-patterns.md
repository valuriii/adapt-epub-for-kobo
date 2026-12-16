# 版式适配规则

## 整页图与章首图

仅在页面确实是一张整页图时调整：没有可见正文，单个 SVG 仅包裹一张现有位图，没有需要保留的裁切、变换、遮罩或矢量内容，且坐标和比例一致。含 SVG 的文字页不属于这种情况。对已核实偏小/偏左的纯位图包装，优先使用主流程 v1.1 的局部 XHTML `img` 修复，不再默认把所有整页位图重建为 SVG。默认的书前连续组只是候选定位，修改范围仍须核对。

真正 SVG 矢量图和复合图层保持 SVG；需要保留或单独调整 SVG 时，以实际画布设置 `viewBox` 和图像尺寸，默认 `preserveAspectRatio="xMidYMid meet"` 等比完整显示。比例不同时少量留白合理；用户明确选择裁切铺满时才用 `slice`。图片本身不重编码。

清理 Kindle 的 `118%/120%` 宽、`110%` 高及负边距，不照抄参考书尺寸。确需保留 SVG 的独立图页可检查以下局部规则，不能以它们代替 Kobo 实机验证：

```css
html, body { width:100%; height:100%; margin:0; padding:0; }
body.kobo-image-page { overflow:hidden; line-height:0; text-indent:0; }
body.kobo-image-page #book-columns,
body.kobo-image-page #book-inner { height:100%; margin:0; padding:0; }
body.kobo-image-page svg { display:block; width:100%; height:100%; margin:0; }
```

这些高度规则仅用于独立图页，不能全书强制高度或用 `!important` 锁死阅读器分页宽度。保留隐藏标题/锚点。全屏仍受设备页眉、页脚与阅读边距影响，不保证书能覆盖系统界面。

章首图另行处理，保留与标题、正文的关系。不要给所有正文插图设为 100%；25% 人物贴纸、固定表情尺寸可能正是原设计。

## 聊天与社交界面

不要因为类名含 `kindle` 就删除。很多规则实际控制标准浮动、边框、字体或图标。保留方向、昵称、头像、气泡、时间、引用、图片、语音秒数、失败提示及叙述边界。

KEPUB 定位 span 会改变直接子元素关系：

```html
<div class="bc-chat-avatar-row">
  <span class="koboSpan" id="kobo.1.1">
    <img class="bc-chat-avatar" width="48" height="48" src="../Images/avatar.png"/>
  </span>
  <div class="bc-chat-avatar-content"></div>
</div>
```

原来的 `.bc-chat-avatar-row > .bc-chat-avatar` 不再匹配。仅给后代 img 补浮动还可能留下匿名行框；通常让定位 span 承担浮动和尺寸，再把原头像规则扩展到新结构。保留 `koboSpan` 类和 ID。

`finalize` 只自动处理上述 BookCrafter 模式，以 `data-kobo-avatar` 标记 span。大小优先读图片自身声明，42px/48px 都不是全局常量；无法确定就检查 CSS 后显式提供参数。百分比社交头像要先确定宽度，避免“百分比的百分比”把头像缩小。其他生成器的 `.lt-avatar`、表格或自定义组件须另行适配。

## 字号与分页

让正文配合 Kobo 字体、字号和边距；装饰标题与图标保留必要样式。原书的 70%/75% 气泡上限要保留，不能被组件通用 `max-width:100%` 覆盖，否则长消息会掉到头像下方。

昵称与消息适度防断开，不把整个长对话设为不可分页。`overflow:hidden` 可能裁切跨页文字，改动时同时保留清除浮动能力。特别长的 `inline-block` 气泡要单独检查分片行为。

不要全局 `white-space:nowrap`。中文换行、长英文、标点与终止标点的特殊 span 要一起测试。只看一条短消息不足以验收。保留原配色，确有灰阶可读性问题时做有依据的局部修正。

## XHTML 与 CSS 序列化

转换前后严格检查 XML。XML 序列化可能把 style 文本中的 `>` 写成 `&gt;`；若转换器再按 HTML raw-text 读取 style，可能输出 `&amp;gt;`，子元素选择器就失效。

对自己生成的 XHTML，在 style 文本中保留 XML 合法的字面 `>`；不要对整个文档盲目 HTML 反转义。`pack --normalize-xhtml` 与 `finalize` 使用此规则。若最终样式仍有实体字面量，回查源样式，不靠删除异常规则蒙混过关。
