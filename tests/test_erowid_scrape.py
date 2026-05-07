"""Unit tests for paginated Erowid listing discovery."""

from pipeline.adapters.erowid.scrape import _extract_listing_urls, _extract_report_ids


def test_extract_report_ids_preserves_anchor_order_and_dedupes():
    html = """
    <html><body>
      <a href="/experiences/exp.php?ID=100">First</a>
      <a href="https://www.erowid.org/experiences/exp.php?ID=200">Second</a>
      <a href="/experiences/exp.php?ID=100">Duplicate</a>
      <a href="/experiences/exp.cgi?S=1&C=1&Start=100&Max=100">Listing</a>
    </body></html>
    """
    assert _extract_report_ids(html, "https://www.erowid.org/experiences/subs/exp_Cannabis_General.shtml") == ["100", "200"]


def test_extract_listing_urls_finds_paginated_exp_cgi_links_only():
    html = """
    <html><body>
      <a href="/experiences/exp.cgi?S=1&C=1&ShowViews=0&Cellar=0&Start=0&Max=100">1</a>
      <a href="/experiences/exp.cgi?S=1&C=1&ShowViews=0&Cellar=0&Start=100&Max=100">2</a>
      <a href="/experiences/exp.cgi?S=1&C=1&ShowViews=0&Cellar=0&Start=100&Max=100">2 again</a>
      <a href="/experiences/exp.php?ID=12345">Report</a>
      <a href="/somewhere-else">Other</a>
    </body></html>
    """
    assert _extract_listing_urls(
        html,
        "https://www.erowid.org/experiences/subs/exp_Cannabis_General.shtml",
    ) == [
        "https://www.erowid.org/experiences/exp.cgi?S=1&C=1&ShowViews=0&Cellar=0&Start=0&Max=100",
        "https://www.erowid.org/experiences/exp.cgi?S=1&C=1&ShowViews=0&Cellar=0&Start=100&Max=100",
    ]
