# 多看 EPUB 扩展规范速查

需要手写或修改 xhtml/css/opf（自定义模板、加交互图/画廊/音视频、排查多看显示问题）时查阅。
标注：【官方】=《多看电子书规范扩展开放计划》原文；【实测】=多看原书样本或兼容阅读器（Readest 等）源码验证；【未证实】=社区说法，可写但不能依赖。

## 1. 包结构与 OPF

- EPUB 2.0 / 3.0 均可。推荐 **EPUB 3 + 保留 toc.ncx**，兼容面最广。
- `mimetype` 必须是 zip 第一个条目且不压缩；路径**区分大小写**（大小写不一致图片不显示）【官方】。
- 标签和属性里只用半角符号【官方】。

```xml
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="duokan-book-id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:identifier id="duokan-book-id">urn:uuid:…</dc:identifier>   <!-- id 取名 duokan-book-id：社区惯例，无害 -->
  <meta name="cover" content="cover-image"/>                      <!-- EPUB2 封面声明，多看书架封面靠它 -->
  <meta name="duokan-body-font" content="DK-SONGTI"/>             <!-- 正文默认用多看宋体【实测：阅读软件导出惯例】 -->
</metadata>
```

### spine 的多看属性（写在 `<itemref properties="…">` 上，不是 manifest 的 item 上）

| 属性 | 效果 | 来源 |
|---|---|---|
| `duokan-page-fullscreen` | 全屏插图页：页内**只放一张 img**，程序自动铺满，无需写样式 | 【官方】 |
| `duokan-page-fitwindow` | 插图适应窗口、上下居中 | 【实测】 |
| `duokan-page-fullscreen-spread-left` / `-right` | 跨页大图只显示左半 / 右半 | 【实测】 |

- epubcheck 会对这些属性报 `OPF-027 Undefined property`，属预期，可忽略。
- **长屏封面**：在 `cover.jpg` 同目录放一张 `cover~slim.jpg`（9:20，建议 1080×2400），并在 manifest 中登记。屏幕高宽比较大时，多看会自动换用 slim 图。Readest 的规则是高宽比大于 1.7 时换用【实测】。

### META-INF/duokan-extension.xml（可选）

```xml
<duokan-extension version="2.4.0">
  <display-options layout="vertical-comic"/>        <!-- 条漫：上下滚动翻页 -->
</duokan-extension>
```
普通文字书不需要这个文件。

## 2. 弹出式注释（最常用）【官方 + 实测】

```html
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
…
<p>正文<a class="duokan-footnote" epub:type="noteref" href="#n1" id="n1r"><img alt="注" src="../Images/note.png"/></a>继续。</p>
…
<aside epub:type="footnote" class="footnotes">
  <ol class="duokan-footnote-content">
    <li class="duokan-footnote-item" id="n1" epub:type="footnote"><p><a href="#n1r">1.</a> 注释内容。</p></li>
  </ol>
</aside>
```

- 容器**必须是 `<ol>`**。用 `<ul>` 时点击无反应，甚至可能死机【官方】。
- 引用和注释内容必须在**同一个 xhtml** 中，id 全书唯一。
- 角标用图片（0.8em 小图标），图片 CSS 要用 `display:inline`，写成 `block` 会导致显示异常【实测】。
- 叠加 `epub:type="noteref"` / `footnote` 后，Apple Books、Readest、Kindle 等也能弹注。`aside` 在多看和 Readest 中都会被隐藏，只在弹窗里出现。
- 简化写法 `<a class="duokan-footnote"><img alt="注释文字"/></a>`（不写 href，注释写在 alt 里）只能弹纯文本，不推荐。

## 3. 图片

```html
<!-- 交互图：点击放大；标题可省略，交互图不能嵌套【官方】 -->
<div class="duokan-image-single">
  <img src="../Images/a.jpg" alt=""/>
  <p class="duokan-image-maintitle">主标题</p>
  <p class="duokan-image-subtitle">副标题</p>
</div>

<!-- 画廊：左右滑动多帧，各帧图片尺寸最好一致【官方】 -->
<div class="duokan-image-gallery">
  <div class="duokan-image-gallery-cell"><img src="../Images/1.jpg" alt=""/><p class="duokan-image-maintitle">图一</p></div>
  <div class="duokan-image-gallery-cell"><img src="../Images/2.jpg" alt=""/><p class="duokan-image-maintitle">图二</p></div>
</div>
```

- 交互图需要足够的分辨率，否则放大后发糊。正文插图长边建议 1200–2000px。
- 章首题图出血到页边：`img.head-pic { width:100%; duokan-bleed: lefttopright; }`。可选值有 left / top / right / lefttop / topright / leftright / lefttopright，**没有 bottom**。题图顶部要留出空白，避免压住手机状态栏。

## 4. 音视频【官方】

```html
<audio class="duokan-audio" placeholder="../Images/speaker.png" activestate="../Images/speaker-on.png" title="曲名">
  <source src="../Audio/a.mp3" type="audio/mpeg"/>
</audio>
<video class="duokan-video" poster="../Images/poster.jpg"><source src="../Video/v.mp4" type="video/mp4"/></video>
```
- `video` **禁止写 `controls`**。`audio` 写了 `controls` 才显示控制栏。

## 5. CSS

### 多看私有属性

| 写法 | 作用 |
|---|---|
| `text-indent:2em; duokan-text-indent:2em;` | **必须成对写**。不写 duokan-text-indent 时多看会套用自己的缩进，标题和居中行会被推偏 |
| `duokan-drop-caps-style: duokan-three-line-caps`（或 `duokan-two-line-caps`） | 首字下沉，需配合 `float:left; font-size:3em` |
| `vertical-align:middle; vertical-align:duokan-middle-line;` | 行内小图居中。先写标准值兜底 |
| `duokan-bleed: …` | 出血，见上节 |
| `text-emphasis: dot` | 着重号 |

### 多看内置字体（font-family 名称）【官方】

`"DK-SONGTI"` 宋体、`"DK-FANGSONG"` 仿宋、`"DK-KAITI"` 楷体、`"DK-HEITI"` 黑体、`"DK-XIAOBIAOSONG"` 小标宋、`"DK-XIHEITI"` 细黑、`"DK-SERIF"` 西文衬线、`"DK-CODE"` 等宽、`"DK-SYMBOL"` 音标符号。

要写回退链，其他阅读器才能正常显示：`font-family: "DK-KAITI", "Kaiti SC", "STKaiti", serif;`

### 嵌入字体
- 用标准 `@font-face { font-family:"X"; src:url(../Fonts/x.ttf); }`，并在 manifest 中登记。**必须按全书用字做子集化**（构建脚本的 `--font` 会自动处理），整包中文字体动辄 10MB 以上，多看加载很慢。
- 只嵌入有授权的字体。不要做字体混淆加密。

### 排版守则（多看 + 其他阅读器通用）
1. 正文 `p` 只设缩进、行高和段距，**不写死字号和颜色**，交给用户设置和夜间模式处理。
2. 尺寸用 `em` / `%`。px、pt、vw、vh 会被阅读器换算或改写。
3. 装饰色用中间调（如 `#a08a6a`）。不要写 `color:#000` 或白色背景块，夜间模式下会出现刺眼的色块。
4. 不要用负 margin 伪造通栏背景，也不要用 `background-attachment:fixed`、`user-select:none`。
5. 关键样式用类选择器。部分阅读器会以同等特异性覆盖元素选择器 `p {}` 的行高和缩进。

### 行距与段距（真机实测，2026-11）
多看手机端（v8.x，默认「行距」档位）对正文行距有两处与桌面浏览器不一致，写 CSS 时必须按下面的结论来：

1. **作者写的 `line-height` 会被放大。** 实测 `line-height: 1.75` 在 390pt 宽屏上渲染成约 `2.1em` 的行距（字身 62px、行间 129px），肉眼就是「行距特别大」。因此行高只写到 `1.6`，让放大后的结果落在 1.9em 以内；写 1.75/2 一定会过疏。
2. **`p + p { margin-top }` 不生效。** 多看排版引擎不按相邻兄弟选择器计算段间距，段距实际为 0；加上第一行会吃掉半个行首半行距，段落之间反而比行内更紧（实测段间 98px < 行间 129px），正是「段间距很小、行间距很大」的来源。段距必须写在 `p` 自身的 `margin-bottom` 上（推荐 `0.9em`）。
3. **正文段落加 `class="tx"`。** 多看内置的 `p {}` 规则与作者 `p {}` 特异性相同且后置，会把行高、缩进覆盖回去；`.tx` 是 (0,1,0)，能压过它。`assets/style.css` 里 `p` 与 `p.tx` 各写一遍，就是为这个场景。

配套注意：段距变大后，图注（`p.caption` / `p.duokan-image-maintitle`）、弹注（`li.duokan-footnote-item p`）、制作信息（`.colophon p`）、专属块（`div.spell p`、`div.doc p`、`div.end p`）都要显式把 `margin` 收回来，否则会被正文段距撑开。

### 特殊排版块（诗文 / 符咒 / 契书）的行宽
居中排的诗文块（`::: spell` 等）在真机上最容易翻车：块里一行排不下就会折行，而 `text-align: center` 会让折出来的短句居中掉到下一行，视觉上变成左右摇摆的阶梯（《阴脉先生》第五百三十七章实测：16 字的句子遇到 1.5em 左右边距 + 0.08em 字距，只能排 12.9 字，必折）。

1. **一行必须排得下**：手机正文列宽约 16 字。块左右 margin 不超过 0.3em、不写字距、字号 0.92em 时容量约 17 字，因此**单行不要超过 14 字**。`build_epub.py` 会对 `spell` / `verse` / `poem` / `song` 块里超过 14 字的行按标点自动断行并打 WARNING。
2. **块内行距别写大**：`line-height` 写 1.5～1.6，行间用 `margin-bottom: 0.25em` 这种小值补。多看会把 1.9 放大到约 2.2em，同一块里折行的一行会离得特别远、正常行却挨得很紧。
3. **块要加 `break-inside: avoid`**：否则一行可能被页边切开，出现过只在页顶剩「上。」两个字的情况。
4. 只有书信、契约这类本来就是长句的块（`::: doc`）才允许自然折行，此时用左对齐 + 仿宋 + 左侧竖线，不要居中。

## 6. 脚本
多看**不支持 JavaScript**，交互全部依靠上面这些 class 和属性实现。Readest 默认也会清除 `<script>`、`<iframe>`、`<object>`、`<embed>` 和 `on*` 属性。**书里不要放脚本**。

## 7. 现成工具（了解即可）
- **Sigil**（Win/Mac/Linux）：手工精修 EPUB 的主流编辑器。常配合 SplitChapter（分章）、SigilFontSubset（字体子集化）、footnote-gen（多看脚注）等插件使用。
- **Calibre / Pandoc**：能转成 EPUB，但没有多看扩展，需要后处理。
- EasyPub、epubBuilder 等 Windows 一键工具只能出基础版式。破解版有安全风险，不推荐。
- 本 skill 的脚本已覆盖上述流程中的分章、排版、脚注、全屏封面、字体子集化和校验。
