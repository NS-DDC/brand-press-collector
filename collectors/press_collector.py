"""
보도자료 기반 브랜드 수집기

신제품 출시 / 신규 브랜드 런칭 보도자료에서 브랜드명 + 홈페이지 URL 추출.
수집 대상: 뉴스와이어, PRnewswire 등 보도자료 전문 사이트

수정 사항 (버그 픽스):
  1. search_press_releases_naver - encoded 변수 선언 후 미사용 버그 제거
  2. is_brand_url - 뉴스 기사 URL 필터 정규식 과도한 제외 문제 개선
  3. extract_brand_from_press - og:site_name 우선으로 브랜드명 추출
  4. URL 정규화 통합 - normalize_url() 사용
  5. 중복 감지 - 도메인 기준으로 일관성 있게 처리
"""

import re
import time
import random
import logging

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from urllib.parse import urlparse, quote, urljoin
import warnings

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from utils.normalize import normalize_url, get_domain

logger = logging.getLogger(__name__)

# ── 설정 ─────────────────────────────────────────────────────

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9",
}

# 보도자료 검색 키워드
PRESS_QUERIES = [
    "신제품 출시 뷰티 브랜드",
    "신규 브랜드 런칭 화장품",
    "신제품 출시 건강기능식품",
    "신규 브랜드 런칭 이너뷰티",
    "신제품 출시 스킨케어",
    "신규 브랜드 런칭 뷰티디바이스",
    "신제품 출시 건강식품 영양제",
    "신규 브랜드 런칭 리빙",
    "신제품 출시 반려동물",
    "뷰티 브랜드 론칭",
    "화장품 신제품 공식 출시",
    "건강기능식품 신규 출시",
]

# 보도자료 전문 사이트
PRESS_SITES = [
    "https://www.newswire.co.kr",
    "https://www.prnewswire.co.kr",
]

# 수집 대상 홈페이지에서 제외할 도메인
_EXCLUDE_DOMAINS = frozenset([
    "naver.com", "kakao.com", "daum.net", "google.com",
    "youtube.com", "instagram.com", "facebook.com", "twitter.com", "x.com",
    "newswire.co.kr", "prnewswire", "newsis.com", "news1.kr",
    "yonhap", "mk.co.kr", "hankyung.com", "chosun.com", "joins.com",
    "coupang.com", "gmarket.co.kr", "11st.co.kr", "auction.co.kr",
    "oliveyoung.co.kr", "ssg.com", "lotteon.com",
    "smartstore.naver", "storefarm.naver",
    "tistory.com", "brunch.co.kr",
    ".go.kr", ".or.kr", ".ac.kr",
])

# 뉴스 기사 URL 패턴 (제외 대상)
_NEWS_URL_RE = re.compile(
    r"(articleview|newsview|/news/\d|idxno=|artid=|article_id=|newsId=)", re.I
)

# 카테고리 키워드 매핑
_CATEGORY_KEYWORDS = {
    "건강기능식품": ["건강기능식품", "영양제", "콜라겐", "유산균", "프로틴", "비타민", "이너뷰티"],
    "리빙":        ["리빙", "가전", "인테리어", "침구", "가구", "소형가전"],
    "반려동물":    ["반려동물", "펫푸드", "강아지", "고양이", "펫"],
    "식품":        ["식품", "간편식", "밀키트", "음료", "건강간식"],
}


# ── URL 필터 ──────────────────────────────────────────────────

def is_brand_url(url: str) -> bool:
    """브랜드 홈페이지로 적합한 URL인지 검증"""
    if not url or not url.startswith("http"):
        return False
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        path   = parsed.path.lower()

        if not domain:
            return False

        # 제외 도메인 체크
        for excl in _EXCLUDE_DOMAINS:
            if excl in domain:
                return False

        # 뉴스 기사 URL 패턴 제외
        if _NEWS_URL_RE.search(url):
            return False

        # 숫자로만 구성된 긴 경로 세그먼트 제외 (뉴스 ID)
        for segment in path.split("/"):
            if re.match(r"^\d{5,}$", segment):
                return False

        return True
    except Exception:
        return False


# ── 검색 ─────────────────────────────────────────────────────

def get_press_article_urls(site_url: str, keyword: str, max_results: int = 10) -> list[str]:
    """보도자료 사이트에서 키워드 검색 후 기사 URL 수집"""
    urls: list[str] = []
    try:
        if "newswire.co.kr" in site_url:
            search_url = f"https://www.newswire.co.kr/?s={quote(keyword)}"
            resp = requests.get(search_url, headers=HEADERS, timeout=12)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            for a in soup.find_all("a", href=True):
                href = a["href"]
                if (
                    "newswire.co.kr" in href
                    and ("newsRead.php" in href or "/news/" in href)
                    and href not in urls
                ):
                    urls.append(href)
                    if len(urls) >= max_results:
                        break

        elif "prnewswire.co.kr" in site_url:
            search_url = f"https://www.prnewswire.co.kr/search/ko/news/releases/{quote(keyword)}.html"
            resp = requests.get(search_url, headers=HEADERS, timeout=12)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "prnewswire.co.kr" in href and href not in urls:
                    urls.append(href)
                    if len(urls) >= max_results:
                        break

    except Exception as e:
        logger.warning(f"보도자료 검색 오류 ({site_url}): {e}")

    return urls


def search_press_releases_naver(query: str, max_results: int = 5) -> list[str]:
    """
    네이버에서 보도자료 관련 기사 URL 수집.

    버그 수정: 기존 코드에서 encoded 변수를 만들고 사용하지 않는 버그 제거.
    search_url을 quote(query + ' 신제품 출시 보도자료')로 직접 구성.
    """
    combined_query = query + " 신제품 출시 보도자료 site:newswire.co.kr"
    search_url = (
        f"https://search.naver.com/search.naver"
        f"?where=web&query={quote(combined_query)}"
    )
    urls: list[str] = []
    try:
        resp = requests.get(search_url, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if (
                "newswire.co.kr" in href
                and ("newsRead.php" in href or "/news/" in href)
                and href not in seen
            ):
                seen.add(href)
                urls.append(href)
                if len(urls) >= max_results:
                    break

    except Exception as e:
        logger.warning(f"네이버 보도자료 검색 오류: {e}")

    return urls


# ── 기사 파싱 ─────────────────────────────────────────────────

def _detect_category(text: str) -> str:
    """본문 텍스트에서 카테고리 추정"""
    for category, keywords in _CATEGORY_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            return category
    return "뷰티"


def extract_brand_from_press(article_url: str) -> dict | None:
    """
    보도자료 기사 URL에서 브랜드명 + 홈페이지 URL 추출.

    개선:
    - 기사 내 링크에서 브랜드 홈페이지 URL 수집 (도메인 중복 제거)
    - og:site_name → og:title → h1 순서로 브랜드명 추출
    - 카테고리 자동 감지
    """
    try:
        resp = requests.get(article_url, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        text = soup.get_text(separator=" ", strip=True)

        # ── 홈페이지 URL 수집 ────────────────────────────
        brand_urls: list[str] = []
        seen_domains: set[str] = set()

        # 1. 기사 내 <a> 링크
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith("http") and is_brand_url(href):
                domain = get_domain(href)
                if domain and domain not in seen_domains:
                    seen_domains.add(domain)
                    brand_urls.append(normalize_url(href))

        # 2. 기사 본문 텍스트에서 URL 패턴 추출 (링크에 없는 경우)
        url_pattern = re.compile(r"https?://[^\s\)\]\>\"\']+")
        for url in url_pattern.findall(text):
            url = url.rstrip(".,;)")
            if is_brand_url(url):
                domain = get_domain(url)
                if domain and domain not in seen_domains:
                    seen_domains.add(domain)
                    brand_urls.append(normalize_url(url))

        if not brand_urls:
            return None

        # ── 브랜드명 추출 ─────────────────────────────────
        brand_name = ""

        # og:site_name 우선
        og_site = soup.find("meta", property="og:site_name")
        if og_site and (v := (og_site.get("content") or "").strip()):
            brand_name = v

        # og:title → 제목 앞부분
        if not brand_name:
            og_title = soup.find("meta", property="og:title")
            if og_title and (v := (og_title.get("content") or "").strip()):
                brand_name = v.split("|")[0].split("-")[0].strip()

        # h1
        if not brand_name:
            h1 = soup.find("h1")
            if h1:
                brand_name = h1.get_text(strip=True)[:50]

        # ── 제목 (보도자료 원문 제목) ─────────────────────
        press_title = ""
        og_title_tag = soup.find("meta", property="og:title")
        if og_title_tag:
            press_title = (og_title_tag.get("content") or "")[:80].strip()
        elif soup.find("h1"):
            press_title = soup.find("h1").get_text(strip=True)[:80]

        return {
            "homepage_url": brand_urls[0],
            "brand_name":   brand_name,
            "category":     _detect_category(text),
            "source_url":   article_url,
            "press_title":  press_title,
            "is_new_brand": any(
                kw in text for kw in ["신규", "런칭", "론칭", "출시", "신제품"]
            ),
        }

    except Exception as e:
        logger.warning(f"기사 파싱 오류 [{article_url}]: {e}")
        return None


# ── 메인 수집 루프 ────────────────────────────────────────────

def collect_brands_from_press(max_per_query: int = 5) -> list[dict]:
    """
    보도자료 키워드 × 사이트를 순회하며 브랜드 정보 수집.
    반환: 브랜드 dict 리스트 (homepage_url 기준 중복 제거됨)
    """
    all_brands: list[dict] = []
    seen_domains: set[str] = set()

    total = len(PRESS_QUERIES)
    logger.info(f"보도자료 수집 시작 - {total}개 키워드")
    print(f"\n{'='*55}")
    print(f"  보도자료 브랜드 수집 시작  ({total}개 키워드)")
    print(f"{'='*55}\n")

    for idx, query in enumerate(PRESS_QUERIES, 1):
        print(f"[{idx}/{total}] {query}")

        # 뉴스와이어 검색
        article_urls = get_press_article_urls(PRESS_SITES[0], query, max_per_query)

        # 네이버 보도자료 검색 (보완)
        naver_urls = search_press_releases_naver(query, max_per_query)

        # 중복 제거 후 최대 max_per_query개
        all_article_urls = list(dict.fromkeys(article_urls + naver_urls))[:max_per_query]

        new_count = 0
        for article_url in all_article_urls:
            result = extract_brand_from_press(article_url)
            if result:
                domain = get_domain(result["homepage_url"])
                if domain and domain not in seen_domains:
                    seen_domains.add(domain)
                    all_brands.append(result)
                    new_count += 1
                    title_preview = result.get("press_title", "")[:30]
                    print(f"  ✅ {domain}  ({title_preview})")
            time.sleep(random.uniform(1.0, 2.0))

        print(f"  → 신규 {new_count}개 (누적: {len(all_brands)}개)")
        time.sleep(random.uniform(2.0, 3.5))

    print(f"\n보도자료 수집 완료 - 총 {len(all_brands)}개\n")
    return all_brands
