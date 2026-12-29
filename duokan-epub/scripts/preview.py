#!/usr/bin/env python3
"""在无头 Chromium 中以「手机版多看」的版式模拟渲染 EPUB 主要页面，输出日间/夜间预览拼图。

模拟要点（与多看手机端一致的部分）：
  * 视口 390×844 CSS px、DPR 3（≈1170×2532 物理像素，常见全面屏手机）
  * CSS 多栏分页（column-width = 页宽），每页一屏；顶部书名/章名、底部页码
  * 页边距：左右 ~24px、上下 ~48px；正文默认字体回退到系统宋体
  * spine 中 properties 含 duokan-page-fullscreen 的页面：去边距、图片铺满屏（优先用 ~slim 图）
  * 夜间模式：背景 #121212，文字强制浅灰（多看夜间会改写正文颜色），图片亮度降低 15%
  * a.duokan-footnote 弹注：额外截取一张「点击注释后的弹窗」示意
这是视觉近似，不等同于真机；最终务必在真机多看中抽检。

用法：
    python preview.py book.epub -o preview/ [--pages cover,title,chapter,body,appendix,figure,footnote]
输出：
    preview/day_*.png、preview/night_*.png、preview/preview_grid.png（上排日间、下排夜间）
"""
import argparse
import logging
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

log = logging.getLogger("preview")
VW, VH, DPR = 390, 844, 3
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 24, 48, 44

# 多看风格的阅读器外壳：分页 + 页眉页脚 + 日夜主题。书内 CSS 优先级保持不变（外壳规则写在最前）
SHELL_CSS = """
html { margin:0 !important; padding:0 !important; font-family:"Songti SC","STSong","SimSun",serif; }
html, body { height:%(h)dpx !important; }
body { margin:0 !important; padding:%(mt)dpx %(mx)dpx %(mb)dpx !important; box-sizing:border-box !important;
       column-width:%(cw)dpx !important; column-gap:%(gap)dpx !important; column-fill:auto !important;
       overflow:visible !important; }
img { max-width:100%%; max-height:%(maxh)dpx; }
/* 弹注内容在正文中隐藏（多看行为） */
aside[epub|type~="footnote"], .duokan-footnote-content { display:none; }
"""
FULLSCREEN_CSS = """
body { padding:0 !important; column-width:%(w)dpx !important; column-gap:0 !important; }
body * { margin:0 !important; padding:0 !important; }
img, svg { display:block !important; width:%(w)dpx !important; height:%(h)dpx !important;
           max-width:none !important; max-height:none !important; object-fit:cover !important; }
"""
NIGHT_CSS = """
html { background:#121212 !important; }
body, body * { color:#9a9a9a !important; border-color:#444 !important; }
h1, h2, h3, h1 *, h2 *, h3 * { color:#b8b8b8 !important; }
body, body *:not(img):not(svg) { background-color:transparent !important; }
img { filter:brightness(.85); }
"""
DAY_BG, NIGHT_BG = "#fbfaf7", "#121212"


def load_epub(epub: Path, tmp: Path):
    """解压 EPUB，返回 (opf 所在目录, spine 列表[(xhtml 路径, properties)], 书名)。"""
    with zipfile.ZipFile(epub) as z:
        z.extractall(tmp)
    container = BeautifulSoup((tmp / "META-INF/container.xml").read_text("utf-8"), "xml")
    opf_path = tmp / container.find("rootfile")["full-path"]
    opf = BeautifulSoup(opf_path.read_text("utf-8"), "xml")
    manifest = {i["id"]: i for i in opf.find_all("item")}
    spine = []
    for ref in opf.find("spine").find_all("itemref"):
        item = manifest[ref["idref"]]
        spine.append((opf_path.parent / item["href"], ref.get("properties", "")))
    return spine, opf.find("dc:title").get_text()


def pick_pages(spine, wanted):
    """按文件名约定挑出各类代表页（build_epub.py 生成的文件名有固定前缀）。"""
    def first(pat, exclude=None):
        for p, props in spine:
            if re.search(pat, p.name) and not (exclude and re.search(exclude, p.name)):
                return p, props
        return None

    chapters = [(p, pr) for p, pr in spine if re.match(r"chap\d+", p.name)]
    picks = {
        "cover": first(r"^cover"),
        "title": first(r"^title"),
        "intro": first(r"^intro"),
        "volume": first(r"^vol\d+"),
        "chapter": chapters[0] if chapters else None,
        "body": chapters[min(1, len(chapters) - 1)] if chapters else None,
        "figure": next(((p, pr) for p, pr in chapters if "duokan-image-single" in p.read_text("utf-8")), None),
        "footnote": next(((p, pr) for p, pr in chapters if "duokan-footnote" in p.read_text("utf-8")), None),
        "appendix": first(r"^appx"),
    }
    out = []
    for k in wanted:
        if picks.get(k):
            out.append((k, *picks[k]))
        else:
            log.warning("书中没有可预览的「%s」页，已跳过", k)
    return out


def render(page, path: Path, props: str, kind: str, night: bool, book_title: str, out_png: Path, selector=None):
    """渲染单页：注入外壳 CSS，按页类型滚动到目标分页后截图。"""
    page.goto(path.as_uri())
    page.wait_for_load_state("load")
    full = "duokan-page-fullscreen" in props
    css = SHELL_CSS % dict(h=VH, mt=MARGIN_TOP, mx=MARGIN_X, mb=MARGIN_BOTTOM,
                           cw=VW - 2 * MARGIN_X, gap=2 * MARGIN_X, maxh=VH - MARGIN_TOP - MARGIN_BOTTOM)
    if full:
        css += FULLSCREEN_CSS % dict(w=VW, h=VH)
        # 长屏优先使用 ~slim 图（多看行为：屏幕高宽比大时选 slim）
        page.evaluate("""() => document.querySelectorAll('img').forEach(img => {
            const slim = img.getAttribute('src').replace(/(\\.[a-z]+)$/i, '~slim$1');
            const probe = new Image(); probe.onload = () => img.src = slim; probe.src = slim; })""")
        page.wait_for_timeout(300)
    if night:
        css += NIGHT_CSS
    page.add_style_tag(content=css)
    page.evaluate(f"document.documentElement.style.background = '{NIGHT_BG if night else DAY_BG}'")
    page.wait_for_timeout(200)

    # 定位要截的分页：正文页取第 2 页（展示连续正文），插图/注释页滚到对应元素所在页
    col = VW
    target = 0
    if kind == "body":
        target = 1 if page.evaluate("document.body.scrollWidth") > col * 1.5 else 0
    elif sel := {"figure": "div.duokan-image-single img", "footnote": "a.duokan-footnote"}.get(kind, selector):
        # 滚到目标元素所在分页（插图、注释、--extra 指定的特殊排版块）
        x = page.evaluate("s => { const e = document.querySelector(s); return e ? e.getBoundingClientRect().left : -1 }", sel)
        if x < 0:
            log.error("页面 %s 中找不到元素 %s，截取首页", path.name, sel)
        target = max(0, int(x // col))
    page.evaluate(f"window.scrollTo({target * col}, 0)")

    if kind == "footnote":  # 模拟点击注释后的多看弹窗
        note = page.evaluate("""() => {
            const a = document.querySelector('a.duokan-footnote');
            const t = document.querySelector(a.getAttribute('href'));
            const r = a.getBoundingClientRect();
            return {text: (t.closest('li') || t).innerText.trim(), y: r.bottom};
        }""")
        page.evaluate("""([text, y, night]) => {
            const d = document.createElement('div');
            d.textContent = text;
            Object.assign(d.style, {position:'fixed', left:'16px', right:'16px', top:(y + 12) + 'px',
              padding:'14px 16px', borderRadius:'10px', font:'15px/1.6 "Songti SC",serif', zIndex:99,
              background: night ? '#2a2a2a' : '#fff', color: night ? '#aaa' : '#333',
              boxShadow:'0 4px 18px rgba(0,0,0,.25)'});
            document.documentElement.appendChild(d);
        }""", [note["text"][:200], min(note["y"], VH - 200), night])

    page.screenshot(path=str(out_png))
    if not full:
        decorate(out_png, night, book_title, target + 1)


def decorate(png: Path, night: bool, title: str, pageno: int):
    """叠加多看式页眉（书名）与页脚（页码），浅灰小字。"""
    im = Image.open(png).convert("RGB")
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT, 11 * DPR)
    color = (110, 110, 110) if night else (160, 160, 160)
    d.text((MARGIN_X * DPR, 18 * DPR), title[:20], font=font, fill=color)
    d.text((im.width - MARGIN_X * DPR, im.height - 22 * DPR), str(pageno), font=font, fill=color, anchor="ra")
    im.save(png)


def grid(day, night, labels, out: Path):
    """拼图：每列一种页面，上排日间、下排夜间，顶部标注页面类型。"""
    scale = 0.4
    w, h = int(VW * DPR * scale), int(VH * DPR * scale)
    pad, head = 24, 70
    canvas = Image.new("RGB", (pad + len(day) * (w + pad), head + 2 * (h + pad) + pad), "#e6e6e6")
    d = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(FONT, 30)
    for i, (dp, np_, lb) in enumerate(zip(day, night, labels)):
        x = pad + i * (w + pad)
        d.text((x + w // 2, head // 2), lb, font=font, fill="#333", anchor="mm")
        for j, src in enumerate((dp, np_)):
            canvas.paste(Image.open(src).resize((w, h), Image.LANCZOS), (x, head + j * (h + pad)))
    d.text((8, head + h // 2), "日", font=font, fill="#666")
    d.text((8, head + h + pad + h // 2), "夜", font=font, fill="#666")
    canvas.save(out, quality=90)


LABELS = {"cover": "封面", "title": "扉页", "intro": "简介", "volume": "卷首页", "chapter": "章节首页",
          "body": "正文页", "figure": "配图", "footnote": "注释弹窗", "appendix": "附录页"}
FONT = next((f for f in ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Light.ttc",
                         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                         "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"] if Path(f).exists()), None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("epub", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True)
    ap.add_argument("--pages", default="cover,title,chapter,body,figure,footnote,appendix")
    ap.add_argument("--extra", action="append", default=[], metavar="标签=文件名#CSS选择器",
                    help="追加预览任意页面中的某个元素所在分页，如 --extra 符咒=chap0055.xhtml#div.spell，可多次使用")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not FONT:
        raise SystemExit("未找到中文字体，请安装 Noto Sans CJK（apt install fonts-noto-cjk）")

    args.out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    try:
        spine, title = load_epub(args.epub, tmp)
        pages = [(k, p, pr, None) for k, p, pr in pick_pages(spine, args.pages.split(","))]
        by_name = {p.name: (p, pr) for p, pr in spine}
        for ex in args.extra:
            m = re.fullmatch(r"([^=]+)=([^#]+)#(.+)", ex)
            if not m or m.group(2) not in by_name:
                log.error("--extra 参数无效或文件不在 spine 中：%s", ex)
                continue
            LABELS[m.group(1)] = m.group(1)
            pages.append((m.group(1), *by_name[m.group(2)], m.group(3)))
        day, night, labels = [], [], []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": VW, "height": VH}, device_scale_factor=DPR)
            page = ctx.new_page()
            page.on("console", lambda m: m.type == "error" and log.warning("页面报错：%s", m.text))
            for kind, path, props, sel in pages:
                for is_night, bucket in ((False, day), (True, night)):
                    png = args.out / f"{'night' if is_night else 'day'}_{kind}.png"
                    render(page, path, props, kind, is_night, title, png, sel)
                    bucket.append(png)
                labels.append(LABELS[kind])
                log.info("已渲染：%s（%s）", LABELS[kind], path.name)
            browser.close()
        grid(day, night, labels, args.out / "preview_grid.png")
        log.info("预览拼图：%s", args.out / "preview_grid.png")
    finally:
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
