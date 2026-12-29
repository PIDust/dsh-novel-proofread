#!/usr/bin/env python3
"""把中间稿 book.md（见 extract.py 说明）构建为多看风格 EPUB 3（兼带 EPUB 2 的 toc.ncx）。

生成内容：
  cover.xhtml   全屏封面（spine 标记 duokan-page-fullscreen，附 cover~slim.jpg 长屏版）
  title.xhtml   扉页（书名/作者）
  intro.xhtml   内容简介（YAML 中有 description 时）
  volNN.xhtml   卷首页（# 一级标题）
  chapNNNN.xhtml 章节（## 二级标题；章节首页 = 章号 + 标题 + 装饰线，可选题图）
  appxNN.xhtml  附录类章节（标题以 附录/后记/参考文献/致谢/作者的话 开头）
  nav.xhtml + toc.ncx  双目录
注释：[^n] 生成多看弹注（a.duokan-footnote + ol.duokan-footnote-content），同时带 EPUB3 noteref/footnote 语义。

用法：
    python build_epub.py <工作目录>/book.md -o 书名.epub [--css 自定义.css] [--head-pic 章首题图.png]
                         [--font 正文字体.ttf] [--no-check]
"""
from __future__ import annotations

import argparse
import html
import logging
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

log = logging.getLogger("build")
HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "assets"
APPX_RE = re.compile(r"^(附录|后记|参考文献|致谢|作者的话|译后记|出版后记)")
NUM_SPLIT_RE = re.compile(r"^(第\S+?[卷部集篇章回节话]|卷\S+?|Chapter\s+\d+)\s+(.+)$", re.I)
MAX_IMG_SIDE = 2000  # 图片长边上限，兼顾清晰度与体积
CJK_FONTS = ["/System/Library/Fonts/Supplemental/Songti.ttc", "/Library/Fonts/simsun.ttc",
             "/System/Library/Fonts/STHeiti Medium.ttc", "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
             "/usr/share/fonts/noto-cjk/NotoSerifCJK-Bold.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
             "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc",
             "C:/Windows/Fonts/NotoSansSC-VF.ttf"]

XHTML_TPL = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{title}</title>
<link rel="stylesheet" type="text/css" href="../Styles/style.css"/>
</head>
<body{body_attr}>
{body}
</body>
</html>
"""


def esc(s: str) -> str:
    return html.escape(s, quote=True)


# ---------- 解析 book.md ----------
def parse_book(md_path: Path):
    """返回 (meta, sections, notes)。sections: [{kind, title, lines}]，kind ∈ volume/chapter/appendix。"""
    text = md_path.read_text("utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError("book.md 缺少 YAML 元数据头（--- ... ---）")
    meta = yaml.safe_load(m.group(1)) or {}
    if not meta.get("title"):
        raise ValueError("YAML 头缺少 title")
    meta.setdefault("author", "佚名")
    meta.setdefault("language", "zh-CN")
    body = text[m.end():]

    # 先抽出全部脚注定义 [^id]: 内容
    notes = {}
    def take_note(mm):
        notes[mm.group(1)] = mm.group(2).strip()
        return ""
    body = re.sub(r"^\[\^([^\]]+)\]:\s*(.+)$", take_note, body, flags=re.M)

    sections, cur = [], None
    for line in body.split("\n"):
        s = line.strip()
        hm = re.match(r"^(#{1,2})\s+(.+)$", s)
        if hm:
            title = hm.group(2).strip()
            kind = "volume" if hm.group(1) == "#" else ("appendix" if APPX_RE.match(title) else "chapter")
            cur = {"kind": kind, "title": title, "lines": []}
            sections.append(cur)
        elif s:
            if cur is None:  # 第一个标题之前的文字（如前言无标题）
                cur = {"kind": "chapter", "title": "前言", "lines": []}
                sections.append(cur)
                log.warning("首个标题前存在正文，已归入「前言」章节")
            cur["lines"].append(s)
    if not any(sec["kind"] != "volume" for sec in sections):
        raise ValueError("book.md 中没有任何 ## 章节")
    return meta, sections, notes


# ---------- 行内与块级转换 ----------
def inline(s: str, note_ctx) -> str:
    """转义 HTML 后处理 **粗体**、*强调*、[^n] 注释引用。"""
    s = esc(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", s)
    return re.sub(r"\[\^([^\]]+)\]", lambda m: note_ctx.ref(m.group(1)), s)


class NoteCtx:
    """单个文件内的注释编号与回收（多看要求弹注内容与引用在同一个 xhtml 内）。"""

    def __init__(self, notes, file_no):
        self.notes, self.file_no, self.used = notes, file_no, []

    def ref(self, key):
        if key not in self.notes:
            log.error("注释 [^%s] 没有对应的定义，已原样保留", key)
            return f"[^{esc(key)}]"
        self.used.append(key)
        nid = f"n{self.file_no}_{len(self.used)}"
        # 多看弹注：a.duokan-footnote 包一个注释图标；epub:type=noteref 供其他阅读器识别
        return (f'<a class="duokan-footnote" epub:type="noteref" href="#{nid}" id="{nid}r">'
                f'<img alt="注" src="../Images/note.png"/></a>')

    def block(self):
        if not self.used:
            return ""
        items = "\n".join(
            f'<li class="duokan-footnote-item" id="n{self.file_no}_{i}" epub:type="footnote">'
            f'<p><a href="#n{self.file_no}_{i}r">{i}.</a> {esc(self.notes[k])}</p></li>'
            for i, k in enumerate(self.used, 1))
        return (f'<aside epub:type="footnote" class="footnotes">\n'
                f'<ol class="duokan-footnote-content">\n{items}\n</ol>\n</aside>')


VERSE_BLOCKS = {"spell", "verse", "poem", "song"}  # ::: 这几种块按「逐行成行」排版
VERSE_LIMIT = 14  # 每行字数上限：手机正文列宽约 16 字，块内字号 0.92em，留两字余量

_PUNCT = "，。、；：！？…"


def wrap_verse(s, limit=VERSE_LIMIT):
    """把过长的一行按标点断成多行，避免居中短行掉到下一行形成阶梯。"""
    clauses, buf = [], ""
    for ch in s:
        buf += ch
        if ch in _PUNCT:
            clauses.append(buf)
            buf = ""
    if buf:
        clauses.append(buf)

    lines, cur = [], ""
    for c in clauses:
        while len(c) > limit:  # 没有标点的超长片段，只能硬断
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(c[:limit])
            c = c[limit:]
        if len(cur) + len(c) <= limit:
            cur += c
        else:
            if cur:
                lines.append(cur)
            cur = c
    if cur:
        lines.append(cur)
    return lines


def body_html(lines, note_ctx, img_map):
    out, block = [], None  # block: 当前 ::: 特殊排版块的 class
    for s in lines:
        bm = re.fullmatch(r":::\s*([\w-]*)", s)
        if bm:  # ::: spell 开始一个特殊排版块，单独的 ::: 结束；块内每行一个 <p>
            if block is None and bm.group(1):
                block = bm.group(1)
                out.append(f'<div class="{block}">')
            elif block is not None:
                block = None
                out.append("</div>")
            else:
                log.error("多余的块结束标记 :::，已忽略")
            continue
        if block is not None:  # 块内一行一个 <p>；诗文类超长行自动断行
            parts = wrap_verse(s) if block in VERSE_BLOCKS else [s]
            if len(parts) > 1:
                log.warning("特殊排版块 %s 有一行超过 %d 字，已在标点处断行：%s…", block, VERSE_LIMIT, s[:18])
            out.extend(f"<p>{inline(x, note_ctx)}</p>" for x in parts)
            continue
        im = re.fullmatch(r"!\[([^\]]*)\]\(([^)\s]+)\)", s)
        if im:
            alt, src = im.groups()
            name = img_map.get(src)
            if not name:
                log.error("图片未找到，已跳过：%s", src)
                continue
            # 多看交互图：点击放大；图注用 duokan-image-maintitle
            cap = f'\n<p class="duokan-image-maintitle">{esc(alt)}</p>' if alt else ""
            out.append(f'<div class="duokan-image-single"><img alt="{esc(alt)}" src="../Images/{name}"/>{cap}</div>')
        elif s in ("***", "* * *", "---"):
            out.append('<div class="scene">＊＊＊</div>')
        elif s.startswith("### "):
            out.append(f"<h3>{inline(s[4:], note_ctx)}</h3>")
        elif s.startswith("> "):
            out.append(f"<blockquote><p>{inline(s[2:], note_ctx)}</p></blockquote>")
        else:
            # 正文段落带 class="tx"：多看会用同等特异性的 p{} 覆盖作者的行高与段距
            out.append(f'<p class="tx">{inline(s, note_ctx)}</p>')
    if block is not None:
        log.error("特殊排版块 ::: %s 未闭合，已自动闭合", block)
        out.append("</div>")
    return "\n".join(out)


def split_title(title):
    """“第一章 风起”→（“第一章”，“风起”）；没有章号时返回（"", 原标题）。"""
    m = NUM_SPLIT_RE.match(title)
    return (m.group(1), m.group(2)) if m else ("", title)


# ---------- 图片 ----------
def font(size):
    path = next((f for f in CJK_FONTS if Path(f).exists()), None)
    if not path:
        raise SystemExit("未找到中文字体，无法生成封面；请安装 Noto CJK 或用 cover 字段指定封面图")
    return ImageFont.truetype(path, size)


def make_cover(meta, out: Path):
    """没有封面时自动生成 1200×1600 简约封面：渐变底 + 竖线装饰 + 书名作者。"""
    W, H = 1200, 1600
    im = Image.new("RGB", (W, H))
    top, bot = (46, 58, 70), (120, 98, 72)
    for y in range(H):
        t = y / H
        ImageDraw.Draw(im).line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bot)))
    d = ImageDraw.Draw(im)
    d.rectangle([60, 60, W - 60, H - 60], outline=(214, 196, 160), width=3)
    title = meta["title"]
    size = 130 if len(title) <= 6 else max(60, int(780 / len(title) * 1.0))
    if len(title) <= 8:  # 短书名竖排，更有书卷气
        f = font(size)
        y = 260
        for ch in title:
            d.text((W // 2, y), ch, font=f, fill=(245, 236, 216), anchor="mt")
            y += int(size * 1.15)
    else:
        d.text((W // 2, 520), title, font=font(size), fill=(245, 236, 216), anchor="mm")
    d.line([(W // 2 - 60, H - 330), (W // 2 + 60, H - 330)], fill=(214, 196, 160), width=3)
    d.text((W // 2, H - 260), meta["author"], font=font(52), fill=(230, 220, 200), anchor="mm")
    im.save(out, quality=92)
    log.info("未提供封面，已自动生成：%s", out.name)


def make_slim(cover: Path, out: Path):
    """多看长屏全屏封面 cover~slim.jpg（1080×2400）：原封面居中，上下以高斯模糊放大图填充。"""
    src = Image.open(cover).convert("RGB")
    W, H = 1080, 2400
    bg = src.resize((W, int(src.height * W / src.width)))
    scale = H / bg.height
    bg = bg.resize((int(bg.width * max(scale, 1)), int(bg.height * max(scale, 1)))) if scale > 1 else bg
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = bg.filter(ImageFilter.GaussianBlur(40)).point(lambda v: int(v * 0.75))
    fg = src.resize((W, int(src.height * W / src.width)))
    bg.paste(fg, (0, (H - fg.height) // 2))
    bg.save(out, quality=90)


def make_note_icon(out: Path):
    """注释图标：小圆圈“注”字形，中间调棕色，日夜模式都清晰。"""
    s = 96
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([4, 4, s - 4, s - 4], fill=(176, 140, 90, 255))
    d.text((s // 2, s // 2), "注", font=font(56), fill=(255, 255, 255, 255), anchor="mm")
    im.save(out)


def prepare_image(src: Path, dst_dir: Path, name: str) -> str:
    """统一图片：长边 ≤ 2000，透明图存 PNG，其余转 JPEG，去除 EXIF 旋转。"""
    from PIL import ImageOps

    im = ImageOps.exif_transpose(Image.open(src))
    if max(im.size) > MAX_IMG_SIDE:
        im.thumbnail((MAX_IMG_SIDE, MAX_IMG_SIDE), Image.LANCZOS)
    if im.mode in ("RGBA", "LA", "P") and "transparency" in im.info or im.mode in ("RGBA", "LA"):
        name += ".png"
        im.save(dst_dir / name, optimize=True)
    else:
        name += ".jpg"
        im.convert("RGB").save(dst_dir / name, quality=88, optimize=True)
    return name


# ---------- 字体 ----------
def embed_font(font_file: Path, text: str, dst: Path):
    """按全书实际用字做子集化（多看对大字体加载慢，子集后通常 < 2MB）。"""
    from fontTools import subset

    opts = subset.Options()
    opts.flavor = None
    opts.layout_features = ["*"]
    f = subset.load_font(str(font_file), opts, dontLoadGlyphNames=True)
    sub = subset.Subsetter(opts)
    sub.populate(text=text + "0123456789，。！？；：“”‘’（）《》、…—")
    sub.subset(f)
    subset.save_font(f, str(dst), opts)
    log.info("嵌入字体子集：%s（%.0f KB）", dst.name, dst.stat().st_size / 1024)


# ---------- 构建 ----------
def build(md_path: Path, out_epub: Path, css_file: Path, head_pic: Path | None, font_file: Path | None):
    meta, sections, notes = parse_book(md_path)
    work = md_path.parent
    tmp = Path(tempfile.mkdtemp())
    oebps = tmp / "OEBPS"
    for d in ("Text", "Styles", "Images", "Fonts"):
        (oebps / d).mkdir(parents=True)

    manifest, spine, toc = [], [], []  # toc: (level, title, href)

    def add_file(href, mtype, item_id, props=None):
        manifest.append((item_id, href, mtype, props))

    # 图片：book.md 中引用到的全部复制并规范化
    img_map, n = {}, 0
    for sec in sections:
        for s in sec["lines"]:
            m = re.fullmatch(r"!\[[^\]]*\]\(([^)\s]+)\)", s)
            if m and m.group(1) not in img_map:
                src = work / m.group(1)
                if not src.exists():
                    log.error("图片文件不存在：%s", src)
                    continue
                n += 1
                img_map[m.group(1)] = prepare_image(src, oebps / "Images", f"img{n:03d}")

    # 封面 + 长屏封面
    cover_src = work / meta["cover"] if meta.get("cover") else None
    if cover_src and cover_src.exists():
        Image.open(cover_src).convert("RGB").save(oebps / "Images/cover.jpg", quality=92)
    else:
        if meta.get("cover"):
            log.error("YAML 指定的封面不存在：%s，改为自动生成", meta["cover"])
        make_cover(meta, oebps / "Images/cover.jpg")
    make_slim(oebps / "Images/cover.jpg", oebps / "Images/cover~slim.jpg")
    make_note_icon(oebps / "Images/note.png")
    head_pic_name = None
    if head_pic:
        head_pic_name = prepare_image(head_pic, oebps / "Images", "headpic")

    for p in sorted((oebps / "Images").iterdir()):
        mt = "image/png" if p.suffix == ".png" else "image/jpeg"
        iid = "cover-image" if p.name == "cover.jpg" else "img_" + re.sub(r"\W", "_", p.stem)
        add_file(f"Images/{p.name}", mt, iid, "cover-image" if p.name == "cover.jpg" else None)

    # 样式（+ 可选嵌入字体）
    css = css_file.read_text("utf-8")
    if font_file:
        all_text = meta["title"] + meta["author"] + "".join("".join(s["lines"]) + s["title"] for s in sections) \
            + "".join(notes.values()) + str(meta.get("description", ""))
        embed_font(font_file, all_text, oebps / "Fonts/body.ttf")
        add_file("Fonts/body.ttf", "font/ttf", "font_body")
        css = ('@font-face { font-family: "BookBody"; src: url(../Fonts/body.ttf); }\n' + css).replace(
            'font-family: "DK-SONGTI"', 'font-family: "BookBody", "DK-SONGTI"', 1)
    (oebps / "Styles/style.css").write_text(css, "utf-8")
    add_file("Styles/style.css", "text/css", "css")

    def write_page(name, title, body, body_attr="", spine_props=None, toc_level=None, toc_title=None):
        (oebps / "Text" / name).write_text(
            XHTML_TPL.format(title=esc(title), body=body, body_attr=body_attr), "utf-8")
        iid = "x_" + name.rsplit(".", 1)[0]
        add_file(f"Text/{name}", "application/xhtml+xml", iid)
        spine.append((iid, spine_props))
        if toc_level:
            toc.append((toc_level, toc_title or title, f"Text/{name}"))

    # 封面页：页内只放一张图，spine 标记 duokan-page-fullscreen 由多看自动铺满（同目录 ~slim 图供长屏）
    write_page("cover.xhtml", "封面",
               '<div class="cover">'
               '<img alt="封面" src="../Images/cover.jpg"/></div>',
               ' class="cover"', spine_props="duokan-page-fullscreen")
    write_page("title.xhtml", meta["title"],
               f'<div class="title-page"><h1>{esc(meta["title"])}</h1><span class="orn"></span>'
               f'<p class="author">{esc(meta["author"])}　著</p>'
               + ('<div class="epigraph">' + "".join(f"<p>{esc(x.strip())}</p>" for x in str(meta["epigraph"]).split("\n") if x.strip())
                  + "</div>" if meta.get("epigraph") else "")
               + "</div>", toc_level=1, toc_title="扉页")
    if meta.get("description"):
        paras = "\n".join(f"<p>{esc(x.strip())}</p>" for x in str(meta["description"]).split("\n") if x.strip())
        write_page("intro.xhtml", "内容简介", f'<div class="intro"><h2>内容简介</h2>\n{paras}</div>',
                   toc_level=1)
    if meta.get("colophon"):  # 制作信息页：制作者、版本、工具等，一行一条
        rows = "\n".join(f"<p>{esc(x.strip())}</p>" for x in str(meta["colophon"]).split("\n") if x.strip())
        write_page("colophon.xhtml", "制作信息", f'<div class="colophon"><h2>制作信息</h2>\n{rows}</div>',
                   toc_level=1)

    vol_no = chap_no = appx_no = 0
    in_volume = False
    for sec in sections:
        num, name = split_title(sec["title"])
        if sec["kind"] == "volume":
            vol_no += 1
            in_volume = True
            write_page(f"vol{vol_no:02d}.xhtml", sec["title"],
                       f'<div class="volume-head"><span class="num">{esc(num)}</span>'
                       f'<h1>{esc(name)}</h1><span class="orn"></span></div>\n'
                       + body_html(sec["lines"], NoteCtx(notes, f"v{vol_no}"), img_map),
                       ' class="volume"', toc_level=1)
            continue
        is_appx = sec["kind"] == "appendix"
        if is_appx:
            appx_no += 1
            fname, ctx = f"appx{appx_no:02d}.xhtml", NoteCtx(notes, f"a{appx_no}")
        else:
            chap_no += 1
            fname, ctx = f"chap{chap_no:04d}.xhtml", NoteCtx(notes, f"c{chap_no}")
        pic = f'<img class="head-pic" alt="" src="../Images/{head_pic_name}"/>' if head_pic_name and not is_appx else ""
        num_html = f'<span class="num">{esc(num)}</span>' if num else ""
        content = body_html(sec["lines"], ctx, img_map)
        page = (f'<div class="chapter-head">{pic}{num_html}<h2>{esc(name)}</h2><span class="orn"></span></div>\n'
                f"{content}\n{ctx.block()}")
        if is_appx:
            page = f'<div class="appendix">\n{page}\n</div>'
        write_page(fname, sec["title"], page, toc_level=2 if in_volume and not is_appx else 1)

    unused = set(notes) - {k for k in notes if any(f"[^{k}]" in "".join(s["lines"]) for s in sections)}
    for k in unused:
        log.warning("注释定义 [^%s] 未被引用", k)

    # nav.xhtml（EPUB3 目录，不进 spine）+ toc.ncx（EPUB2 / 多看旧版目录）
    def nav_ol():
        out, stack = ["<ol>"], [1]
        for i, (lvl, title, href) in enumerate(toc):
            item = f'<li><a href="{href.replace("Text/", "")}">{esc(title)}</a>'
            nxt = toc[i + 1][0] if i + 1 < len(toc) else 1
            if nxt > lvl:
                out.append(item + "<ol>")
            elif nxt < lvl:
                out.append(item + "</li></ol></li>")
            else:
                out.append(item + "</li>")
        out.append("</ol>")
        return "\n".join(out)

    (oebps / "Text/nav.xhtml").write_text(XHTML_TPL.format(
        title="目录", body_attr="",
        body=f'<nav epub:type="toc" id="toc"><h2>目录</h2>\n{nav_ol()}\n</nav>\n'
             f'<nav epub:type="landmarks" hidden="hidden"><ol>'
             f'<li><a epub:type="cover" href="cover.xhtml">封面</a></li>'
             f'<li><a epub:type="bodymatter" href="{toc[1][2].replace("Text/", "") if len(toc) > 1 else "title.xhtml"}">正文</a></li>'
             f'</ol></nav>'), "utf-8")
    add_file("Text/nav.xhtml", "application/xhtml+xml", "nav", "nav")

    book_id = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, meta['title'] + meta['author'])}"
    nav_points, order, open_lvl = [], 0, []
    for i, (lvl, title, href) in enumerate(toc):
        order += 1
        nav_points.append(f'<navPoint id="np{order}" playOrder="{order}"><navLabel><text>{esc(title)}</text>'
                          f'</navLabel><content src="{href}"/>')
        nxt = toc[i + 1][0] if i + 1 < len(toc) else 1
        nav_points.append("" if nxt > lvl else "</navPoint>" * (lvl - nxt + 1))
    depth = max(l for l, _, _ in toc)
    (oebps / "toc.ncx").write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{book_id}"/><meta name="dtb:depth" content="{depth}"/>
<meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head>
<docTitle><text>{esc(meta['title'])}</text></docTitle>
<navMap>
{chr(10).join(nav_points)}
</navMap>
</ncx>""", "utf-8")
    add_file("toc.ncx", "application/x-dtbncx+xml", "ncx")

    # content.opf
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    opt = lambda tag, key: f"<dc:{tag}>{esc(str(meta[key]))}</dc:{tag}>\n" if meta.get(key) else ""
    items = "\n".join(
        f'<item id="{i}" href="{h}" media-type="{t}"' + (f' properties="{p}"' if p else "") + "/>"
        for i, h, t, p in manifest)
    refs = "\n".join(f'<itemref idref="{i}"' + (f' properties="{p}"' if p else "") + "/>" for i, p in spine)
    (oebps / "content.opf").write_text(f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="duokan-book-id" xml:lang="zh-CN">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
<dc:identifier id="duokan-book-id">{book_id}</dc:identifier>
<dc:title>{esc(meta['title'])}</dc:title>
<dc:creator id="creator">{esc(meta['author'])}</dc:creator>
<meta refines="#creator" property="role" scheme="marc:relators">aut</meta>
<dc:language>{esc(meta['language'])}</dc:language>
{opt('publisher', 'publisher')}{opt('description', 'description')}<meta property="dcterms:modified">{now}</meta>
<meta name="cover" content="cover-image"/>
<meta name="duokan-body-font" content="DK-SONGTI"/>
</metadata>
<manifest>
{items}
</manifest>
<spine toc="ncx">
{refs}
</spine>
</package>""", "utf-8")

    (tmp / "META-INF").mkdir()
    (tmp / "META-INF/container.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>", "utf-8")

    # 打包：mimetype 必须是第一个文件且不压缩
    out_epub.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_epub, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for p in sorted(tmp.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(tmp).as_posix(), compress_type=zipfile.ZIP_DEFLATED)
    shutil.rmtree(tmp)
    log.info("已生成 %s：%d 卷 / %d 章 / %d 附录 / %d 图 / %d 注，%.1f MB", out_epub, vol_no, chap_no, appx_no,
             len(img_map), len(notes), out_epub.stat().st_size / 1e6)


# ---------- 校验 ----------
# 多看私有扩展在 EPUB3 规范中“未定义”，epubcheck 会报以下错误，属预期，可忽略
EXPECTED = ("duokan-page-fullscreen",)


def check(epub: Path):
    """调用 epubcheck（pip install epubcheck 自带 jar，需要 Java）。返回是否通过。"""
    try:
        import epubcheck as ec
    except ImportError:
        log.warning("未安装 epubcheck（pip install epubcheck），跳过规范校验")
        return True
    jar = Path(ec.__file__).parent / "epubcheck.jar"
    r = subprocess.run(["java", "-jar", str(jar), "-q", "-e", str(epub)], capture_output=True, text=True)
    errs = [l for l in (r.stdout + r.stderr).splitlines()
            if re.match(r"(ERROR|FATAL)", l) and not any(x in l for x in EXPECTED)]
    for l in errs:
        log.error("epubcheck: %s", l)
    if errs:
        log.error("epubcheck 发现 %d 个问题，需修复后再交付", len(errs))
    else:
        log.info("epubcheck 通过（已忽略多看私有属性的预期告警）")
    return not errs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("md", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True)
    ap.add_argument("--css", type=Path, default=ASSETS / "style.css")
    ap.add_argument("--head-pic", type=Path, help="章节首页题图（横图，建议 1200×600 左右）")
    ap.add_argument("--font", type=Path, help="嵌入正文字体（需有授权；自动子集化）")
    ap.add_argument("--no-check", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    build(args.md, args.out, args.css, args.head_pic, args.font)
    if not args.no_check and not check(args.out):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
