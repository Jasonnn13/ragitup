import pytest

from ragitup.knowledge.webpage import decode_html, read_html
from ragitup.sources.notion import plain_text
from ragitup.sources.website import website


def test_only_the_main_part_of_a_web_page_is_read() -> None:
    content = read_html(
        """<!doctype html><head><title> Leave &amp;
        travel </title><style>p {}</style></head>
        <body><header>Logo</header><nav><button>Open</button>Menu</nav>
        <main><header><h1>Leave</h1></header>
        <p>Everyone has <b>25</b> days,
           every <a href="/year">year</a>.<br>Ask <i>first</i>.</p>
        <svg><title>Icon</title></svg><script>if (a < b) {}</script>
        <table><tr><td>Bonn</td><td>3 days</td></tr></table>
        <pre>one
  two</pre></main><footer>Imprint</footer></body>"""
    )
    assert content.title == "Leave & travel"
    assert content.text == (
        "Leave\nEveryone has 25 days, every year.\nAsk first.\nBonn\t3 days\none\ntwo"
    )


def test_only_links_of_a_usual_length_and_number_are_kept() -> None:
    long, short = f'<base href="/{"x" * 3000}"><a href="/{"x" * 3000}">', '<a href="/a">' * 20_000
    page = read_html(long + short)
    assert page.base == ""
    assert page.links == ["/a"] * 10_000


def test_links_are_found_in_menus_too() -> None:
    page = read_html(
        """<base href="/docs/"><nav><a href="a">A</a></nav><main><a href=" b?x=1&amp;y=2 ">B</a>
        <a name="top">Top</a><a rel="nofollow" href="/login">Sign in</a></main>"""
    )
    assert (page.base, page.links) == ("/docs/", ["a", " b?x=1&y=2 "])


@pytest.mark.parametrize(
    "page",
    [
        "<title>T</title><p>Text",
        "<body><form><p>Text</p></form></body>",
        "<body><nav><nav>Menu</nav>More</nav><p>Text</p></body>",
        "<main></main><div>Text</div>",
        "<header>Logo<button>x</header>Text",
    ],
)
def test_text_is_found_in_unusual_pages(page: str) -> None:
    assert read_html(page).text == "Text"


@pytest.mark.parametrize(
    ("content_type", "body", "text"),
    [
        ("text/html; charset=iso-8859-1", "für".encode("latin-1"), "für"),
        ("text/html", '<meta charset="windows-1252">für'.encode("cp1252"), "für"),
        ("text/html", "für".encode(), "für"),
        ("text/html; charset=unknown", "für".encode(), "für"),
        ("text/html; charset=Shift_JIS", "日本".encode("shift_jis"), "日本"),
        # Python knows these too, but they are no web encodings, and some are very slow.
        ("text/html; charset=punycode", b"fr-hia", "fr-hia"),
        ("text/html; charset=utf-7", b"+APw-", "+APw-"),
    ],
)
def test_character_encodings(content_type: str, body: bytes, text: str) -> None:
    assert decode_html(body, content_type).endswith(text)


def test_website_ignores_www_but_not_the_port() -> None:
    assert website("https://www.example.com/a") == website("http://example.com/b")
    assert website("https://example.com:8443/") != website("https://example.com/")
    assert website("ftp://example.com/") is None
    assert website("https://example.com:port/") is None


def test_notion_text_without_tags_and_addresses() -> None:
    text = plain_text(
        '## Leave\n<callout icon="x">\nAsk <mention url="user://1">Ada</mention> first, 1 \\< 2\n'
        "</callout>\n\n\n\n![A chart](https://files.example/x?sig=1) and [the form](https://a.b)\n"
        '<date start="2026-11-02" end="2026-11-05" />\n'
        "<table>\n<tr>\n<td>Bonn</td>\n</tr>\n</table>\n"
        "```html\n<b>[kept](x)</b>\n```"
    )
    assert "Ask Ada first, 1 < 2" in text
    assert "A chart and the form" in text
    assert "2026-11-02 to 2026-11-05" in text
    assert "<b>[kept](x)</b>" in text
    assert "https" not in text and "callout" not in text and "\n\n\n" not in text
