"""기사 원문에서 사건 추출에 필요한 본문 텍스트를 보강한다.

GDELT DOC API 는 제목과 URL만 제공한다. 제목만으로 사건을 확정하면 맥락이
빠진 보도나 과거 회고 기사도 현재 사건으로 승격될 수 있으므로, 운영 갱신
작업에서는 원문 페이지의 설명과 문단을 제한적으로 읽어 추출 입력에 붙인다.

페이지 전체를 보관하지 않는다. 메타 설명과 본문 문단을 합쳐 최대 길이만
남기며, 실패한 기사는 제목만으로 계속 처리하되 실패 이유를 호출부에 돌려준다.
"""

from __future__ import annotations

import html
import urllib.error
import urllib.request
from html.parser import HTMLParser

from collector.gdelt import Article, USER_AGENT

MAX_DOWNLOAD_BYTES = 2_000_000
MAX_BODY_CHARS = 12_000


class _ArticleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.description = ""
        self.paragraphs: list[str] = []
        self._in_paragraph = False
        self._paragraph_parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {k.lower(): (v or "") for k, v in attrs}
        if tag in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
            return
        if tag == "meta":
            name = (values.get("property") or values.get("name") or "").lower()
            if name in {"og:description", "description", "twitter:description"}:
                candidate = values.get("content", "").strip()
                if len(candidate) > len(self.description):
                    self.description = candidate
        elif tag == "p" and self._skip_depth == 0:
            self._in_paragraph = True
            self._paragraph_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if tag == "p" and self._in_paragraph:
            text = " ".join("".join(self._paragraph_parts).split())
            if len(text) >= 40:
                self.paragraphs.append(text)
            self._in_paragraph = False
            self._paragraph_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_paragraph and self._skip_depth == 0:
            self._paragraph_parts.append(data)

    def text(self) -> str:
        chunks: list[str] = []
        description = " ".join(html.unescape(self.description).split())
        if description:
            chunks.append(description)
        for paragraph in self.paragraphs:
            if paragraph not in chunks:
                chunks.append(paragraph)
            if sum(len(item) for item in chunks) >= MAX_BODY_CHARS:
                break
        return "\n".join(chunks)[:MAX_BODY_CHARS]


def fetch_body(article: Article, timeout: float = 12.0) -> str:
    request = urllib.request.Request(
        article.url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        content_type = response.headers.get_content_type()
        if content_type not in {"text/html", "application/xhtml+xml"}:
            return ""
        charset = response.headers.get_content_charset() or "utf-8"
        raw = response.read(MAX_DOWNLOAD_BYTES)
    parser = _ArticleParser()
    parser.feed(raw.decode(charset, errors="replace"))
    return parser.text()


def enrich(articles: list[Article]) -> list[str]:
    """기사 본문을 제자리에서 보강하고 실패 메시지 목록을 반환한다."""
    errors: list[str] = []
    for article in articles:
        try:
            article.body = fetch_body(article)
        except (TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
            errors.append(f"{article.url}: {type(exc).__name__}: {exc}")
    return errors
