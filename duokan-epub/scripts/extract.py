#!/usr/bin/env python3
"""把 txt / docx / pdf / md / zip 书稿统一转换成中间稿 book.md（+ images/ 目录）。

中间稿格式（build_epub.py 的输入）：
    ---                      YAML 头：书籍元数据
    title: 书名
    author: 作者
    ---
    # 第一卷 卷名             一级标题 = 卷/部（可选）
    ## 第一章 章名            二级标题 = 章
    段落文字……[^1]
    ![图注](images/x.jpg)
    [^1]: 注释内容

用法：
    python extract.py <输入文件> -o <工作目录> [--title 书名] [--author 作者]
输出：
    <工作目录>/book.md、<工作目录>/images/*，以及分章检查报告（打印到 stderr）
"""
import argparse
import logging
import re
import shutil
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

import cn2an
import yaml
from bs4 import BeautifulSoup
from charset_normalizer import from_bytes
from natsort import natsorted

log = logging.getLogger("extract")

# ---------- 标题识别正则 ----------
NUM = r"[零〇一二两三四五六七八九十百千万\d０-９]+"
# 卷/部/集/篇 → 一级标题
VOL_RE = re.compile(rf"^(第{NUM}[卷部集篇](?:[\s:：·—-]+.{{0,30}})?|卷{NUM}(?:[\s:：·—-]+.{{0,30}})?)$")
# 章/回/节 + 常见特殊章节 → 二级标题
CHAP_RE = re.compile(
    rf"^(第{NUM}[章回节话](?:[\s:：·—-]*.{{0,30}})?"
    r"|(?:序章|序言|序|楔子|引子|引言|前言|自序|尾声|终章|后记|跋|番外|附录|致谢|参考文献|作者的话)(?:[\s:：·—-]*.{0,30})?"
    r"|Chapter\s+\d+.{0,40})$",
    re.I,
)
CHAP_NUM_RE = re.compile(rf"第({NUM})[章回节话]")
IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
CJK_END = "。！？…”」』）)》】.!?:：;；~～—"


def classify_heading(line: str):
    """返回 1（卷）/ 2（章）/ None。标题行一般不长，且不以句号结尾。"""
    s = line.strip()
    if not s or len(s) > 40 or s.endswith(("。", "，", ",")):
        return None
    if VOL_RE.match(s):
        return 1
    if CHAP_RE.match(s):
        return 2
    return None


def normalize_title(s: str) -> str:
    """“第一章   标题”→“第一章 标题”：合并空白，章号与标题之间补一个空格。"""
    s = re.sub(r"\s+", " ", s.strip())
    return re.sub(rf"^(第{NUM}[卷部集篇章回节话])[:：·—-]*\s*(?=\S)", r"\1 ", s)


def read_text(path: Path) -> str:
    """自动识别编码（GBK/GB18030/UTF-8/UTF-16 等）读取文本。"""
    raw = path.read_bytes()
    best = from_bytes(raw).best()
    if best is None:
        raise ValueError(f"无法识别文本编码：{path}")
    enc = best.encoding
    # GB2312/GBK 识别结果统一按超集 GB18030 解码，避免生僻字乱码
    if enc.lower() in {"gb2312", "gbk", "cp936"}:
        enc = "gb18030"
    log.info("读取 %s，编码=%s", path.name, enc)
    return raw.decode(enc, errors="replace")


def lines_to_md(lines, default_chapter=None):
    """把纯文本行（每行一个段落）识别标题后转成 md 行。"""
    out = []
    if default_chapter and not any(classify_heading(l) for l in lines[:50]):
        out.append(f"## {default_chapter}")
    for line in lines:
        s = line.strip().strip("　﻿")
        if not s:
            continue
        level = classify_heading(s)
        if level:
            out.append(("# " if level == 1 else "## ") + normalize_title(s))
        elif re.fullmatch(r"[*＊·.。\-—=~～\s]{3,}", s):
            out.append("***")  # 场景分隔符
        else:
            out.append(s)
    return out


# ---------- 各格式解析 ----------
def from_txt(path: Path, img_dir: Path):
    text = read_text(path).replace("\r\n", "\n").replace("\r", "\n")
    return lines_to_md(text.split("\n"), default_chapter=path.stem)


def from_md(path: Path, img_dir: Path):
    """已是 markdown：原样保留，复制相对路径引用到的图片。"""
    text = read_text(path)
    for ref in re.findall(r"!\[[^\]]*\]\(([^)\s]+)", text):
        src = (path.parent / ref).resolve()
        if src.exists():
            shutil.copy(src, img_dir / src.name)
            text = text.replace(f"]({ref}", f"](images/{src.name}")
        else:
            log.warning("md 引用的图片不存在：%s", ref)
    return text.split("\n")


def note_key(anchor: str) -> str:
    """mammoth 锚点 footnote-3 → 注释编号 3。"""
    return re.sub(r"\D", "", anchor) or anchor


def html_to_md(html: str):
    """把 mammoth 输出的 HTML 转成 md 行（标题、段落、图片、脚注）。"""
    soup = BeautifulSoup(html, "lxml")
    notes = {}
    # mammoth 脚注：<li id="footnote-N"><p>内容 <a href="#footnote-ref-N">↑</a></p></li>
    for li in soup.select('li[id^="footnote-"], li[id^="endnote-"]'):
        for a in li.select('a[href^="#footnote-ref"], a[href^="#endnote-ref"]'):
            a.decompose()
        notes[li["id"]] = li.get_text(" ", strip=True)
        li.decompose()
    # 正文中的脚注引用 → [^N]
    for sup in soup.select("sup"):
        a = sup.find("a", href=re.compile(r"^#(foot|end)note-"))
        if a:
            sup.replace_with(f"[^{note_key(a['href'][1:])}]")
    out = []
    for el in soup.body.find_all(["h1", "h2", "h3", "h4", "p", "img", "li", "blockquote"], recursive=True):
        if el.name == "img":
            out.append(f"![{el.get('alt', '')}]({el['src']})")
            continue
        if el.find_parent(["p", "li", "blockquote"]) and el.name != "li":
            continue
        for img in el.find_all("img"):  # 段落内图片单独成行
            out.append(f"![{img.get('alt', '')}]({img['src']})")
            img.decompose()
        txt = el.get_text("", strip=True)
        if not txt:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            # Word 标题样式：h1 若识别为卷则作卷，否则作章；h3+ 降级为章内小标题
            lvl = classify_heading(txt) or (2 if el.name in ("h1", "h2") else 3)
            out.append("#" * lvl + " " + normalize_title(txt))
        elif el.name == "blockquote":
            out.append("> " + txt)
        else:
            out.append(txt)
    # 没有任何标题样式时，回退到正则识别
    if not any(l.startswith("#") for l in out):
        log.warning("docx 未使用标题样式，改用正则识别章节")
        out = lines_to_md(out)
    out += [""] + [f"[^{note_key(k)}]: {v}" for k, v in notes.items()]
    return out


def from_docx(path: Path, img_dir: Path):
    import mammoth

    counter = [0]

    def save_image(image):
        counter[0] += 1
        ext = image.content_type.split("/")[-1].replace("jpeg", "jpg")
        name = f"{path.stem}_img{counter[0]:03d}.{ext}"
        with image.open() as f:
            (img_dir / name).write_bytes(f.read())
        return {"src": f"images/{name}", "alt": image.alt_text or ""}

    result = mammoth.convert_to_html(path.open("rb"), convert_image=mammoth.images.img_element(save_image))
    for m in result.messages:
        log.debug("mammoth: %s", m)
    log.info("docx 提取图片 %d 张", counter[0])
    return html_to_md(result.value)


def from_pdf(path: Path, img_dir: Path):
    import fitz

    doc = fitz.open(path)
    toc_titles = {normalize_title(t) for _, t, _ in doc.get_toc()}
    pages, n_img = [], 0
    for pno, page in enumerate(doc):
        lines = [l.strip() for l in page.get_text("text").split("\n")]
        pages.append(lines)
        for img in page.get_images(full=True):
            pix = fitz.Pixmap(doc, img[0])
            if pix.width < 200 or pix.height < 200:  # 丢弃装饰小图/图标
                continue
            if pix.n - pix.alpha >= 4:  # CMYK → RGB
                pix = fitz.Pixmap(fitz.csRGB, pix)
            n_img += 1
            name = f"pdf_p{pno + 1:04d}_{n_img}.png"
            pix.save(img_dir / name)
            pages[-1].append(f"![](images/{name})")
    if sum(len("".join(p)) for p in pages) < 50 * len(pages):
        raise ValueError("PDF 几乎没有文字层，疑似扫描件，需先 OCR 后再制作")
    # 页眉页脚：在超过 30% 页面重复出现的短行，以及纯页码
    freq = Counter(l for p in pages for l in set(p) if 0 < len(l) < 30)
    noise = {l for l, c in freq.items() if c > max(3, len(pages) * 0.3)}
    merged, buf = [], ""
    for p in pages:
        for l in p:
            if not l or l in noise or re.fullmatch(r"[-—\s]*\d+[-—\s]*|第?\d+页", l):
                continue
            if l.startswith("![") or classify_heading(l) or normalize_title(l) in toc_titles:
                if buf:
                    merged.append(buf)
                    buf = ""
                merged.append(l if l.startswith("![") else normalize_title(l))
                continue
            buf += l
            # PDF 是硬换行：行尾为句末标点才视为段落结束
            if l[-1] in CJK_END:
                merged.append(buf)
                buf = ""
    if buf:
        merged.append(buf)
    log.info("PDF %d 页，提取图片 %d 张，过滤页眉页脚 %d 种", len(pages), n_img, len(noise))
    out = lines_to_md(merged, default_chapter=path.stem)
    # PDF 书签中的标题即使不符合正则也提升为章
    return [("## " + l) if l in toc_titles and not l.startswith("#") else l for l in out]


def from_zip(path: Path, img_dir: Path):
    """压缩包：内部文本文件按自然顺序拼接，图片原样复制（文件名含 cover/封面 的作封面）。"""
    tmp = Path(tempfile.mkdtemp())
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            # 修正 Windows 打包的 GBK 文件名
            if not info.flag_bits & 0x800:
                try:
                    info.filename = info.filename.encode("cp437").decode("gbk")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    log.warning("zip 内文件名编码无法识别，保持原样：%s", info.filename)
            z.extract(info, tmp)
    files = natsorted([p for p in tmp.rglob("*") if p.is_file() and not p.name.startswith((".", "__MACOSX"))
                       and "__MACOSX" not in p.parts], key=lambda p: str(p.relative_to(tmp)))
    out = []
    for f in files:
        ext = f.suffix.lower()
        if ext in IMG_EXT:
            shutil.copy(f, img_dir / f.name)
            log.info("zip 图片：%s", f.name)
        elif ext in PARSERS and ext != ".zip":
            out += PARSERS[ext](f, img_dir) + [""]
        else:
            log.warning("zip 内不支持的文件已跳过：%s", f.name)
    shutil.rmtree(tmp)
    return out


PARSERS = {".txt": from_txt, ".md": from_md, ".docx": from_docx, ".pdf": from_pdf, ".zip": from_zip}


# ---------- 分章质量检查 ----------
def check_chapters(md_lines):
    """打印章节统计：断序/重复章号、超长/过短章节，帮助人工复核分章。"""
    heads = [(i, l) for i, l in enumerate(md_lines) if re.match(r"#{1,2} ", l)]
    if not heads:
        log.error("未识别到任何章节标题，请检查原文或手动在 book.md 中补充 ## 标题")
        return
    nums, sizes = [], []
    for k, (i, l) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(md_lines)
        sizes.append((l, sum(len(x) for x in md_lines[i + 1:end])))
        m = CHAP_NUM_RE.search(l)
        if m:
            try:
                nums.append((int(cn2an.cn2an(m.group(1).translate(str.maketrans("０１２３４５６７８９", "0123456789")), "smart")), l))
            except ValueError:
                log.warning("章号无法解析：%s", l)
    vols = sum(1 for _, l in heads if l.startswith("# "))
    log.info("识别到 %d 卷、%d 章", vols, len(heads) - vols)
    for (a, la), (b, lb) in zip(nums, nums[1:]):
        if b == 1 and a != 0:
            continue  # 分卷后章号重新从 1 开始
        if b != a + 1:
            log.warning("章号不连续：『%s』→『%s』（可能漏章/重复/误识别）", la, lb)
    for l, n in sizes:
        if n > 30000:
            log.warning("章节过长（%d 字），可能漏识别标题：%s", n, l)
        elif n < 50 and not l.startswith("# "):
            log.warning("章节过短（%d 字），可能把正文误识别为标题：%s", n, l)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True, help="工作目录")
    ap.add_argument("--title")
    ap.add_argument("--author", default="佚名")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    ext = args.input.suffix.lower()
    if ext not in PARSERS:
        sys.exit(f"不支持的格式：{ext}（支持 {', '.join(PARSERS)}）。.doc 请先另存为 .docx")
    img_dir = args.out / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    body = PARSERS[ext](args.input, img_dir)

    # 封面：图片名含 cover/封面 的优先
    cover = next((p.name for p in natsorted(img_dir.iterdir()) if re.search(r"cover|封面", p.name, re.I)), None)
    meta = {"title": args.title or args.input.stem, "author": args.author, "language": "zh-CN",
            "description": "", "publisher": "", "cover": f"images/{cover}" if cover else ""}
    md = "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n\n"
    # 段落之间空一行（md 段落语义）；连续多个空行压缩
    md += re.sub(r"\n{3,}", "\n\n", "\n\n".join(body)) + "\n"
    (args.out / "book.md").write_text(md, encoding="utf-8")
    check_chapters(body)
    log.info("已生成 %s（封面：%s）", args.out / "book.md", cover or "无，将自动生成")


if __name__ == "__main__":
    main()
