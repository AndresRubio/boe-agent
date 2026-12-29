"""The home page without a database: the entry links put the pages first, which compute every
figure with fixed rules, and the chat last, as a draft."""

import re
from html import unescape

from boe_agent.web.app import TEMPLATES, page_context


def _home_page() -> str:
    context = page_context("what is loaded", [], key="start", active="start",
                           without_link=frozenset())
    return TEMPLATES.env.get_template("lines.html").render(**context)


def _entry_links(html: str) -> list[tuple[str, str, str]]:
    """`(class, route, visible text)` of each entry link, in order."""
    nav = html.split('<nav class="entry-links"', 1)[1].split("</nav>", 1)[0]
    return [(css_class, route, " ".join(unescape(re.sub(r"<[^>]+>", " ", body)).split()))
            for css_class, route, body in re.findall(
                r'<a class="(entry-link[^"]*)" href="([^"]+)">(.*?)</a>', nav, re.S)]


def test_entry_links_start_with_the_pages_and_end_with_the_chat():
    routes = [route for _, route, _ in _entry_links(_home_page())]
    assert routes == ["/search", "/dossier", "/metrics", "/coverage", "/delays", "/ask"]


def test_the_only_highlighted_entry_is_search():
    highlighted_ones = [route for css_class, route, _ in _entry_links(_home_page()) if "main" in css_class.split()]
    assert highlighted_ones == ["/search"]


def test_the_chat_entry_says_its_answer_is_a_draft():
    (text,) = [t for _, route, t in _entry_links(_home_page()) if route == "/ask"]
    assert "draft" in text
    assert not re.search(r"\d", text)  # the footer promises that no figure is added
