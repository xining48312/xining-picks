"""Check release HTML and optionally capture mobile previews."""

import argparse
import base64
from bisect import bisect_right
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, unquote, urljoin, urlsplit
from xml.parsers import expat


ROOT = Path(__file__).resolve().parents[1]
SITE = "https://xining48312.github.io/xining-picks/"
SITE_HOST = urlsplit(SITE).hostname
SITE_PREFIX = urlsplit(SITE).path
PREVIEWS = ROOT.parent / "drafts/previews/precheck-375"
SHORT_HOST = "s.shopee.tw"
AFFILIATE_REL = ["sponsored", "nofollow", "noopener"]
SHOPPING_DOMAINS = (
    "shopee.tw", "shop.ee", "shope.ee", "momo.com.tw", "momoshop.com.tw",
    "momomall.com.tw", "pchome.com.tw", "pcstore.com.tw", "books.com.tw",
    "buy.yahoo.com", "bid.yahoo.com", "mall.yahoo.com", "shopping.yahoo.com",
    "buy.yahoo.com.tw", "bid.yahoo.com.tw", "mall.yahoo.com.tw", "shopping.yahoo.com.tw",
    "shopping.udn.com", "ruten.com.tw", "etmall.com.tw", "pcone.com.tw",
    "feebee.com.tw", "biggo.com.tw", "amzn.to",
)
MARKETPLACE = re.compile(r"(?:^|\.)(?:amazon|rakuten|coupang|feebee|shopee)\.[a-z.]+$")
PLACEHOLDER = re.compile(r"待補連結|連結準備中|〔[^〕]*〕")
UPDATE_LABEL = re.compile(r"更新日[：:\s]*$")
URL_START = re.compile(r"^(?:https?://|//)", re.IGNORECASE)
MULTI_URL = re.compile(r"(?:^|[\s,])((?:https?://|//)[^\s,]+)", re.IGNORECASE)
ARTICLE_TYPES = {
    "Article", "BlogPosting", "LiveBlogPosting", "NewsArticle", "Report",
    "ScholarlyArticle", "SocialMediaPosting", "TechArticle",
}
# Each product's Shopee button appears in these places; all must use the rank card's short link.
SHOP_REGIONS = {"quick-list": ("快速結論", "li"), "compare-table": ("對照表", "tr"), "compare-cards": ("手機卡片", "li")}
RANK_ID = re.compile(r"rank-([1-9][0-9]*)")
RANK_HREF = re.compile(r"#rank-([1-9][0-9]*)")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# Pages that repeat facts from the posts they link to. Models there must still be in the linked post;
# price and wattage ranges on post cards must equal the linked post's quick conclusion (.quick-picks),
# and the date on a post card must be the linked post's JSON-LD datePublished.
SUMMARY_PAGES = ("index.html", "category/*.html", "posts/taofang-yongdian.html")
CARD_PAGES = ("index.html", "category/*.html")
# A post card's <time>: 2026-11-27, 2026/11/27, 2026.11.27, 2026年11月27日, or without the year 11-27,
# --11-27 (HTML yearless date), 11/27 or 11月27日.
CARD_DATE = re.compile(r"(?<!\d)(?:(\d{4})\s*[-/.年]\s*|--)?(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?!\d)")
# A <time> on a post card is its publish date unless a label names another date: right before it (更新 2026-11-29,
# 價格查詢日：11-28) or right after it with no other date following (11-28 查價, but not 11-26 更新 11-29).
# Labels are read within the phrase, which ends at separators and block edges: 家電・租屋　·　2026-11-27　·　比較 4 款.
OTHER_DATE = r"(?:更新|修訂|查詢|查價|核對)"
LABEL_BEFORE = re.compile(rf"{OTHER_DATE}[日期時間]*[於在]?\s*[：:]?\s*$")
LABEL_AFTER = re.compile(rf"^\s*[（(]?\s*{OTHER_DATE}")
PHRASE_END = re.compile(r"[·・•|｜,，、;；。\n]")
POST_FILE = re.compile(r"posts/[^/]+\.html")
NO_TEXT_TAGS = {"head", "title", "script", "style", "template"}
# Elements that start a new line or box, so the text on either side never runs together. Every other tag is
# inline and adds nothing to the visible text: RE-J205<em>TRM</em> reads as RE-J205TRM, not RE-J205 TRM.
BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "body", "br", "caption", "dd", "details", "dialog", "div",
    "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hgroup", "hr", "html", "legend", "li", "main", "menu", "nav", "ol", "p", "pre", "search",
    "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
# Only these characters collapse into one space when a browser renders text; U+3000 and NBSP stay as written.
HTML_SPACE = re.compile(r"[ \t\n\f\r]+")
LINK_BLOCK_TAGS = {"a", "p", "dd", "li", "tr"}
CARD_CLASS = re.compile(r"(?:^|-)card$")
# A model runs over letters, digits and hyphens on both pages, so ABC123 is neither ABC123-PRO nor XABC123.
MODEL_CHARS = "0-9A-Za-z-"
# Unmarked models such as TAC-06HT; spans with class="model-code" are always models.
MODEL_TOKEN = re.compile(rf"(?<![{MODEL_CHARS}])[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*(?![{MODEL_CHARS}])")
# The whole number, decimals included, so NT$2,780–3,290.50 is not read as NT$2,780–3,290.
NUMBER = r"\d(?:[\d,]*\d)?(?:\.\d+)?"
# Prices are captured with any commas and dots, then must be written as 2,780 or 2780: a misplaced thousands
# separator (NT$27,80) makes the range unreadable instead of reading as 2780 once the commas are dropped.
PRICE_NUMBER = r",*\d(?:[\d,.]*\d)?"
PRICE_FORMAT = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
BAD_PRICE = "金額格式錯誤（千分位逗號後須剛好 3 位數字，例如 2,780，也可寫 2780）"
# Hyphens, dashes, minus signs and tildes, half- or full-width.
RANGE_TO = r"\s*(?:[-\u2010-\u2015\u2212\ufe63\uff0d~\uff5e\u301c]|至|到)\s*"
# Capture the complete numeric token before validating comma placement.
RANGES = (
    ("價格區間", re.compile(rf"NT\$\s*({PRICE_NUMBER})(?:{RANGE_TO}(?:NT\$\s*)?({PRICE_NUMBER}))?"), PRICE_FORMAT),
    ("功率範圍", re.compile(rf"(?<![0-9A-Za-z.,])({NUMBER})\s*W?{RANGE_TO}({NUMBER})\s*W(?![A-Za-z])"), None),
)
TITLE_PAGES = ("index.html", "category/*.html", "posts/*.html")
RELATED_MARKERS = {"related", "related-cards", "related-card", "further-reading"}
QUOTED_TITLE = re.compile(r"摘自[ \t\n\f\r]*〈([^〈〉]*)〉")


def domain_matches(host, domain):
    return host == domain or host.endswith("." + domain)


def site_file(url, page=""):
    """Map a project URL or a page-relative reference to the checkout."""
    parsed = urlsplit(urljoin(urljoin(SITE, page), url))
    if parsed.scheme not in {"http", "https"} or parsed.hostname != SITE_HOST:
        return None
    path = unquote(parsed.path)
    if not path.startswith(SITE_PREFIX):
        return None
    local = path[len(SITE_PREFIX):]
    if path.endswith("/"):
        local += "index.html"
    if not (ROOT / local).resolve().is_relative_to(ROOT):
        return None
    return local


def read_sitemap():
    entries = []
    entry = None
    field = None
    parser = expat.ParserCreate(namespace_separator=" ")

    def start(name, attrs):
        nonlocal entry, field
        name = name.rsplit(" ", 1)[-1]
        if name == "url":
            entry = {"line": parser.CurrentLineNumber}
        elif entry is not None and name in {"loc", "lastmod"}:
            field = name
            entry[field] = (parser.CurrentLineNumber, "")

    def characters(text):
        if field is not None:
            line, value = entry[field]
            entry[field] = (line, value + text)

    def end(name):
        nonlocal entry, field
        name = name.rsplit(" ", 1)[-1]
        if name == "url":
            entries.append(entry)
            entry = None
        elif name == field:
            field = None

    parser.StartElementHandler = start
    parser.CharacterDataHandler = characters
    parser.EndElementHandler = end
    parser.Parse((ROOT / "sitemap.xml").read_bytes(), True)
    return entries


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.links = []
        self.meta = {}
        self.noindex = []
        self.cover_images = []
        self.update_times = []
        self.placeholders = []
        self.json_blocks = []
        self.figures = []
        self.script_line = None
        self.script_data = []
        self.update_time = None
        self.last_text = ""
        self.feed(source)
        self.close()
        self.placeholders.extend(
            (source.count("\n", 0, m.start()) + 1, f"殘留佔位文字 {m.group()}")
            for m in PLACEHOLDER.finditer(source)
        )

    def handle_starttag(self, tag, attributes):
        attrs = {key: value or "" for key, value in attributes}
        line = self.getpos()[0]
        classes = attrs.get("class", "").split()
        for key, value in attrs.items():
            value = value.strip()
            if key in {"srcset", "imagesrcset", "ping"}:
                self.links.extend((line, url, None) for url in MULTI_URL.findall(value))
            elif key != "xmlns" and URL_START.match(value):
                rel = attrs.get("rel", "").split() if tag == "a" and key == "href" else None
                self.links.append((line, value, rel))
        if tag == "meta":
            name = attrs.get("name", "").strip().lower()
            content = attrs.get("content", "").strip()
            if name == "robots" and "noindex" in re.split(r"[\s,]+", content.lower()):
                self.noindex.append(line)
            if attrs.get("http-equiv", "").lower() == "refresh":
                if match := re.search(r";\s*url\s*=\s*(.+)", content, re.IGNORECASE):
                    self.links.append((line, match[1].strip("'\" "), None))
            prop = attrs.get("property", "").strip().lower()
            if prop:
                self.meta.setdefault(prop, []).append((line, content))
        if tag == "figure":
            self.figures.append("article-cover" in classes)
        if tag == "img" and any(self.figures):
            self.cover_images.append((line, attrs.get("src", "").strip()))
        if "btn-placeholder" in classes:
            self.placeholders.append((line, "殘留 class btn-placeholder"))
        if "data-shopee-url" in attrs:
            value = attrs["data-shopee-url"].strip()
            if not value or "<" in value or PLACEHOLDER.search(value):
                self.placeholders.append((line, "data-shopee-url 未填"))
        if tag == "time" and UPDATE_LABEL.search(self.last_text):
            self.update_time = (line, attrs.get("datetime"), [])
        if tag == "script" and attrs.get("type", "").strip().lower() == "application/ld+json":
            self.script_line = line
            self.script_data = []

    def handle_data(self, data):
        if self.script_line is not None:
            self.script_data.append((self.getpos()[0], data))
        else:
            if data.strip():
                self.last_text = data.strip()
            if self.update_time is not None:
                self.update_time[2].append(data)

    def handle_endtag(self, tag):
        if tag == "figure" and self.figures:
            self.figures.pop()
        if tag == "time" and self.update_time is not None:
            line, attr, text = self.update_time
            self.update_times.append((line, attr, "".join(text).strip()))
            self.update_time = None
        if tag == "script" and self.script_line is not None:
            line = self.script_data[0][0] if self.script_data else self.script_line
            data = "".join(part for _, part in self.script_data)
            self.json_blocks.append((line, data))
            self.script_line = None


def is_short_link(url):
    try:
        return (urlsplit(url.strip()).hostname or "").rstrip(".").lower() == SHORT_HOST
    except ValueError:
        return False


class ShopLinks(HTMLParser):
    """Collect Shopee short links per product in the quick list, table, cards and rank cards."""

    def __init__(self, source):
        super().__init__()
        self.stack = []
        self.rows = []
        self.cards = {}
        self.regions = set()
        self.stray = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = {key: value or "" for key, value in attributes}
        line = self.getpos()[0]
        region, rank, row = self.stack[-1][1:] if self.stack else (None, None, None)
        for name in SHOP_REGIONS.keys() & set(attrs.get("class", "").split()):
            region, rank, row = name, None, None
            self.regions.add(name)
        if match := RANK_ID.fullmatch(attrs.get("id", "").strip()):
            region, rank, row = "rank", int(match[1]), None
            self.cards.setdefault(rank, {"line": line, "links": []})
        if region in SHOP_REGIONS and row is None and tag == SHOP_REGIONS[region][1]:
            row = {"region": region, "line": line, "ranks": set(), "links": []}
            self.rows.append(row)
        if tag == "a":
            href = attrs.get("href", "").strip()
            if row is not None and (match := RANK_HREF.fullmatch(href)):
                row["ranks"].add(int(match[1]))
            if is_short_link(href):
                if row is not None:
                    row["links"].append((line, href))
                elif region == "rank":
                    self.cards[rank]["links"].append((line, href))
                else:
                    self.stray.append((line, href))
        if tag not in VOID_TAGS:
            self.stack.append((tag, region, rank, row))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return


def check_shop_links(source, report):
    """Every product's short link must be identical in the quick list, table, cards and rank card."""
    links = ShopLinks(source)
    if not links.regions and not links.stray and not any(card["links"] for card in links.cards.values()) \
            and not any(row["links"] for row in links.rows):
        return
    for line, url in links.stray:
        report(line, f"蝦皮短連結不在快速結論、對照表、手機卡片或逐款卡片內：{url}")

    expected = {}
    for rank, card in sorted(links.cards.items()):
        urls = [url for _, url in card["links"]]
        if len(urls) != 1:
            report(card["line"], f"逐款第 {rank} 款應有 1 個蝦皮短連結，找到 {len(urls)} 個")
        if urls:
            expected[rank] = urls[0]
    owners = {}
    for rank, url in expected.items():
        if url in owners:
            report(links.cards[rank]["line"], f"第 {owners[url]} 款與第 {rank} 款用了同一個蝦皮短連結 {url}")
        owners.setdefault(url, rank)

    for region, (label, _) in SHOP_REGIONS.items():
        if region not in links.regions:
            report(1, f"缺少{label}，無法核對各款蝦皮短連結")
            continue
        seen = {}
        for row in links.rows:
            if row["region"] != region or not (row["ranks"] or row["links"]):
                continue
            if len(row["ranks"]) != 1:
                report(row["line"], f"{label}這一列找不到唯一的 #rank-N 型號連結")
                continue
            rank = next(iter(row["ranks"]))
            if rank in seen:
                report(row["line"], f"{label}第 {rank} 款重複出現（另見第 {seen[rank]} 行）")
                continue
            seen[rank] = row["line"]
            urls = [url for _, url in row["links"]]
            if len(urls) != 1:
                report(row["line"], f"{label}第 {rank} 款應有 1 個蝦皮短連結，找到 {len(urls)} 個")
            elif rank not in expected:
                report(row["line"], f"{label}第 {rank} 款找不到對應的逐款卡片 #rank-{rank} 短連結")
            elif urls[0] != expected[rank]:
                report(
                    row["line"],
                    f"{label}第 {rank} 款短連結 {urls[0]} 與逐款卡片（第 {links.cards[rank]['line']} 行）"
                    f"{expected[rank]} 不同",
                )
        for rank in sorted(expected.keys() - seen.keys()):
            report(links.cards[rank]["line"], f"{label}缺少第 {rank} 款的蝦皮短連結")


def json_nodes(value):
    yield value
    children = value.values() if isinstance(value, dict) else value
    if isinstance(value, (dict, list)):
        for child in children:
            yield from json_nodes(child)


def json_constant(value):
    raise ValueError(f"JSON 不允許 {value}")


def check_json(page, report):
    dates = {"datePublished": [], "dateModified": []}
    if page.script_line is not None:
        report(page.script_line, "JSON-LD 缺少 </script>")
    for line, source in page.json_blocks:
        try:
            data = json.loads(source, parse_constant=json_constant)
        except json.JSONDecodeError as exc:
            report(line + exc.lineno - 1, f"JSON-LD 無法解析（{exc.msg}）")
            continue
        except ValueError as exc:
            report(line, f"JSON-LD 無法解析（{exc}）")
            continue
        for node in json_nodes(data):
            if isinstance(node, str) and URL_START.match(node):
                token = json.dumps(node, ensure_ascii=False)
                offset = source.find(token)
                page.links.append((line + source.count("\n", 0, max(0, offset)), node, None))
            if not isinstance(node, dict):
                continue
            kinds = node.get("@type", [])
            if isinstance(kinds, str):
                kinds = [kinds]
            is_article = isinstance(kinds, list) and any(
                isinstance(kind, str) and kind.rsplit("/", 1)[-1] in ARTICLE_TYPES
                for kind in kinds
            )
            if is_article or ("@type" not in node and dates.keys() & node.keys()):
                for name, fields in dates.items():
                    if name in node:
                        match = re.search(rf'"{name}"\s*:', source)
                        field_line = line + source.count("\n", 0, match.start()) if match else line
                        fields.append((field_line, node[name]))
    return dates


def check_link(url, rel, allowed, report, line):
    if not URL_START.match(url):
        return
    try:
        host = (urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        host = ""
    if not host:
        report(line, f"外連網址格式錯誤：{url}")
    elif host != SHORT_HOST and (
        MARKETPLACE.search(host) or any(domain_matches(host, item) for item in SHOPPING_DOMAINS)
    ):
        report(line, f"黑名單購物網域 {host}：{url}")
    elif not any(domain_matches(host, item) for item in allowed):
        report(line, f"未列入白名單的網域 {host}。若為非購物資訊來源，加入 precheck-allow.txt")
    elif host == SHORT_HOST and rel is not None and rel != AFFILIATE_REL:
        report(line, '蝦皮短連結須使用 rel="sponsored nofollow noopener"')


def calendar_date(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    chinese = re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", value)
    try:
        if chinese:
            return date(*(int(part) for part in chinese.groups()))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.match(r"^\d{4}-\d{2}-\d{2}[T ]", value):
            return datetime.fromisoformat(value).date()
    except ValueError:
        pass
    return None


def check_dates(fields, fallback_line, report):
    valid = []
    for name, values in fields:
        if not values:
            report(fallback_line, f"缺 {name}")
        for line, value in values:
            day = calendar_date(value)
            if day is None:
                report(line, f"{name} 日期缺漏或格式錯誤：{value!r}")
            else:
                valid.append((line, name, day))
    if len({day for _, _, day in valid}) > 1:
        details = "、".join(f"{name}={day}" for _, name, day in valid)
        report(valid[0][0], f"日期不一致：{details}")


def check_image(src, path, line, name, report):
    try:
        local = site_file(src, path) if src else None
        exists = local is not None and (ROOT / local).is_file()
    except (OSError, ValueError):
        exists = False
    if not exists:
        report(line, f"{name} 缺少本地檔案：{src or '未填路徑'}")


def check_page(path, page, published, sitemap_entry, allowed, errors, source=""):
    def report(line, reason):
        errors.append(f"{path}:{line} {reason}")

    dates = check_json(page, report)
    for line, url, rel in page.links:
        check_link(url, rel, allowed, report, line)

    images = page.meta.get("og:image", [])
    if not images:
        report(1, "缺 og:image")
    for line, src in images:
        check_image(src, path, line, "og:image", report)
    if not published:
        return

    check_shop_links(source, report)
    for line in page.noindex:
        report(line, "已發布文章含 meta robots noindex")
    for line, reason in page.placeholders:
        report(line, reason)
    if not page.cover_images:
        report(1, "缺文章頂部封面圖（.article-cover img）")
    for line, src in page.cover_images:
        check_image(src, path, line, "封面圖", report)

    published_time = page.meta.get("article:published_time", [])
    modified_time = page.meta.get("article:modified_time", [])
    check_dates(
        [
            ("article:published_time", published_time),
            ("JSON-LD datePublished", dates["datePublished"]),
        ],
        1,
        report,
    )
    lastmod = []
    if sitemap_entry is None:
        report(1, "已發布文章未列入 sitemap.xml")
    else:
        line, value = sitemap_entry.get("lastmod", (sitemap_entry["line"], ""))
        if value.strip():
            if calendar_date(value) is None:
                errors.append(f"sitemap.xml:{line} {path} 的 lastmod 日期格式錯誤：{value.strip()!r}")
            else:
                lastmod.append((modified_time[0][0] if modified_time else 1, value))
        else:
            errors.append(f"sitemap.xml:{line} {path} 缺 lastmod")

    updates = [(line, visible) for line, _, visible in page.update_times]
    datetime_attrs = [(line, attr) for line, attr, _ in page.update_times if attr is not None]
    modified_fields = [
        ("article:modified_time", modified_time),
        ("JSON-LD dateModified", dates["dateModified"]),
        ("可見更新日 <time>", updates),
    ]
    if datetime_attrs:
        modified_fields.append(("<time> datetime", datetime_attrs))
    if lastmod:
        modified_fields.append(("sitemap lastmod", lastmod))
    check_dates(modified_fields, 1, report)


def linked_post(href, page):
    """The other post (posts/*.html) that href points to; links back to the same page do not count."""
    try:
        local = site_file(href.strip(), page)
    except (OSError, ValueError):
        return None
    if local and local != page and local != "posts/post-template.html" and POST_FILE.fullmatch(local):
        return local
    return None


class Element:
    """A tag with its line, children (elements or (line, text) pieces) and the posts linked inside it."""

    def __init__(self, tag, attrs, line, parent):
        self.tag = tag
        self.attrs = attrs
        self.classes = attrs.get("class", "").split()
        self.line = line
        self.parent = parent
        self.children = []
        self.links = set()
        # For <a>: the other post its href points to, and the href's #fragment.
        self.post = None
        self.fragment = ""

    def lineage(self):
        node = self
        while node is not None:
            yield node
            node = node.parent

    def descendants(self):
        for child in self.children:
            if isinstance(child, Element):
                yield child
                yield from child.descendants()

    def texts(self, skip=lambda element: False):
        """(parent element, line, text) for visible text, without head, script or style."""
        for child in self.children:
            if not isinstance(child, Element):
                yield (self, *child)
            elif child.tag not in NO_TEXT_TAGS and not skip(child):
                yield from child.texts(skip)

    def text(self):
        """Visible text with whitespace collapsed."""
        return " ".join("".join(text for _, _, text in self.texts()).split())


class Tree(HTMLParser):
    def __init__(self, source, path):
        super().__init__()
        self.path = path
        self.root = self.current = Element("", {}, 1, None)
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = {key: value or "" for key, value in attributes}
        element = Element(tag, attrs, self.getpos()[0], self.current)
        self.current.children.append(element)
        if tag == "a" and (post := linked_post(attrs.get("href", ""), self.path)):
            element.post = post
            element.fragment = attrs["href"].strip().partition("#")[2]
            for node in element.lineage():
                node.links.add(post)
        if tag not in VOID_TAGS:
            self.current = element

    def handle_endtag(self, tag):
        for node in self.current.lineage():
            if node.tag == tag:
                self.current = node.parent
                return

    def handle_data(self, data):
        self.current.children.append((self.getpos()[0], data))


def visible_pieces(element, skip=lambda element: False):
    """(parent, line, text) pieces in reading order, with None where a block-level or skipped element starts or ends."""
    for child in element.children:
        if not isinstance(child, Element):
            yield (element, *child)
        elif child.tag not in NO_TEXT_TAGS:
            skipped = skip(child)
            edge = child.tag in BLOCK_TAGS or skipped
            if edge:
                yield None
            if not skipped:
                yield from visible_pieces(child, skip)
            if edge:
                yield None


class VisibleText:
    """Text as a browser shows it: tags add nothing, and a block-level element begins a new line."""

    def __init__(self, element, skip=lambda element: False, separator=""):
        self.starts, self.pieces, parts, size = [], [], [], 0
        for piece in visible_pieces(element, skip):
            text = "\n" if piece is None else piece[2]
            if piece is not None:
                if parts:
                    parts.append(separator)
                    size += len(separator)
                self.starts.append(size)
                self.pieces.append(piece)
            parts.append(text)
            size += len(text)
        self.text = "".join(parts)

    def locate(self, position):
        """(parent element, line) of the text piece at position."""
        index = max(bisect_right(self.starts, position) - 1, 0)
        parent, line, text = self.pieces[index]
        return parent, line + text.count("\n", 0, position - self.starts[index])


def collapse(text):
    """Text with each run of HTML whitespace shown as one space, as rendered."""
    return HTML_SPACE.sub(" ", text).strip(" ")


def find_ranges(element):
    """Read comparable price and wattage ranges, and retain malformed prices for diagnostics."""
    found = []
    for label, pattern, number_format in RANGES:
        # Keep wattage extraction compatible with adjacent labels such as 12–35W</b><span>LG.
        visible = VisibleText(element, separator="" if number_format else " ")
        for match in pattern.finditer(visible.text):
            numbers = tuple(number for number in match.groups() if number is not None)
            kind = label
            if number_format and not all(number_format.fullmatch(number) for number in numbers):
                key = None
                if len(numbers) == 1:
                    kind = "價格"
            elif len(numbers) == 1:
                continue
            else:
                key = (label, *(Decimal(number.replace(",", "")) for number in numbers))
            _, line = visible.locate(match.start())
            found.append((match.start(), line, kind, collapse(match[0]), key))
    return [item[1:] for item in sorted(found, key=lambda item: item[0])]


class Article:
    """Body text, quick-conclusion ranges and publish date of a post that a summary page links to."""

    def __init__(self, path):
        self.path = path
        source = (ROOT / path).read_text(encoding="utf-8")
        # The JSON-LD datePublished that check_page compares with article:published_time.
        fields = check_json(Page(source), lambda line, reason: None)["datePublished"]
        self.published = sorted({day for _, value in fields if (day := calendar_date(value))})
        tree = Tree(source, path)
        main = next((node for node in tree.root.descendants() if node.tag == "main"), tree.root)
        # Visible text, so RE-J205<em>TRM</em> is the model RE-J205TRM and never the model RE-J205.
        self.text = VisibleText(main).text
        quick = [node for node in tree.root.descendants() if "quick-picks" in node.classes]
        self.has_quick = bool(quick)
        found = [item for node in quick for item in find_ranges(node)]
        self.ranges = [item for item in found if item[3] is not None]
        self.unreadable = [item for item in found if item[3] is None]
        self.keys = {key for *_, key in self.ranges}

    def mentions(self, model):
        return re.search(rf"(?<![{MODEL_CHARS}]){re.escape(model)}(?![{MODEL_CHARS}])", self.text) is not None


def looks_like_model(token):
    digits = sum(char.isdigit() for char in token)
    letters = len(token) - digits - token.count("-")
    return len(token) >= 5 and letters >= 2 and digits >= 1 and ("-" in token or digits >= 3)


def page_models(tree):
    """(element, line, model) for class="model-code" spans and unmarked model numbers in the body."""
    body = next((node for node in tree.root.descendants() if node.tag == "body"), tree.root)
    for node in body.descendants():
        if "model-code" in node.classes and not any(item.tag in NO_TEXT_TAGS for item in node.lineage()):
            if model := node.text():
                yield node, node.line, model
    # Read from the visible text like the linked post, so a model split by an inline tag stays one model.
    visible = VisibleText(body, skip=lambda node: "model-code" in node.classes)
    for match in MODEL_TOKEN.finditer(visible.text):
        if looks_like_model(match[0]):
            yield *visible.locate(match.start()), match[0]


def link_block(element):
    """Closest card, link, paragraph, list item or table row around element that links to another post."""
    for node in element.lineage():
        if node.links and (node.tag in LINK_BLOCK_TAGS or any(CARD_CLASS.search(name) for name in node.classes)):
            return node
    return None


def check_models(tree, linked, report):
    """A model named in a card, link, paragraph, list item or table row must still be in the post it links to."""
    for element, line, model in page_models(tree):
        block = link_block(element)
        # Prose without its own link falls back to every post this page links to.
        posts = (block or tree.root).links
        articles = linked(posts, line)
        if not articles or any(article.mentions(model) for article in articles):
            continue
        if block is None:
            report(line, f"型號 {model} 所在區塊沒有連到文章，本頁連結的 {len(posts)} 篇文章內文也都沒有這個型號")
        else:
            report(line, f"型號 {model} 不在所連結的文章 {'、'.join(sorted(posts))} 內文中")


def check_cards(tree, linked, report):
    """NT$ and W ranges on a post card must equal ranges in the linked post's quick conclusion."""
    for card in tree.root.descendants():
        if "post-card" not in card.classes or not card.links:
            continue
        posts = "、".join(sorted(card.links))
        found = find_ranges(card)
        # A price that cannot be read as an NT$ range must not pass unchecked.
        for line, label, text, key in found:
            if key is None:
                report(line, f"卡片{label}「{text}」讀不出：{BAD_PRICE}，無法和 {posts} 的快速結論核對")
        for band in (node for node in card.descendants() if "post-price-band" in node.classes):
            if not any(label.startswith("價格") for _, label, _, _ in find_ranges(band)):
                report(band.line, f"卡片價格欄「{band.text()}」讀不出 NT$ 價格區間，無法和 {posts} 的快速結論核對")
        ranges = [item for item in found if item[3] is not None]
        articles = linked(card.links, card.line) if ranges else []
        if not articles:
            continue
        quick = [article for article in articles if article.has_quick]
        for line, label, text, key in ranges:
            if not quick:
                report(line, f'卡片{label} {text} 無法核對：{posts} 沒有快速結論區塊（class="quick-picks"）')
            elif not any(key in article.keys for article in quick):
                values = "、".join(dict.fromkeys(
                    value for article in quick for _, kind, value, _ in article.ranges if kind == label
                ))
                if values or not any(kind == label for article in quick for _, kind, _, _ in article.unreadable):
                    report(line, f"卡片{label} {text} 與 {posts} 的快速結論不一致（快速結論：{values or '沒有' + label}）")


def text_around(container, target):
    """Visible text of container before and after target, with block-level edges as line breaks."""
    before, after = [], []
    side = before

    def walk(node):
        nonlocal side
        for child in node.children:
            if child is target:
                side = after
            elif not isinstance(child, Element):
                side.append(HTML_SPACE.sub(" ", child[1]))
            elif child.tag not in NO_TEXT_TAGS:
                edge = "\n" if child.tag in BLOCK_TAGS else ""
                side.append(edge)
                walk(child)
                side.append(edge)

    walk(container)
    return "".join(before), "".join(after)


def names_other_date(time, card):
    """Whether a label in the phrase around time says it is an update or lookup date rather than the publish date."""
    container = next(node for node in time.lineage() if node is card or node.tag in BLOCK_TAGS)
    before, after = text_around(container, time)
    text = time.text()
    match = CARD_DATE.search(text)
    split = match.span() if match else (len(text), len(text))
    before = PHRASE_END.split(before + text[:split[0]])[-1]
    after = PHRASE_END.split(text[split[1]:] + after)[0]
    return bool(LABEL_BEFORE.search(before) or (LABEL_AFTER.search(after) and not CARD_DATE.search(after)))


def card_day(value):
    """(year or None, month, day) of the first date in value; None if it has none, False if that date does not exist."""
    match = CARD_DATE.search(value)
    if not match:
        return None
    year, month, day = (int(part) if part else None for part in match.groups())
    try:
        date(year or 2000, month, day)  # 2000 is a leap year, so a yearless 02-29 exists.
    except ValueError:
        return False
    return year, month, day


def same_day(value, published):
    year, month, day = value
    return year in (None, published.year) and (month, day) == (published.month, published.day)


def check_card_dates(tree, linked, report):
    """The date on a post card must equal the JSON-LD datePublished of the post the card links to."""
    for time in (node for node in tree.root.descendants() if node.tag == "time"):
        card = next((node for node in time.lineage() if "post-card" in node.classes), None)
        if card is None or not card.links:
            continue
        attr, text = time.attrs.get("datetime", "").strip(), time.text()
        attr_day, text_day = card_day(attr), card_day(text)
        if (attr_day is None and text_day is None) or names_other_date(time, card):
            continue  # Not a calendar date (a reading time such as datetime="PT5M"), or not the publish date.
        shown = f'{text}（datetime="{attr}"）' if text and attr and text != attr else text or f'datetime="{attr}"'
        posts = "、".join(sorted(card.links))
        if False in (attr_day, text_day):
            report(time.line, f"卡片日期「{shown}」不是有效日期，無法和 {posts} 的發布日核對")
            continue
        if text and text_day is None:
            report(time.line, f"卡片日期「{shown}」的顯示文字讀不出日期，無法和 {posts} 的發布日核對")
            continue
        days = [day for day in (attr_day, text_day) if day]
        articles = linked(card.links, time.line)
        dated = [article for article in articles if article.published]
        if articles and not dated:
            report(time.line, f"卡片日期 {shown} 無法核對：{posts} 沒有可讀的 JSON-LD datePublished")
        elif dated and not any(
            all(same_day(day, published) for day in days) for article in dated for published in article.published
        ):
            expected = "、".join(
                f"{article.path} 的發布日 {'、'.join(map(str, article.published))}" for article in dated
            )
            report(time.line, f"卡片日期 {shown} 與所連文章 {expected}（JSON-LD datePublished）不一致")



def glob_pages(patterns):
    return sorted({
        file.relative_to(ROOT).as_posix()
        for pattern in patterns
        for file in ROOT.glob(pattern)
        if file.is_file()
    })


def check_summaries(errors):
    """Check models and card numbers that summary pages copy from the posts they link to."""
    articles = {}
    checked_prices = set()

    def article(path):
        if path not in articles:
            try:
                articles[path] = Article(path)
            except FileNotFoundError:
                articles[path] = "不存在"
            except (OSError, UnicodeError) as exc:
                articles[path] = f"無法讀取（{exc}）"
        return articles[path]

    card_pages = set(glob_pages(CARD_PAGES))
    for path in glob_pages(SUMMARY_PAGES):
        try:
            tree = Tree((ROOT / path).read_text(encoding="utf-8"), path)
        except (OSError, UnicodeError):
            continue  # Unreadable published pages are reported by check_release.
        found = []
        missing = set()

        def report(line, reason):
            found.append((line, reason))

        def linked(posts, line):
            readable = []
            for post in sorted(posts):
                result = article(post)
                if isinstance(result, Article):
                    readable.append(result)
                elif post not in missing:
                    missing.add(post)
                    report(line, f"連到的文章 {post} {result}，無法核對型號與數字")
            return readable

        check_models(tree, linked, report)
        if path in card_pages:
            check_cards(tree, linked, report)
            check_card_dates(tree, linked, report)
            for post in sorted(tree.root.links - checked_prices):
                checked_prices.add(post)
                target = article(post)
                if isinstance(target, Article):
                    errors.extend(
                        f"{post}:{line} 快速結論的{label}「{value}」讀不出：{BAD_PRICE}"
                        for line, label, value, _ in target.unreadable
                    )
        errors.extend(f"{path}:{line} {reason}" for line, reason in sorted(found, key=lambda item: item[0]))


def read_pages(patterns):
    """{path: HTML} for the readable pages matching patterns, without the post template."""
    sources = {}
    for path in glob_pages(patterns):
        if path == "posts/post-template.html":
            continue
        try:
            sources[path] = (ROOT / path).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue  # Unreadable published pages are reported by check_release.
    return sources


def page_title(tree):
    """(visible text of the page's only <h1>, None), or (None, why there is no single <h1>)."""
    headings = [
        node for node in tree.root.descendants()
        if node.tag == "h1" and not any(item.tag in NO_TEXT_TAGS for item in node.lineage())
    ]
    if len(headings) == 1:
        return collapse(VisibleText(headings[0]).text), None
    return None, f"有 {len(headings)} 個 <h1>" if headings else "沒有 <h1>"


def in_related_section(anchor):
    for node in anchor.lineage():
        if RELATED_MARKERS.intersection(node.classes) or node.attrs.get("id") in RELATED_MARKERS:
            return True
        if node.tag == "section" and any(
            heading.tag == "h2" and heading.text() == "延伸閱讀"
            and (heading.parent is node or heading.parent.tag == "header" and heading.parent.parent is node)
            for heading in node.descendants()
        ):
            return True
    return False


def check_titles(sources):
    """Compare article Twitter titles, related links and homepage attributions with article headings."""
    trees = {path: Tree(source, path) for path, source in sources.items()}
    titles = {path: page_title(tree) for path, tree in trees.items() if POST_FILE.fullmatch(path)}
    errors = []
    for path, tree in trees.items():
        found = []

        def compare(line, label, value, post):
            if post not in titles:
                return
            heading, problem = titles[post]
            if problem:
                found.append((line, f"{label}「{value}」無法核對：{post} {problem}"))
            elif value != heading:
                found.append((line, f"{label}「{value}」與 {post} 的 <h1> 不同，應為「{heading}」"))

        for node in tree.root.descendants():
            if node.tag == "meta" and path in titles and any(
                node.attrs.get(attr, "").strip().lower() == "twitter:title" for attr in ("name", "property")
            ):
                compare(node.line, "twitter:title", collapse(node.attrs.get("content", "")), path)

            if node.tag != "a" or not node.post:
                continue
            if in_related_section(node) and not RANK_ID.fullmatch(node.fragment):
                card = next((parent for parent in node.lineage() if "related-card" in parent.classes), node)
                if card is not node:
                    article_links = [child for child in card.descendants() if child.tag == "a" and child.post]
                    if article_links != [node]:
                        card = node
                headings = [child for child in card.descendants() if child.tag in {"h2", "h3", "h4", "h5", "h6"}]
                if not headings and "related-card" in card.classes:
                    headings = [child for child in card.descendants() if child.tag == "strong"]
                for title in headings or [node]:
                    compare(title.line, "延伸閱讀標題", collapse(VisibleText(title).text), node.post)

        if path == "index.html":
            visible = VisibleText(tree.root)
            for match in QUOTED_TITLE.finditer(visible.text):
                parent, line = visible.locate(match.start())
                # An enclosing link identifies the source even when the card contains several links.
                anchor = next((node for node in parent.lineage() if node.tag == "a" and node.post), None)
                block = anchor or link_block(parent)
                if block and len(block.links) == 1 and not RANK_ID.fullmatch(block.fragment):
                    compare(line, "摘自標題", collapse(match[1]), next(iter(block.links)))

        errors.extend(f"{path}:{line} {reason}" for line, reason in sorted(found, key=lambda item: item[0]))
    return errors


def check_release():
    errors = []
    sitemap = {}
    for entry in read_sitemap():
        line, loc = entry.get("loc", (entry["line"], ""))
        try:
            path = site_file(loc.strip()) if URL_START.match(loc.strip()) else None
        except (OSError, ValueError):
            path = None
        if path is None:
            errors.append(f"sitemap.xml:{line} loc 必須指向站內頁面：{loc.strip()!r}")
        else:
            sitemap[path] = entry

    allowed = {
        line.strip().lower().rstrip(".")
        for line in (ROOT / "tools/precheck-allow.txt").read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    posts = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.glob("posts/*.html")
        if path.name != "post-template.html"
    }
    published = []
    for path in sorted(sitemap.keys() | posts):
        try:
            source = (ROOT / path).read_text(encoding="utf-8")
            page = Page(source)
        except (OSError, UnicodeError) as exc:
            if path in sitemap:
                line = sitemap[path].get("loc", (sitemap[path]["line"], ""))[0]
                errors.append(f"sitemap.xml:{line} 無法讀取 {path}（{exc}）")
            else:
                errors.append(f"{path}:1 無法讀取頁面（{exc}）")
            continue

        is_post = Path(path).parent == Path("posts") and path != "posts/post-template.html"
        is_published = is_post and (path in sitemap or not page.noindex)
        if is_published:
            published.append(path)
        if is_published or path in sitemap:
            check_page(path, page, is_published, sitemap.get(path), allowed, errors, source)
    check_summaries(errors)
    errors.extend(check_titles(read_pages(TITLE_PAGES)))
    return published, errors


@contextmanager
def running_process(args, **kwargs):
    with subprocess.Popen(args, **kwargs) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


class MessagePipe:
    def __init__(self, stream, separator):
        self.stream = stream
        self.separator = separator
        self.buffer = bytearray()

    def read(self, deadline):
        with selectors.DefaultSelector() as selector:
            selector.register(self.stream, selectors.EVENT_READ)
            while (end := self.buffer.find(self.separator)) < 0:
                if not selector.select(max(0, deadline - time.monotonic())):
                    raise TimeoutError("等待子程序回應逾時")
                chunk = os.read(self.stream.fileno(), 65536)
                if not chunk:
                    raise RuntimeError("子程序提前結束")
                self.buffer.extend(chunk)
            message = bytes(self.buffer[:end])
            del self.buffer[:end + len(self.separator)]
            return message


class Chrome:
    def __init__(self, process):
        self.process = process
        self.messages = MessagePipe(process.stdout, b"\x00")
        self.last_id = 0
        self.session = None

    def call(self, method, **params):
        self.last_id += 1
        request = {"id": self.last_id, "method": method, "params": params}
        if self.session is not None:
            request["sessionId"] = self.session
        self.process.stdin.write(json.dumps(request).encode() + b"\x00")
        self.process.stdin.flush()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            message = json.loads(self.messages.read(deadline))
            if message.get("id") != self.last_id:
                continue
            if "error" in message:
                raise RuntimeError(f"{method}：{message['error']['message']}")
            return message["result"]
        raise TimeoutError(f"{method} 回應逾時")

    def evaluate(self, expression, await_promise=False):
        response = self.call(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=await_promise
        )
        if "exceptionDetails" in response:
            raise RuntimeError("Chrome 無法讀取頁面的繪製狀態")
        return response["result"].get("value")

    def capture(self, url, dest):
        navigation = self.call("Page.navigate", url=url)
        if navigation.get("errorText"):
            raise RuntimeError(f"無法載入頁面：{navigation['errorText']}")
        ready = f"location.href === {json.dumps(url)} && document.readyState === 'complete'"
        deadline = time.monotonic() + 20
        while not self.evaluate(ready):
            if time.monotonic() >= deadline:
                raise TimeoutError("等待頁面載入逾時")
            time.sleep(0.1)

        sizes = self.evaluate(
            """(async () => {
                const images = Array.from(document.images);
                for (const image of images) image.loading = 'eager';
                await Promise.allSettled([document.fonts.ready, ...images.map(i => i.decode())]);
                await new Promise(resolve => requestAnimationFrame(resolve));
                const root = document.documentElement;
                return {width: root.scrollWidth, height: root.scrollHeight};
            })()""",
            await_promise=True,
        )
        result = self.call(
            "Page.captureScreenshot", format="png", captureBeyondViewport=True,
            clip={"x": 0, "y": 0, "width": 375, "height": sizes["height"], "scale": 1},
        )
        dest.write_bytes(base64.b64decode(result["data"], validate=True))
        return sizes["width"]


def screenshots(paths):
    if not paths:
        return []
    chrome_command = shutil.which("google-chrome")
    if not chrome_command:
        return ["tools/precheck.py:1 找不到 google-chrome，無法截圖"]

    errors = []
    server_args = [
        sys.executable, "-u", "-m", "http.server", "0", "--bind", "127.0.0.1",
        "--directory", str(ROOT),
    ]
    try:
        with tempfile.TemporaryDirectory(prefix="precheck-chrome-") as profile:
            with (Path(profile) / "server.log").open("w+b") as server_log:
                try:
                    with running_process(
                        server_args, stdout=subprocess.PIPE, stderr=server_log
                    ) as server:
                        announcement = MessagePipe(server.stdout, b"\n").read(time.monotonic() + 10)
                        match = re.search(rb"port ([0-9]+)", announcement)
                        if not match:
                            raise RuntimeError("無法識別 http.server 連接埠")
                        base = f"http://127.0.0.1:{int(match[1])}/"
                        errors.extend(capture_pages(chrome_command, profile, base, paths))
                except (OSError, RuntimeError) as exc:
                    server_log.seek(0)
                    lines = server_log.read().decode(errors="replace").splitlines()
                    detail = f"{exc}；{lines[-1]}" if lines else str(exc)
                    errors.append(f"tools/precheck.py:1 本機截圖服務失敗（{detail}）")
    except OSError as exc:
        errors.append(f"tools/precheck.py:1 無法準備截圖環境（{exc}）")
    return errors


def capture_pages(command, profile, base, paths):
    # Chrome uses descriptors 3 and 4 for null-delimited CDP messages.
    args = [
        "/bin/sh", "-c", 'exec 3<&0 4>&1; exec "$@" </dev/null >&2', "chrome",
        command, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
        "--remote-debugging-pipe", f"--user-data-dir={profile}", "about:blank",
    ]
    errors = []
    with (Path(profile) / "chrome.log").open("w+b") as chrome_log:
        try:
            with running_process(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=chrome_log
            ) as process:
                chrome = Chrome(process)
                target = chrome.call("Target.createTarget", url="about:blank")
                attached = chrome.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)
                chrome.session = attached["sessionId"]
                chrome.call("Page.enable")
                chrome.call(
                    "Emulation.setDeviceMetricsOverride", width=375, height=800,
                    deviceScaleFactor=1, mobile=True,
                )
                PREVIEWS.mkdir(parents=True, exist_ok=True)
                for path in paths:
                    dest = PREVIEWS / f"{Path(path).stem}.png"
                    try:
                        width = chrome.capture(urljoin(base, quote(path)), dest)
                    except (OSError, RuntimeError, ValueError) as exc:
                        errors.append(f"{path}:1 截圖失敗（{exc}）")
                        continue
                    if width > 375:
                        errors.append(f"{path}:1 出現橫向捲動（{width} / 375 px），截圖 {dest}")
                    else:
                        print(f"{path}:1 無橫向捲動（{width} / 375 px），截圖 {dest}")
        except (OSError, RuntimeError, ValueError) as exc:
            chrome_log.seek(0)
            lines = chrome_log.read().decode(errors="replace").splitlines()
            detail = f"{exc}；{lines[-1]}" if lines else str(exc)
            errors.append(f"tools/precheck.py:1 Chrome 截圖服務失敗（{detail}）")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="發布前檢查")
    parser.add_argument("--screenshots", action="store_true", help="截取 375px 文章全頁預覽")
    args = parser.parse_args(argv)
    try:
        published, errors = check_release()
    except expat.ExpatError as exc:
        published, errors = [], [f"sitemap.xml:{exc.lineno} XML 無法解析（{exc}）"]
    except (OSError, UnicodeError) as exc:
        published, errors = [], [f"{getattr(exc, 'filename', None) or 'tools/precheck.py'}:1 {exc}"]

    if args.screenshots:
        errors.extend(screenshots(published))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"發布前檢查通過（已發布文章 {len(published)} 篇）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
