#!/usr/bin/env python3
"""Refresh the static Scholar citation cache with one public profile request.

No retries or CAPTCHA workarounds are used. Any fetch or validation failure
leaves the previous cache untouched; records absent from a response are kept.
"""

import argparse
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from urllib.request import Request, urlopen


PROFILE_ID = "BEI2qi8AAAAJ"
BASE_URL = "https://scholar.google.com"
PROFILE_URL = BASE_URL + "/citations?" + urlencode(
    {"user": PROFILE_ID, "hl": "en", "cstart": 0, "pagesize": 100}
)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "assets/scholar-citations.json"


def decode_html(raw, charset=None):
    """Honor HTTP or HTML charset declarations, including Scholar's Latin-1."""
    if charset is None:
        match = re.search(rb"charset\s*=\s*[\"']?([\w.-]+)", raw[:8192], re.I)
        charset = match[1].decode("ascii") if match else "utf-8"
    return raw.decode(charset)


class ProfileParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.anchor = None
        self.more_disabled = None
        self.in_count_cell = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if attrs.get("id") == "gsc_bpf_more":
            if self.more_disabled is not None:
                raise ValueError("Duplicate pagination control")
            self.more_disabled = "disabled" in attrs
        if tag == "tr" and "gsc_a_tr" in classes:
            if self.row is not None:
                raise ValueError("Incomplete Scholar article row")
            self.row = {}
        if self.row is not None and tag == "td" and "gsc_a_c" in classes:
            if "count_cell" in self.row:
                raise ValueError("Duplicate citation count cell")
            self.row["count_cell"] = []
            self.in_count_cell = True
        if self.row is not None and tag == "a":
            field = "title" if "gsc_a_at" in classes else (
                "count" if "gsc_a_ac" in classes else None
            )
            if field:
                if field in self.row or self.anchor is not None:
                    raise ValueError("Ambiguous Scholar article row")
                self.anchor = {"field": field, "href": attrs.get("href"), "text": []}

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor["text"].append(data)
        if self.in_count_cell:
            self.row["count_cell"].append(data)

    def handle_endtag(self, tag):
        if tag == "td":
            self.in_count_cell = False
        if tag == "a" and self.anchor is not None:
            anchor = self.anchor
            self.row[anchor["field"]] = {
                "href": anchor["href"],
                "text": "".join(anchor["text"]).strip(),
            }
            self.anchor = None
        if tag == "tr" and self.row is not None:
            if self.anchor is not None:
                raise ValueError("Incomplete Scholar article link")
            self.rows.append(self.row)
            self.row = None


def parse_profile(html, updated_at):
    parser = ProfileParser()
    parser.feed(html)
    parser.close()
    if parser.row is not None or parser.anchor is not None:
        raise ValueError("Incomplete Scholar response")
    if not parser.rows or parser.more_disabled is None:
        raise ValueError("No complete Scholar profile found (possibly blocked or CAPTCHA)")
    if not parser.more_disabled or len(parser.rows) > 100:
        raise ValueError("Profile exceeds one page; refusing to cache a partial response")

    papers = {}
    for row in parser.rows:
        if set(row) != {"title", "count", "count_cell"}:
            raise ValueError("Article is missing its title or citation count element")
        title = row["title"]["text"]
        title_href = row["title"]["href"]
        if not title or not title_href:
            raise ValueError("Article has no title or detail link")
        detail = urlparse(urljoin(BASE_URL, title_href))
        query = parse_qs(detail.query)
        ids = query.get("citation_for_view", [])
        if (
            detail.scheme != "https" or detail.netloc != "scholar.google.com"
            or detail.path != "/citations" or len(ids) != 1
            or not re.fullmatch(re.escape(PROFILE_ID) + r":[A-Za-z0-9_-]+", ids[0])
        ):
            raise ValueError("Article does not belong to the expected Scholar profile")
        paper_id = ids[0]
        if paper_id in papers:
            raise ValueError("Duplicate Scholar article ID")

        count_text = row["count"]["text"]
        cell_text = re.sub(r"\s+", "", "".join(row["count_cell"]))
        estimated = cell_text == count_text + "*" and bool(count_text)
        if cell_text != count_text and not estimated:
            raise ValueError("Unrecognized citation count annotation")
        href = row["count"]["href"]
        if href is None:
            raise ValueError("Citation anchor has no href attribute")
        if count_text:
            if not re.fullmatch(r"(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)", count_text):
                raise ValueError("Unrecognized citation count: " + repr(count_text))
            citations = int(count_text.replace(",", ""))
        else:
            if href:
                raise ValueError("Empty citation count has an unexpected destination")
            citations = 0

        cited_by_url = None
        if href:
            cited_by_url = urljoin(BASE_URL, href)
            parsed = urlparse(cited_by_url)
            cites = parse_qs(parsed.query).get("cites", [])
            if (
                parsed.scheme != "https" or parsed.netloc != "scholar.google.com"
                or parsed.path != "/scholar" or len(cites) != 1
                or not re.fullmatch(r"\d+(?:,\d+)*", cites[0])
            ):
                raise ValueError("Invalid citing-articles link")
        elif citations > 0:
            raise ValueError("Positive citation count is missing its source link")

        papers[paper_id] = {
            "title": title,
            "citations": citations,
            "estimated": estimated,
            "url": BASE_URL + "/citations?" + urlencode(
                {"view_op": "view_citation", "hl": "en", "user": PROFILE_ID,
                 "citation_for_view": paper_id}
            ),
            "cited_by_url": cited_by_url,
            "updated_at": updated_at,
        }
    return papers


def update_cache(html, output, updated_at=None):
    updated_at = updated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    papers = parse_profile(html, updated_at)
    output = Path(output)
    previous = {}
    if output.exists():
        cache = json.loads(output.read_text(encoding="utf-8"))
        if cache.get("profile_id") != PROFILE_ID or not isinstance(cache.get("papers"), dict):
            raise ValueError("Existing cache has an unexpected profile or format")
        previous = cache["papers"]
    retained = len(previous.keys() - papers.keys())
    cache = {"profile_id": PROFILE_ID, "updated_at": updated_at,
             "papers": {**previous, **papers}}
    payload = json.dumps(cache, indent=2, ensure_ascii=False) + "\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         prefix=".scholar-", suffix=".tmp", delete=False) as file:
            temporary = file.name
            file.write(payload)
        os.replace(temporary, output)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    return len(papers), retained


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, help="Read a saved Scholar HTML page instead of fetching")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    try:
        if args.html:
            html = decode_html(args.html.read_bytes())
        else:
            request = Request(PROFILE_URL, headers={
                "User-Agent": "ScholarCitationUpdater/1.0 (+https://wang-xiaodong1899.github.io/)",
                "Accept-Language": "en",
            })
            with urlopen(request, timeout=30) as response:
                raw = response.read(4 * 1024 * 1024 + 1)
                if len(raw) > 4 * 1024 * 1024:
                    raise ValueError("Unexpectedly large Scholar response")
                html = decode_html(raw, response.headers.get_content_charset())
        count, retained = update_cache(html, args.output)
    except (OSError, ValueError, LookupError) as error:
        parser.exit(1, f"Scholar update failed; previous cache retained: {error}\n")
    print(f"Updated {count} Scholar records; retained {retained} older records.")


if __name__ == "__main__":
    main()
