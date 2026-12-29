"""`web/layout.py` and the block templates, without a database: every block comes out once and in order,
and the page has one `.ln` per line with its exact text, over the synthetic lines of `test_shape` and
random ones, in every layout."""

import random
import re
from pathlib import Path

import pytest

import boe_agent.web
from boe_agent.web import layout
from boe_agent.web.app import TEMPLATES, page_context
from boe_agent.web.shape import parse
from tests.web.conftest import lines_of, split_up
from tests.web.test_shape import _synthetic_pages

#: The page keys with a layout of their own, plus the error one and one without a layout.
PAGE_KEYS = ("start", "coverage", "metrics", "dossier", "search", "delays", "error")

_CHUNKS = ["# ", "## ", "   ", "  ", " · ", ": ", "/", " = ", "%", "  [", "]", "(", ")",
           "no rows", "no key", "no denominator", "WARNING: ", "… and 3 more rows",
           " (4 rows)", "(none)", "2025-01", " p50 ", '"', "nif:Q2866001G", "A08435356",
           "grants/", "contracts/", "12.500", "abc", "\n", " ", "axis", "_", "<b>", "&amp;"]


def _at_random(seed: int, occurrences: int) -> list[list[str]]:
    rng = random.Random(seed)
    return [["".join(rng.choice(_CHUNKS) for _ in range(rng.randint(0, 8)))
             for _ in range(rng.randint(1, 14))] for _ in range(occurrences)]


def _render(lines, key) -> str:
    context = page_context(
        "t", lines, key=key, without_link=frozenset(),
        state=503 if key == "error" else 200)
    return TEMPLATES.env.get_template("lines.html").render(**context)


# --- the layout ---------------------------------------------------------------


@pytest.mark.parametrize("breakdown", (
    layout.by_ledger,
    lambda b: layout.by_header(b, frozenset({"section"})),
    lambda b: layout.by_header(b, frozenset({"group"})),
    lambda b: layout.by_header(b, frozenset()),
))
def test_every_block_shows_once_and_in_order(breakdown):
    pages = list(_synthetic_pages().values()) + _at_random(20261008, 200)
    for lines in pages:
        blocks = parse(lines)
        assert layout.blocks_of(breakdown(blocks)) == blocks


def test_coverage_goes_in_a_card_per_ledger_without_captions():
    cards = layout.by_ledger(parse(_synthetic_pages()["coverage"]))
    assert [t.ledger for t in cards] == ["grants", "contracts"]
    parts = [part for card in cards for part in card.parts]
    assert {part.kind for part in parts} == {"measures"}
    assert all(part.caption is None for part in parts)


def test_dossier_companions_carry_their_ledger_caption():
    """`companion figures:` names no ledger, so each run of one ledger is captioned. Under
    `period swept [grants]:` there is no need."""
    lines = [
        "## coverage",
        "period swept [grants]:",
        "grants/windows of the month swept/2025-01: 31/31 = 100.000%  [days]",
        "companion figures:",
        "grants/quarantine: 3/41178 = 0.007%  [grants]",
        "contracts/quarantine: 0/1238 = 0.000%  [notices]",
    ]
    (card,) = layout.by_header(parse(lines), frozenset({"section"}))
    period, companions = card.parts
    assert period.kind == companions.kind == "panel"
    assert [h.caption for h in period.children] == [None]
    assert [h.caption for h in companions.children] == ["grants", "contracts"]


# --- the rendered page --------------------------------------------------------


@pytest.mark.parametrize("key", PAGE_KEYS)
def test_every_line_is_an_element_with_its_exact_text(key):
    pages = list(_synthetic_pages().values()) + _at_random(7, 120)
    for lines in pages:
        html = _render(lines, key)
        assert lines_of(html) == split_up(lines)
        assert html.count('class="ln') == len(split_up(lines))


def test_a_separator_is_hidden_and_not_lost():
    html = _render(["   a · b · 12.5"], "metrics")
    assert '<span class="visually-hidden"> · </span>' in html
    assert '<span class="indentation">   </span>' in html


def test_a_measures_ledger_is_hidden_under_its_caption():
    html = _render(["grants/quarantine: 3/41178 = 0.007%  [grants]"], "coverage")
    assert '<span class="ledger visually-hidden">grants/</span>' in html
    assert '<h2>Grants</h2>' in html


def _tone(line: str) -> str:
    html = _render([line], "coverage")
    tone = re.search(r'class="ln measure (tone-[a-z]+)"', html)
    assert tone is not None, html
    return tone.group(1)


@pytest.mark.parametrize("pct, tone", (
    ("0.000%", "tone-good"), ("0.999%", "tone-good"), ("1.000%", "tone-fair"),
    ("9.999%", "tone-fair"), ("10.000%", "tone-bad"), ("97.736%", "tone-bad"),
))
def test_the_bar_colour_when_low_is_good(pct, tone):
    assert _tone(f"grants/quarantine: 1/2 = {pct}  [x]") == tone


@pytest.mark.parametrize("pct, tone", (
    ("100.000%", "tone-good"), ("99.500%", "tone-good"), ("95.000%", "tone-fair"),
    ("90.000%", "tone-bad"), ("10.000%", "tone-bad"),
))
def test_the_bar_colour_when_high_is_good(pct, tone):
    line = f"grants/windows of the month swept/2025-01: 1/2 = {pct}  [days]"
    assert _tone(line) == tone


@pytest.mark.parametrize("line", (
    "grants/L0 discards: 3962781/4054597 = 97.736%  [records received from BDNS]",
    "grants/L0 discards/2025-01-08: 539315/542458 = 99.421%  [records in the window]",
    "   L0 discards: 1/2 = 0.500%  [records received from BDNS]",
    "   money in shared lots: 705232174.00/2029756308.06 = 34.745%  [awarded euros]",
    "   lot with several awardees: 21/1541 = 1.363%  [current lots]",
    "contracts/money in shared lots: 1/2 = 50.000%  [awarded euros]",
))
def test_a_neutral_measure_has_a_neutral_tone_at_any_percentage(line):
    assert _tone(line) == "tone-neutral"


@pytest.mark.parametrize("line", (
    "contracts/quarantine with a current contract: 0/0 = no denominator  [notices]",
    "   no key: -/26 = no key  [grants]",
))
def test_without_percentage_the_bar_is_neutral_and_empty(line):
    html = _render([line], "coverage")
    assert "tone-none" in html and 'style="width: 0"' in html


def test_the_bar_does_not_go_over_a_hundred():
    html = _render(["grants/x: 3/2 = 150.000%  [y]"], "coverage")
    assert "max(3px, 100.000%)" in html


def _alignment(html: str) -> list[list[bool]]:
    """Per table row, header included, which cells carry `class="num"`."""
    return [[css_class == ' class="num"' for css_class in re.findall(r"<t[hd]( class=\"[a-z]+\")?>", row)]
            for row in re.findall(r"<tr class=\"ln\">.*?</tr>", html, re.S)]


def test_figure_cells_are_right_aligned():
    lines = ["## v_metric_x [grants] (2 rows)",
             "   axis · euros · share",
             "   instrument · 4743402561.50 · 12,5%",
             "   - · -3 · top1 = 1/2 = 50.000%"]
    html = _render(lines, "metrics")
    assert '<th class="num"><span class="column_name">euros</span>' in html
    assert '<td class="num"><span class="cell">4743402561.50</span>' in html
    assert '<td class="num"><span class="cell">12,5%</span>' in html
    # `12,5%` and the ratio are figures, so the whole column goes right.
    assert '<th class="num"><span class="column_name">share</span>' in html
    assert '<td class="num"><span class="cell">top1 = 1/2 = 50.000%</span>' in html
    # `axis` mixes a text and a `-`: left, header included.
    assert [row[0] for row in _alignment(html)] == [False, False, False]


def test_a_figure_column_with_dashes_is_right_aligned_with_header():
    # `-` is the gap the command prints: it does not decide the column and aligns with it.
    lines = ["## v_metric_x [grants] (3 rows)",
             "   procedure_code · lots · euros",
             "   - · 4 · 12.5",
             "   P1 · - · -",
             "   P2 · 7 · 3"]
    html = _render(lines, "metrics")
    assert _alignment(html) == [[False, True, True]] * 4


def test_a_text_column_with_stray_numbers_is_all_left_aligned():
    lines = ["## v_metric_x [grants] (3 rows)",
             "   axis · value",
             "   a · 1",
             "   b · 2",
             "   c · AUTONOMICA"]
    assert _alignment(_render(lines, "metrics")) == [[False, False]] * 4


def test_a_ratio_column_is_all_right_aligned():
    # A ratio is a figure although it is not only a number.
    lines = ["## v_metric_x [grants] (2 rows)",
             "   nif · ratio",
             "   A1 · top1 = 28223.34/28223.34 = 100.000%",
             "   A2 · main = 25000/50000 = 50.000%"]
    assert _alignment(_render(lines, "metrics")) == [[False, True]] * 3


def test_a_nif_in_a_part_is_linked_and_the_html_is_escaped():
    html = _render(['"<b>": 1 entities · 0 buyers', "entities:",
                    "  nif:A08435356  A08435356 EMPRESA  (1)"], "search")
    assert 'href="/dossier/A08435356"' in html
    assert "&lt;b&gt;" in html and '"<b>"' not in html
    assert '<span class="counter zero">0 buyers</span>' in html


# --- a natural person comes out masked ----------------------------------------


def test_the_page_masks_a_person_in_the_whole_line_before_split():
    """`shape` splits `## 12345678 Z` into `12345678` and ` Z`, and neither alone is a NIF: so the
    mask goes over the whole line, before `parse`."""
    html = _render(["## 12345678 Z", "## 12 345 678-Z", "   12345678Z · A08435356 · 3"],
                   "metrics")
    assert lines_of(html) == ["## ****5678*", "## ****5678*", "   ****5678* · A08435356 · 3"]
    assert "12345678" not in html and 'href="/dossier/A08435356"' in html


def test_the_link_filter_also_masks_a_person():
    """The second layer: a text a template passes through `link` without coming from the page's
    lines is masked all the same, and the company is linked."""
    rendered = TEMPLATES.env.from_string("{{ t | link(s) }}").render(
        t="12345678Z y A08435356", s=frozenset())
    assert rendered == '****5678* y <a href="/dossier/A08435356">A08435356</a>'


def test_the_stylesheet_changes_the_case_of_no_command_line():
    # What is seen is what the command prints: no `::first-letter` or `text-transform` on section or
    # group titles, legends or table headers. Only the page's own fixed texts.
    css = (Path(boe_agent.web.__file__).parent / "templates" / "demo.css").read_text()
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    with_change = [selector.strip() for selector, body in rules if "text-transform" in body]
    assert with_change == [
        "h1::first-letter", ".block-title h2::first-letter", ".caption-ledger",
        ".examples-caption", ".chip-model"]
