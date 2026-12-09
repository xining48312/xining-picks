from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import re
import unittest
from unittest.mock import patch

from tools import precheck


POST = "posts/guide.html"
PUBLISHED = "2026-11-27"
MODIFIED = "2026-11-28"
COVER = "images/cover.jpg"
SOCIAL_IMAGE = "images/social.jpg"
OG_IMAGE = f'<meta property="og:image" content="{precheck.SITE}{SOCIAL_IMAGE}">'
SHORT = "https://s.shopee.tw/Example"
OTHER = "https://s.shopee.tw/Other1"
TITLE = "比較文"
GOOD_LINK = f'<a href="{SHORT}" rel="sponsored nofollow noopener">價格</a>'


def shop_link(url):
    return f'<a class="btn-shop" href="{url}" rel="sponsored nofollow noopener">價格</a>'


def products(quick=SHORT, table=SHORT, cards=SHORT, rank=SHORT, *, regions=("quick", "table", "cards")):
    """One product placed in the quick list, table, mobile cards and its rank card."""
    parts = {
        "quick": f'<ol class="quick-list"><li><a href="#rank-1">型號</a>{shop_link(quick) if quick else ""}</li></ol>',
        "table": (
            '<table class="compare-table"><thead><tr><th>商品</th></tr></thead><tbody><tr>'
            f'<th><a href="#rank-1">型號</a></th><td><img src="x.jpg">{shop_link(table) if table else ""}</td>'
            "</tr></tbody></table>"
        ),
        "cards": f'<ul class="compare-cards"><li><a href="#rank-1">型號</a>{shop_link(cards) if cards else ""}</li></ul>',
    }
    blocks = [parts[name] for name in regions]
    blocks.append(f'<article class="rank-card" id="rank-1"><div class="rank-actions">{GOOD_LINK.replace(SHORT, rank)}</div></article>')
    return "\n".join(blocks)


PRODUCTS = products()

OTHER_POST = "posts/other.html"
CIRCUIT_GUIDE = "posts/taofang-yongdian.html"
GUIDE_QUICK = """<section class="quick-picks" id="quick">
<ul class="quick-stats">
  <li><b>NT$2,780–3,290</b><span>官網價（2026-11-29 查詢）</span></li>
  <li><b>1,050–1,280W</b><span>5 款的消耗功率</span></li>
</ul>
</section>"""
GUIDE_MODELS = '<p>東元 <span class="model-code">YM2012CB</span>、聲寶 <span class="model-code">RE-J205TRM</span>；電鍋 600W 是大同 TAC-06HT</p>'
OTHER_QUICK = """<section aria-labelledby="quick-heading" class="quick-picks" id="quick">
<ul class="quick-stats"><li><b>NT$1,049–1,290</b><span>主價位帶</span></li><li><b>1,200W–1,500W</b><span>高檔或額定功率</span></li></ul>
</section>"""
OTHER_MODELS = '<p>Panasonic <span class="model-code">EH-NE74</span></p>'
MINUS, HYPHEN = "\u2212", "\u2010"  # minus sign and Unicode hyphen, not the ASCII "-"


def summary_page(*body):
    """Body markup starts on line 4."""
    return "<!doctype html>\n<title>摘要頁</title>\n<body>\n" + "\n".join(body) + "\n</body>\n"


def circuit_guide(*body):
    # noindex keeps the fixture out of the published-post checks; the summary checks still read it.
    return summary_page('<meta name="robots" content="noindex">', *body)


def post_card(href, *lines):
    """A home or category post card; its lines start on the card's third line."""
    return f'<a class="post-card post-card--lg" href="{href}">\n<h3>比較文</h3>\n' + "\n".join(lines) + "\n</a>"


def card_meta(time):
    """A post card's meta line, as on the home and category pages."""
    return f'<small class="post-meta">家電・租屋　·　{time}　·　比較 5 款</small>'


def model_card(href, model, *details):
    spans = "".join(f"<span>{detail}</span>" for detail in details)
    return f'<a class="model-card" href="{href}"><strong>1. 品牌 <span class="model-code">{model}</span></strong>{spans}</a>'


def circuit_row(href, label, model):
    return f'<tr><th scope="row"><a href="{href}">{label}</a> <span class="model-code">{model}</span></th><td class="num">1,000</td></tr>'


class SiteTestCase(unittest.TestCase):
    """A one-post site in a temporary directory."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(precheck, "ROOT", self.root))
        self.article = f"""<!doctype html>
<meta property="article:published_time" content="{PUBLISHED}">
<meta property="article:modified_time" content="{MODIFIED}">
{OG_IMAGE}
<script type="application/ld+json">
{{"@context": "https://schema.org", "@type": "Article",
 "datePublished": "{PUBLISHED}", "dateModified": "{MODIFIED}"}}
</script>
<figure class="article-cover"><img src="../{COVER}"></figure>
<h1 class="page-title">{TITLE}</h1>
<p>更新日 <time datetime="{MODIFIED}">{MODIFIED}</time></p>
{PRODUCTS}
"""
        self.write(POST, self.article)
        self.write("tools/precheck-allow.txt", "s.shopee.tw\nschema.org\ngov.tw\nxining48312.github.io\n")
        self.write(COVER, "cover image fixture")
        self.write(SOCIAL_IMAGE, "social image fixture")
        self.write_sitemap()

    def write(self, path, contents):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(contents, encoding="utf-8")

    def write_sitemap(self, *pages, lastmod=MODIFIED):
        pages = pages or (POST,)
        entries = "".join(
            f"  <url><loc>{precheck.SITE}{path}</loc><lastmod>{lastmod}</lastmod></url>\n"
            for path in pages
        )
        self.write("sitemap.xml", f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{entries}</urlset>\n')

    def change_article(self, before, after):
        self.assertIn(before, self.article)
        self.write(POST, self.article.replace(before, after, 1))

    def run_cli(self):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = precheck.main([])
        return status, output.getvalue(), errors.getvalue()

    def assert_rejected(self, *messages, path=POST):
        status, _, errors = self.run_cli()
        self.assertEqual(status, 1, errors)
        for message in messages:
            self.assertTrue(
                any(line.startswith(f"{path}:") and message in line for line in errors.splitlines()),
                errors,
            )
        for line in errors.splitlines():
            self.assertRegex(line, r"^.+:\d+ .+")


class PrecheckTest(SiteTestCase):
    def test_healthy_site_passes_and_unscheduled_draft_is_skipped(self):
        draft = '<meta name="robots" content="noindex"><button class="btn-placeholder">待補連結</button>'
        self.write("posts/draft.html", draft)
        self.write("posts/post-template.html", draft.removeprefix('<meta name="robots" content="noindex">'))
        self.write(POST, self.article + '<a href="https://data.gov.tw/dataset/1">資料</a>')
        status, output, errors = self.run_cli()
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("已發布文章 1 篇", output)

    def test_momo_link_is_rejected_even_if_whitelisted(self):
        for extra in ("", "momoshop.com.tw\n"):
            with self.subTest(extra=extra):
                self.write("tools/precheck-allow.txt", "s.shopee.tw\nschema.org\nxining48312.github.io\n" + extra)
                self.write(POST, self.article + '<a href="https://www.momoshop.com.tw/product/123">商品</a>')
                self.assert_rejected("黑名單購物網域 www.momoshop.com.tw")

    def test_unknown_domain_gets_allowlist_hint_on_a_sitemap_page(self):
        self.write_sitemap(POST, "about.html")
        self.write("about.html", f'{OG_IMAGE}\n<a href="https://source.example/page">來源</a>')
        self.assert_rejected("未列入白名單的網域 source.example", "加入 precheck-allow.txt", path="about.html")

    def test_shopee_product_link_is_rejected(self):
        self.change_article(GOOD_LINK, '<a href="https://shopee.tw/product/123/456">商品</a>')
        self.assert_rejected("黑名單購物網域 shopee.tw")

    def test_short_link_requires_exact_rel_tokens_in_order(self):
        for rel in ("", ' rel="nofollow sponsored noopener"', ' rel="sponsored nofollow noopener noreferrer"'):
            with self.subTest(rel=rel):
                self.change_article(GOOD_LINK, f'<a href="https://s.shopee.tw/Example"{rel}>商品</a>')
                self.assert_rejected('蝦皮短連結須使用 rel="sponsored nofollow noopener"')

    def test_published_placeholders_are_rejected(self):
        for markup, message in (
            ("<p>待補連結</p>", "殘留佔位文字 待補連結"),
            ("<p>連結準備中</p>", "殘留佔位文字 連結準備中"),
            ("<p>〔型號〕</p>", "殘留佔位文字 〔型號〕"),
            ('<button class="btn-placeholder">商品</button>', "殘留 class btn-placeholder"),
            ('<button data-shopee-url="">商品</button>', "data-shopee-url 未填"),
        ):
            with self.subTest(markup=markup):
                self.change_article(GOOD_LINK, markup)
                self.assert_rejected(message)

    def test_shop_link_must_match_rank_card_in_every_placement(self):
        for region, label in (("quick", "快速結論"), ("table", "對照表"), ("cards", "手機卡片")):
            with self.subTest(region=region):
                self.change_article(PRODUCTS, products(**{region: OTHER}))
                self.assert_rejected(f"{label}第 1 款短連結 {OTHER} 與逐款卡片")

    def test_missing_button_or_section_is_rejected(self):
        self.change_article(PRODUCTS, products(table=None))
        self.assert_rejected("對照表第 1 款應有 1 個蝦皮短連結，找到 0 個")
        self.change_article(PRODUCTS, products(regions=("quick", "table")))
        self.assert_rejected("缺少手機卡片")

    def test_missing_all_product_buttons_is_rejected(self):
        without_buttons = PRODUCTS.replace(shop_link(SHORT), "").replace(GOOD_LINK, "")
        self.change_article(PRODUCTS, without_buttons)
        self.assert_rejected("逐款第 1 款應有 1 個蝦皮短連結，找到 0 個")

    def test_repeated_identical_button_is_rejected(self):
        duplicate = PRODUCTS.replace(shop_link(SHORT), shop_link(SHORT) * 2, 1)
        self.change_article(PRODUCTS, duplicate)
        self.assert_rejected("快速結論第 1 款應有 1 個蝦皮短連結，找到 2 個")

    def test_short_link_outside_product_placements_is_rejected(self):
        self.write(POST, self.article + f"<p>{shop_link(SHORT)}</p>")
        self.assert_rejected(f"蝦皮短連結不在快速結論、對照表、手機卡片或逐款卡片內：{SHORT}")

    def test_two_products_cannot_share_a_short_link(self):
        second = products().replace("#rank-1", "#rank-2").replace('id="rank-1"', 'id="rank-2"')
        self.change_article(PRODUCTS, products() + "\n" + second)
        self.assert_rejected(f"第 1 款與第 2 款用了同一個蝦皮短連結 {SHORT}")

    def test_sitemap_post_with_noindex_is_rejected(self):
        self.write(POST, '<meta name="robots" content="nofollow, noindex">\n' + self.article)
        self.assert_rejected("已發布文章含 meta robots noindex")

    def test_og_and_json_ld_date_mismatches(self):
        for meta, field, value in (
            ("article:published_time", "datePublished", PUBLISHED),
            ("article:modified_time", "dateModified", MODIFIED),
        ):
            with self.subTest(field=field):
                self.change_article(f'"{field}": "{value}"', f'"{field}": "2026-11-26"')
                self.assert_rejected(f"日期不一致：{meta}={value}、JSON-LD {field}=2026-11-26")

    def test_visible_update_and_sitemap_lastmod_mismatches(self):
        self.change_article(f'>{MODIFIED}</time>', '>2026-11-26</time>')
        self.write_sitemap(lastmod="2026-11-25")
        self.assert_rejected("可見更新日 <time>=2026-11-26", "sitemap lastmod=2026-11-25")

    def test_missing_published_date(self):
        self.change_article(f'<meta property="article:published_time" content="{PUBLISHED}">', "")
        self.assert_rejected("缺 article:published_time")

    def test_article_missing_from_sitemap(self):
        self.write("index.html", OG_IMAGE)
        self.write_sitemap("index.html")
        self.assert_rejected("已發布文章未列入 sitemap.xml")

    def test_missing_cover_and_og_image_files(self):
        (self.root / COVER).unlink()
        (self.root / SOCIAL_IMAGE).unlink()
        self.assert_rejected("封面圖 缺少本地檔案", "og:image 缺少本地檔案")

    def test_missing_og_image_tag(self):
        self.change_article(OG_IMAGE, "")
        self.assert_rejected("缺 og:image")

    def test_invalid_json_ld(self):
        self.change_article('"@type": "Article",', '"@type": "Article"')
        self.assert_rejected("JSON-LD 無法解析")

    def test_directory_links_to_the_home_page_are_accepted(self):
        pages = {"index.html": "./", "about.html": "./", "category/life.html": "../", POST: "../"}
        for page, home in pages.items():
            for href in (home, home + "#method"):
                self.assertEqual(precheck.site_file(href, page), "index.html")
                self.assertIsNone(precheck.linked_post(href, page))
            nav = f'<a href="{home}">同級之選</a><a href="{home}#categories">全部分類</a>'
            self.write(page, (self.article if page == POST else OG_IMAGE + "\n") + nav)
        self.write_sitemap(*pages)
        status, _, errors = self.run_cli()
        self.assertEqual((status, errors), (0, ""))

    def test_screenshot_server_uses_os_assigned_port(self):
        @contextmanager
        def fake_server(args, **kwargs):
            self.assertEqual(args[2:7], ["-m", "http.server", "0", "--bind", "127.0.0.1"])
            reader, writer = os.pipe()
            with os.fdopen(reader, "rb") as stdout, os.fdopen(writer, "wb") as stdin:
                stdin.write(b"Serving HTTP on 127.0.0.1 port 45219 (http://127.0.0.1:45219/) ...\n")
                stdin.flush()
                yield SimpleNamespace(stdout=stdout)

        with (
            patch.object(precheck.shutil, "which", return_value="/usr/bin/google-chrome"),
            patch.object(precheck, "running_process", fake_server),
            patch.object(precheck, "capture_pages", return_value=[]) as capture,
        ):
            self.assertEqual(precheck.screenshots([POST]), [])
        chrome, _, base, paths = capture.call_args.args
        self.assertEqual((chrome, base, paths), ("/usr/bin/google-chrome", "http://127.0.0.1:45219/", [POST]))

    def test_capture_uses_full_height_and_reports_horizontal_overflow(self):
        @contextmanager
        def fake_process(args, **kwargs):
            self.assertIn("--remote-debugging-pipe", args)
            yield SimpleNamespace(stdout=None)

        def cdp(chrome, method, **params):
            if method == "Emulation.setDeviceMetricsOverride":
                self.assertEqual((params["width"], params["deviceScaleFactor"]), (375, 1))
            if method == "Page.navigate":
                self.assertEqual(params["url"], "http://127.0.0.1:45219/posts/guide.html")
            if method == "Page.captureScreenshot":
                self.assertTrue(params["captureBeyondViewport"])
                self.assertEqual(params["clip"], {"x": 0, "y": 0, "width": 375, "height": 2400, "scale": 1})
            return {
                "Target.createTarget": {"targetId": "page"},
                "Target.attachToTarget": {"sessionId": "session"},
                "Page.captureScreenshot": {"data": "cG5nLWZpeHR1cmU="},
            }.get(method, {})

        previews = self.root / "drafts/previews/precheck-375"
        with (
            patch.object(precheck, "PREVIEWS", previews),
            patch.object(precheck, "running_process", fake_process),
            patch.object(precheck.Chrome, "call", autospec=True, side_effect=cdp),
            patch.object(precheck.Chrome, "evaluate", side_effect=[True, {"width": 390, "height": 2400}]),
        ):
            errors = precheck.capture_pages("google-chrome", str(self.root), "http://127.0.0.1:45219/", [POST])
        self.assertEqual((previews / "guide.png").read_bytes(), b"png-fixture")
        self.assertEqual(len(errors), 1)
        self.assertIn("出現橫向捲動（390 / 375 px）", errors[0])


class SummaryPagesTest(SiteTestCase):
    """Home, category and circuit-guide pages must agree with the posts they link to."""

    def setUp(self):
        super().setUp()
        self.write(POST, self.post(GUIDE_QUICK, GUIDE_MODELS))
        self.write(OTHER_POST, self.post(OTHER_QUICK, OTHER_MODELS))
        self.write_sitemap(POST, OTHER_POST)

    def post(self, *parts, article=None):
        return (article or self.article).replace(PRODUCTS, "<main>\n" + "\n".join(parts) + f"\n{PRODUCTS}\n</main>")

    def assert_passes(self):
        status, _, errors = self.run_cli()
        self.assertEqual((status, errors), (0, ""))

    def rejected(self):
        status, _, errors = self.run_cli()
        self.assertEqual(status, 1, errors)
        return errors.splitlines()

    def test_models_and_numbers_matching_linked_posts_pass(self):
        self.write("index.html", summary_page(post_card(
            "posts/guide.html",
            '<p class="post-price-band">NT$2,780 – NT$3,290</p>',
            '<div class="spec-chips"><span class="chip">東元 <span class="model-code">YM2012CB</span></span>'
            '<span class="chip">1,050W–1,280W</span><span class="chip">2 款官網寫 SPF15</span></div>',
        )))
        self.write("category/life.html", summary_page(
            post_card(
                "../posts/other.html",
                '<p class="post-price-band">NT$1,049–1,290 <small>（另有 2 款跨價位參照）</small></p>',
                '<div class="spec-chips"><span class="chip">高檔／額定 1,200–1,500W</span></div>',
            ),
            model_card("../posts/other.html#rank-1", "EH-NE74", "1,400W", "NT$1,790"),
        ))
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<table class="circuit-table"><tbody>',
            circuit_row("guide.html#circuit", "微波爐", "RE-J205TRM"),
            circuit_row("other.html#circuit", "吹風機", "EH-NE74"),
            "</tbody></table>",
            '<ul><li><a href="other.html#circuit">吹風機</a>：Panasonic <span class="model-code">EH-NE74</span></li></ul>',
            '<p>微波爐見<a href="guide.html#circuit">分路表</a>：東元 YM2012CB。</p>',
            '<dl><dt>吹風機</dt><dd>見<a href="other.html#circuit">分路表</a>：<span class="model-code">EH-NE74</span></dd></dl>',
            f'<a class="related-card" href="../posts/guide.html"><strong>{TITLE}</strong></a>',
        ))
        self.assert_passes()

    def test_article_titles_match_only_the_requested_placements(self):
        self.write(POST, self.post(GUIDE_QUICK, GUIDE_MODELS).replace(
            "<!doctype html>", f'<!doctype html>\n<meta property="twitter:title" content="{TITLE}">'
        ).replace(TITLE + "</h1>", "比較<em>文</em></h1>"))
        self.write("index.html", summary_page(
            '<a href="posts/guide.html#points"><small>摘自〈比較<em>文</em>〉</small></a>',
            '<p>接著讀<a href="posts/guide.html">短名</a></p>',
            '<a class="post-card" href="posts/guide.html"><h3>導覽卡片短名</h3></a>',
        ))
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<section class="further-reading"><a href="guide.html#points">比較<em>文</em></a>'
            '<a class="related-card" href="guide.html"><strong>比較文</strong><small>卡片摘要</small></a>'
            '<a class="related-card" href="guide.html#rank-1"><strong>型號卡片</strong></a></section>',
        ))
        self.write("category/rental.html", summary_page(
            '<a href="../posts/guide.html"><small>摘自〈分類頁的短名〉</small></a>',
        ))
        self.assert_passes()

    def test_stale_twitter_related_and_home_attribution_titles_are_rejected(self):
        self.write(POST, self.post(GUIDE_QUICK, GUIDE_MODELS).replace(
            "<!doctype html>", '<!doctype html>\n<meta name="twitter:title" content="舊社群標題">'
        ))
        self.write("index.html", summary_page(
            '<a href="posts/guide.html#points"><small>摘自〈舊引用標題〉</small></a>',
        ))
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<section><header><h2>延伸閱讀</h2></header>',
            '<a href="guide.html#points">舊連結標題</a>',
            '<div class="related-card"><h3>舊卡片標題</h3><a href="guide.html">閱讀</a></div></section>',
        ))
        errors = self.rejected()
        self.assertEqual(len(errors), 4, errors)
        for path, label, value in (
            (POST, "twitter:title", "舊社群標題"),
            ("index.html", "摘自標題", "舊引用標題"),
            (CIRCUIT_GUIDE, "延伸閱讀標題", "舊連結標題"),
            (CIRCUIT_GUIDE, "延伸閱讀標題", "舊卡片標題"),
        ):
            self.assertTrue(any(
                re.fullmatch(rf"{re.escape(path)}:[1-9][0-9]* {label}「{value}」與 {POST} 的 <h1> 不同，應為「{TITLE}」", error)
                for error in errors
            ), errors)

    def test_split_inline_model_has_no_boundary_but_blocks_do(self):
        split_model = GUIDE_MODELS.replace("RE-J205TRM", "RE-J205<em>TRM</em>")
        self.assertNotEqual(split_model, GUIDE_MODELS)
        self.write(POST, self.post(GUIDE_QUICK, split_model, "<p>AB-123</p><p>PRO</p>"))
        self.write("index.html", summary_page(
            '<a href="posts/guide.html">RE-J205<em>TRM</em>，AB-123</a>',
        ))
        self.assert_passes()
        self.write("index.html", summary_page('<a href="posts/guide.html">RE-J205</a>'))
        self.assert_rejected("型號 RE-J205 不在所連結的文章", path="index.html")

    def test_malformed_price_groups_are_unreadable(self):
        for value in ("NT$27,80–32,90", "NT$2,780–3,29", "NT$27,80", "NT$2780–3,,290"):
            with self.subTest(value=value):
                self.write("index.html", summary_page(post_card(
                    "posts/guide.html", f'<p class="post-price-band">{value}</p>',
                )))
                self.assert_rejected(f"「{value}」讀不出", path="index.html")

    def test_malformed_quick_price_is_unreadable_even_with_a_valid_range(self):
        self.write(POST, self.post(GUIDE_QUICK.replace(
            "NT$2,780–3,290", "NT$27,80～32,90、NT$2,780–3,290"
        ), GUIDE_MODELS))
        self.write("index.html", summary_page(post_card(
            "posts/guide.html", '<p class="post-price-band">NT$2780–3290</p>',
        )))
        self.assert_rejected("快速結論的價格區間「NT$27,80～32,90」讀不出", path=POST)

    def test_valid_price_grouping_and_single_price(self):
        self.write(POST, self.post(GUIDE_QUICK.replace(
            "NT$2,780–3,290", "NT$2,780–3,290、NT$2,990–4,880、NT$1,000"
        ), GUIDE_MODELS))
        self.write("index.html", summary_page(post_card(
            "posts/guide.html", '<p class="post-price-band">NT$2,780–3,290、NT$2,990–4,880</p>',
            "<p>另計 NT$1,000</p>",
        )))
        self.assert_passes()

    def test_stale_card_price_and_wattage_are_rejected(self):
        self.write("index.html", summary_page(post_card(
            "posts/guide.html",
            '<p class="post-price-band">NT$2,790–3,690</p>',
            '<div class="spec-chips"><span class="chip">比較 5 款</span><span class="chip">1,100–1,280W</span>'
            '<span class="chip">20L</span></div>',
        )))
        self.assertEqual(self.rejected(), [
            "index.html:6 卡片價格區間 NT$2,790–3,690 與 posts/guide.html 的快速結論不一致（快速結論：NT$2,780–3,290）",
            "index.html:7 卡片功率範圍 1,100–1,280W 與 posts/guide.html 的快速結論不一致（快速結論：1,050–1,280W）",
        ])

    def test_card_range_is_read_whole_and_unreadable_price_field_is_reported(self):
        price = "與 posts/guide.html 的快速結論不一致（快速結論：NT$2,780–3,290）"
        for field, message in (
            ('<p class="post-price-band">NT$2,780–3,290.50</p>', f"卡片價格區間 NT$2,780–3,290.50 {price}"),
            ('<p class="post-price-band">NT$2,780.5–3,290</p>', f"卡片價格區間 NT$2,780.5–3,290 {price}"),
            (f'<p class="post-price-band">NT$2,790{MINUS}3,690</p>', f"卡片價格區間 NT$2,790{MINUS}3,690 {price}"),
            (
                f'<span class="chip">1,100{HYPHEN}1,280W</span>',
                f"卡片功率範圍 1,100{HYPHEN}1,280W 與 posts/guide.html 的快速結論不一致（快速結論：1,050–1,280W）",
            ),
            (
                '<p class="post-price-band">NT＄2,780–3,290</p>',
                "卡片價格欄「NT＄2,780–3,290」讀不出 NT$ 價格區間，無法和 posts/guide.html 的快速結論核對",
            ),
        ):
            with self.subTest(field=field):
                self.write("index.html", summary_page(post_card("posts/guide.html", field)))
                self.assertEqual(self.rejected(), [f"index.html:6 {message}"])

    def test_card_range_found_only_outside_quick_conclusion_is_rejected(self):
        self.write(POST, self.post(GUIDE_QUICK, GUIDE_MODELS, "<p>原價 NT$2,790–3,690，1,100–1,280W</p>"))
        self.write("category/rental.html", summary_page(post_card(
            "../posts/guide.html", '<p class="post-price-band">NT$2,790–3,690</p>',
        )))
        self.assertEqual(self.rejected(), [
            "category/rental.html:6 卡片價格區間 NT$2,790–3,690 與 posts/guide.html 的快速結論不一致（快速結論：NT$2,780–3,290）",
        ])

    def test_card_numbers_need_a_quick_conclusion_in_the_post(self):
        self.write(OTHER_POST, self.post(OTHER_MODELS))
        self.write("category/life.html", summary_page(post_card(
            "../posts/other.html", '<p class="post-price-band">NT$1,049–1,290</p>',
        )))
        self.assert_rejected(
            '卡片價格區間 NT$1,049–1,290 無法核對：posts/other.html 沒有快速結論區塊（class="quick-picks"）',
            path="category/life.html",
        )

    def test_only_post_cards_on_home_and_category_pages_are_compared_with_quick_conclusion(self):
        self.write("category/appliance.html", summary_page(
            model_card("../posts/guide.html#rank-3", "YM2012CB", "700W–1,050W", "NT$2,780"),
            '<a class="know-card" href="../posts/guide.html#points">加熱 600W–1,200W</a>',
            post_card("../posts/guide.html", "<p>比較 5 款 20L 微波爐</p>"),
        ))
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<ul><li><a href="guide.html#circuit">除濕機</a>：5 款 108–143W</li></ul>',
        ))
        self.assert_passes()

    def test_model_missing_from_linked_post_is_rejected(self):
        self.write("index.html", summary_page(post_card(
            "posts/guide.html", '<p>Panasonic <span class="model-code">NN-SM21SW</span></p>',
        )))
        self.write("category/appliance.html", summary_page(
            model_card("../posts/guide.html#rank-4", "NN-ST21QW", "1,100W", "NT$3,690"),
        ))
        self.assertEqual(self.rejected(), [
            "category/appliance.html:4 型號 NN-ST21QW 不在所連結的文章 posts/guide.html 內文中",
            "index.html:6 型號 NN-SM21SW 不在所連結的文章 posts/guide.html 內文中",
        ])

    def test_each_circuit_table_row_is_checked_against_its_own_post(self):
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<table class="circuit-table"><tbody>',
            circuit_row("guide.html#circuit", "微波爐", "YM2012CB"),
            circuit_row("other.html#circuit", "吹風機", "EH-NE74"),
            circuit_row("other.html#circuit", "吹風機", "RE-J205TRM"),
            "</tbody></table>",
        ))
        self.assertEqual(self.rejected(), [
            f"{CIRCUIT_GUIDE}:8 型號 RE-J205TRM 不在所連結的文章 posts/other.html 內文中",
        ])

    def test_model_beside_a_paragraph_link_is_checked_against_that_post(self):
        # The page also links to other.html, which does mention EH-NE74.
        for paragraph in (
            '<p>見<a href="guide.html#circuit">微波爐</a>：Panasonic <span class="model-code">EH-NE74</span></p>',
            '<dl><dt>微波爐</dt><dd>見<a href="guide.html#circuit">微波爐</a>：Panasonic EH-NE74</dd></dl>',
        ):
            with self.subTest(paragraph=paragraph):
                self.write(CIRCUIT_GUIDE, circuit_guide('<ul><li><a href="other.html#circuit">吹風機</a></li></ul>', paragraph))
                self.assertEqual(self.rejected(), [
                    f"{CIRCUIT_GUIDE}:6 型號 EH-NE74 不在所連結的文章 posts/guide.html 內文中",
                ])

    def test_model_prefix_or_text_outside_post_body_does_not_count(self):
        stale = "NN-SM21SW"
        article = self.post(GUIDE_QUICK, GUIDE_MODELS, f"<p>新款 {stale}-PRO</p>").replace(
            '"@type": "Article",', f'"@type": "Article", "name": "{stale}",'
        )
        article = article.replace("<!doctype html>", f"<!doctype html>\n<title>{stale}</title>")
        self.write(POST, article + f'<footer><img src="x.jpg" alt="{stale}">{stale}</footer>')
        self.write("index.html", summary_page(post_card(
            "posts/guide.html",
            '<span class="model-code">RE-J205TR</span>',
            f'<span class="model-code">{stale}</span>',
        )))
        self.assertEqual(self.rejected(), [
            "index.html:6 型號 RE-J205TR 不在所連結的文章 posts/guide.html 內文中",
            f"index.html:7 型號 {stale} 不在所連結的文章 posts/guide.html 內文中",
        ])

    def test_model_in_unlinked_prose_must_be_in_a_post_the_page_links_to(self):
        self.write(CIRCUIT_GUIDE, circuit_guide(
            '<nav><a href="#quick">先記三個數字</a></nav>',
            '<table><tr><th><a href="guide.html#circuit">微波爐</a></th></tr>'
            '<tr><th><a href="other.html#circuit">吹風機</a></th></tr></table>',
            '<p>1,400W 是 Panasonic <span class="model-code">EH-NE74</span>，電鍋 600W 是大同 TAC-06HT。</p>',
            "<p>舊款 Panasonic NN-SM21SW 已換掉。</p>",
        ))
        self.assertEqual(self.rejected(), [
            f"{CIRCUIT_GUIDE}:8 型號 NN-SM21SW 所在區塊沒有連到文章，本頁連結的 2 篇文章內文也都沒有這個型號",
        ])

    def test_card_dates_equal_to_the_linked_posts_publish_date_pass(self):
        self.write("index.html", summary_page(
            post_card("posts/guide.html", card_meta(f'<time datetime="{PUBLISHED}">{PUBLISHED}</time>')),
            post_card("posts/other.html#rank-1", card_meta(f'<time datetime="{PUBLISHED}">11-27</time>')),
            post_card("posts/guide.html", card_meta("<time>2026/11/27</time>"), card_meta("<time>2026 年 11 月 27 日</time>")),
            post_card("posts/guide.html", card_meta('<time datetime="--11-27">11月27日</time>')),
        ))
        # Not publish dates: dates named as other dates, a reading time, a card without a date, dates outside post cards.
        self.write("category/rental.html", summary_page(
            post_card(
                "../posts/guide.html",
                card_meta(f'<time datetime="{PUBLISHED}">{PUBLISHED}</time>　·　更新 <time>{MODIFIED}</time>'),
                f"<p><small>（<time>{MODIFIED}</time> 查價）</small></p>",
                f'<p>價格查詢日：<span><time datetime="{MODIFIED}">{MODIFIED}</time></span></p>',
                f"<small>最後核對日\n<time>{MODIFIED}</time></small>",
                '<small class="post-meta"><time datetime="PT5M">5 分鐘</time></small>',
            ),
            post_card("../posts/other.html", "<p>沒有日期</p>"),
            f'<a class="post-card" href="../about.html"><time>{MODIFIED}</time></a>',
            f'<p><time>{MODIFIED}</time> 見<a href="../posts/guide.html">比較文</a></p>',
        ))
        self.assert_passes()

    def test_card_date_other_than_the_linked_posts_publish_date_is_rejected(self):
        later = "2026-11-28"
        self.write(OTHER_POST, self.post(OTHER_QUICK, OTHER_MODELS).replace(PUBLISHED, later))
        self.write("index.html", summary_page(
            post_card("posts/guide.html", card_meta('<time datetime="2026-11-26">2026-11-26</time>')),
            post_card("posts/other.html", card_meta(f'<time datetime="{later}">11-27</time>')),
        ))
        self.write("category/rental.html", summary_page(
            post_card("../posts/guide.html", card_meta("<time>11/26</time>")),
            post_card("../posts/guide.html", card_meta('<time datetime="2025-11-27">2025-11-27</time>')),
            post_card("../posts/guide.html", card_meta("<time>2026-02-30</time>")),
            post_card("../posts/guide.html", card_meta(f'<time datetime="{PUBLISHED}">日期待補</time>')),
            # 更新 names the date after it, so the card date before it is still the publish date.
            post_card("../posts/guide.html", card_meta('<time datetime="2026-11-26">2026-11-26</time> 更新 2026-11-29')),
        ))
        guide = f"與所連文章 posts/guide.html 的發布日 {PUBLISHED}（JSON-LD datePublished）不一致"
        self.assertEqual(self.rejected(), [
            f"category/rental.html:6 卡片日期 11/26 {guide}",
            f"category/rental.html:10 卡片日期 2025-11-27 {guide}",
            "category/rental.html:14 卡片日期「2026-02-30」不是有效日期，無法和 posts/guide.html 的發布日核對",
            f'category/rental.html:18 卡片日期「日期待補（datetime="{PUBLISHED}"）」的顯示文字讀不出日期，'
            "無法和 posts/guide.html 的發布日核對",
            f"category/rental.html:22 卡片日期 2026-11-26 {guide}",
            f"index.html:6 卡片日期 2026-11-26 {guide}",
            f'index.html:10 卡片日期 11-27（datetime="{later}"） 與所連文章 posts/other.html 的發布日 {later}'
            "（JSON-LD datePublished）不一致",
        ])
        self.write(POST, self.post(GUIDE_QUICK, GUIDE_MODELS).replace(f'"datePublished": "{PUBLISHED}", ', ""))
        self.assert_rejected(
            "卡片日期 2026-11-26 無法核對：posts/guide.html 沒有可讀的 JSON-LD datePublished", path="index.html"
        )

    def test_link_to_missing_post_is_reported_once(self):
        self.write("index.html", summary_page(post_card(
            "posts/gone.html",
            '<span class="model-code">YM2012CB</span>',
            '<p class="post-price-band">NT$2,780–3,290</p>',
        )))
        self.assertEqual(self.rejected(), ["index.html:6 連到的文章 posts/gone.html 不存在，無法核對型號與數字"])


if __name__ == "__main__":
    unittest.main()
