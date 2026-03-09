"""
브랜드 홈페이지 스크래퍼

주요 수정사항:
  - 브랜드명 추출 우선순위: og:site_name → og:title → <title> → 도메인 폴백
    (이전 코드는 주변 텍스트를 읽어 'EOA'가 '이오에이'로 저장되는 버그 존재)
  - 이메일: footer 영역 우선, 전체 페이지 보조
  - 소셜 링크: HTML 전체에서 정규식 추출
"""

import re
import time
import random
import logging

import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse

logger = logging.getLogger(__name__)

# ── 상수 ─────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
}

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_JUNK_EMAILS = frozenset([
    "noreply", "no-reply", "example", "test@", "dummy",
    "@sentry", "webmaster@", "abuse@", "@email.com",
])

_SOCIAL = {
    "instagram_url": re.compile(
        r"https?://(?:www\.)?instagram\.com/[\w.\-]{1,50}/?", re.I
    ),
    "youtube_url": re.compile(
        r"https?://(?:www\.)?youtube\.com/(?:c/|channel/|@|user/)[\w\-@%.]{1,80}/?",
        re.I,
    ),
    "facebook_url": re.compile(
        r"https?://(?:www\.)?facebook\.com/[\w.\-]{1,80}/?", re.I
    ),
    "kakao_url": re.compile(r"https?://pf\.kakao\.com/[\w\-]+/?", re.I),
}

_CONTACT_KW = frozenset(["문의", "고객센터", "연락처", "contact", "inquiry", "support", "cs"])

_REQUEST_TIMEOUT = 15
_MAX_RETRIES = 2


# ── 내부 헬퍼 ─────────────────────────────────────────────────

def _fetch(url: str, session: requests.Session) -> str | None:
    for attempt in range(_MAX_RETRIES):
        try:
            resp = session.get(url, timeout=_REQUEST_TIMEOUT, allow_redirects=True)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except requests.TooManyRedirects:
            return None
        except Exception as e:
            logger.debug(f"fetch 실패 ({attempt + 1}/{_MAX_RETRIES}) [{url}]: {e}")
            if attempt < _MAX_RETRIES - 1:
                time.sleep(2)
    return None


def _extract_emails(text: str) -> list[str]:
    seen, result = set(), []
    for e in _EMAIL_RE.findall(text):
        e = e.lower()
        if e in seen or len(e) > 80:
            continue
        if any(j in e for j in _JUNK_EMAILS):
            continue
        seen.add(e)
        result.append(e)
    return result


def _extract_brand_name(soup: BeautifulSoup, url: str) -> str:
    """
    브랜드명 추출 (우선순위 순).

    1. og:site_name   - 가장 정확한 공식 브랜드명
    2. og:title       - '|' '-' 앞부분
    3. <title>        - '|' '-' 앞부분
    4. 도메인 2단계   - 폴백 (짧으면 대문자 유지 ex. EOA)

    ❌ 주변 본문 텍스트 파싱 금지
       → og:site_name="EOA"인 사이트를 본문 텍스트로 파싱하면
         '이오에이'처럼 한글 음역이 잡히는 버그 발생
    """
    # 1. og:site_name
    tag = soup.find("meta", property="og:site_name")
    if tag and (v := (tag.get("content") or "").strip()):
        return v

    # 2. og:title
    tag = soup.find("meta", property="og:title")
    if tag and (v := (tag.get("content") or "").strip()):
        for sep in ("|", "-", "::"):
            parts = v.split(sep)
            candidate = parts[0].strip()
            if candidate:
                return candidate

    # 3. <title>
    tag = soup.find("title")
    if tag and (v := tag.get_text(strip=True)):
        for sep in ("|", "-", "::"):
            parts = v.split(sep)
            candidate = parts[0].strip()
            if candidate:
                return candidate

    # 4. 도메인 폴백
    domain = urlparse(url).netloc.lower().lstrip("www.").split(".")[0]
    # 짧은 영문 도메인(≤5자)은 대문자로 유지: eoa → EOA
    return domain.upper() if len(domain) <= 5 else domain.title()


def _extract_company_name(soup: BeautifulSoup) -> str:
    """footer 텍스트에서 법인명 추출"""
    footer = soup.find("footer") or soup
    text = footer.get_text(" ", strip=True)
    patterns = [
        re.compile(r"(?:상호|상호명)\s*[:：]\s*([^\n<｜|]{2,30})"),
        re.compile(r"(?:법인명)\s*[:：]\s*([^\n<｜|]{2,30})"),
        re.compile(r"주식회사\s*([^\n<｜|\s]{2,20})"),
        re.compile(r"([^\n<｜|\s]{2,20})\s*주식회사"),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(1).strip()
    return ""


def _find_contact_url(soup: BeautifulSoup, base_url: str) -> str:
    for a in soup.find_all("a", href=True):
        text = a.get_text(strip=True).lower()
        href = a["href"].lower()
        if any(kw in text or kw in href for kw in _CONTACT_KW):
            full = urljoin(base_url, a["href"])
            if urlparse(full).netloc:
                return full.rstrip("/")
    return ""


# ── 공개 함수 ─────────────────────────────────────────────────

def scrape_brand_homepage(url: str) -> dict | None:
    """
    브랜드 홈페이지 URL을 받아 브랜드 정보 dict 반환.
    실패 시 None.
    """
    session = requests.Session()
    session.headers.update(HEADERS)

    logger.info(f"스크래핑: {url}")
    html = _fetch(url, session)
    if not html:
        logger.warning(f"페이지 로드 실패: {url}")
        return None

    soup = BeautifulSoup(html, "lxml")
    full_text = soup.get_text(" ", strip=True)

    # 브랜드명 / 사업자명
    brand_name   = _extract_brand_name(soup, url)
    company_name = _extract_company_name(soup)

    # 이메일: footer 우선
    footer = soup.find("footer")
    footer_emails = _extract_emails(footer.get_text(" ", strip=True)) if footer else []
    all_emails = _extract_emails(full_text)
    homepage_email = all_emails[0] if all_emails else ""
    business_email = footer_emails[0] if footer_emails else ""

    # 문의 페이지 이메일
    contact_url    = _find_contact_url(soup, url)
    contact_emails: list[str] = []
    if contact_url and contact_url != url:
        c_html = _fetch(contact_url, session)
        if c_html:
            c_soup = BeautifulSoup(c_html, "lxml")
            contact_emails = _extract_emails(c_soup.get_text(" ", strip=True))
        time.sleep(random.uniform(1.0, 2.0))

    business_email = business_email or (contact_emails[0] if contact_emails else "")
    channel_email  = contact_emails[1] if len(contact_emails) > 1 else ""

    # 소셜 링크
    social = {}
    for key, pat in _SOCIAL.items():
        m = pat.search(html)
        social[key] = m.group(0).rstrip("\"'>/") if m else ""

    # 대표 제품 (meta description)
    desc_tag = (
        soup.find("meta", property="og:description")
        or soup.find("meta", attrs={"name": "description"})
    )
    main_product = (desc_tag.get("content") or "")[:100].strip() if desc_tag else ""

    return {
        "brand_name":       brand_name,
        "company_name":     company_name,
        "homepage_url":     url,
        "homepage_email":   homepage_email,
        "business_email":   business_email,
        "contact_page_url": contact_url,
        "instagram_url":    social.get("instagram_url", ""),
        "youtube_url":      social.get("youtube_url", ""),
        "facebook_url":     social.get("facebook_url", ""),
        "kakao_url":        social.get("kakao_url", ""),
        "channel_email":    channel_email,
        "main_product":     main_product,
    }
