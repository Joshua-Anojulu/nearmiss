"""The page as a visitor uses it, in a real browser.

Needs Playwright and its Chromium (pip install playwright, then playwright
install chromium). Skipped without them, except on GitHub, where both are there.
"""
from __future__ import annotations

import copy
import os
from datetime import date
from pathlib import Path

import pytest

from core.pipeline import load_profile, run

if os.environ.get("CI"):
    from playwright.sync_api import sync_playwright
else:
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

PAGE = (Path(__file__).resolve().parent.parent / "web" / "index.html").as_uri()
GROUPS = ("eligible_now", "eligible_on", "eligible_if", "ineligible")        # the order on the page


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def visit(chromium):
    """Open the page at an address, and fail the test on any error in it."""
    opened, errors, asked = [], [], []

    def go(address: str = "", width: int = 1280, **options):
        context = chromium.new_context(viewport={"width": width, "height": 900}, reduced_motion="reduce", **options)
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("request", lambda r: asked.append(r.url) if not r.url.startswith(("file:", "data:")) else None)
        page.goto(PAGE + address)
        page.wait_for_selector("#groups li")
        opened.append(context)
        return page

    yield go
    for context in opened:
        context.close()
    assert not errors
    assert not asked, "the page asked another server for something"


def shown(page) -> list[int]:
    return [int(n.replace(",", "")) for n in page.locator("#groups .n").all_inner_texts()]


def expected(built, patient: dict, day: date | None = None) -> list[int]:
    statuses = run(patient, *built, as_of=day)["statuses"]
    return [statuses.get(group, 0) for group in GROUPS]


@pytest.mark.parametrize("name", ["dana", "marcus", "helen"])
def test_a_visitor_sees_what_python_counts(visit, built, name):
    assert shown(visit(f"#{name}")) == expected(built, load_profile(name))


def test_moving_the_day_moves_the_counts(visit, built):
    page = visit("#dana")
    page.focus("#day")
    for _ in range(14):
        page.keyboard.press("ArrowRight")
    assert page.inner_text("#chart-title").startswith("Saturday 21 November:")
    assert shown(page) == expected(built, load_profile("dana"), date(2026, 11, 21))
    assert page.evaluate("location.hash") == "#dana/2026-11-21"


def test_the_days_pass_and_can_be_stopped(visit):
    page = visit("#dana")
    play = page.locator("#play")
    play.click()
    page.wait_for_function("document.getElementById('day').value >= 3")
    assert play.inner_text() == "Stop here"
    play.click()
    stopped = page.locator("#day").input_value()
    page.wait_for_timeout(400)
    assert page.locator("#day").input_value() == stopped
    assert play.inner_text() == "Back to 7 Nov"
    play.click()
    assert page.locator("#day").input_value() == "0"


def test_changing_the_patient_matches_again(visit, built):
    page = visit("#marcus")
    page.locator("[data-key=platelets]").fill("100")
    page.locator("[data-key=platelets]").press("Tab")
    changed = copy.deepcopy(load_profile("marcus"))
    changed["facts"]["platelets"] = 100
    assert shown(page) == expected(built, changed)
    page.locator("[data-reset]").click()
    assert shown(page) == expected(built, load_profile("marcus"))


def test_a_link_to_a_day_opens_on_that_day(visit, built):
    page = visit("#marcus/2026-11-30")
    assert page.inner_text("#chart-title").startswith("Monday 30 November:")
    assert shown(page) == expected(built, load_profile("marcus"), date(2026, 11, 30))


def test_every_list_opens_on_something(visit):
    """Long lists are written when somebody opens them. One of them opened on
    nothing, because the maker of its text had been thrown away."""
    page = visit("#dana")
    lists = page.locator("details.more")
    assert lists.count() >= 6
    page.evaluate("document.querySelectorAll('details.more').forEach(d => { d.open = true; })")
    page.wait_for_function("[...document.querySelectorAll('details.more')].every(d => d.innerText.length > 200)")


def test_the_chart_says_so_when_nothing_is_waiting(visit):
    page = visit("#dana")
    for key in ("dose", "radio"):
        page.locator(f"[data-key={key}]").fill("200")
        page.locator(f"[data-key={key}]").press("Tab")
    assert page.inner_text("#headline") == "Waiting alone opens no trial to Dana within a year."
    assert page.inner_text("#chart-title") == "No waiting period left to show"
    assert not page.locator("#play").is_visible()


@pytest.mark.parametrize("width", [360, 390, 768])
def test_nothing_runs_off_a_small_screen(visit, width):
    page = visit("#dana", width=width, is_mobile=width < 500, has_touch=width < 500)
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
    outside = page.evaluate("""[...document.querySelectorAll('.tag, .flag, .pill')].filter(e => {
        const r = e.getBoundingClientRect(); return r.left < 0 || r.right > innerWidth; }).map(e => e.textContent)""")
    assert outside == []
