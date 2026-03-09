"""
URL / 브랜드명 정규화 유틸리티

핵심 목적: 동일 업체가 다른 표기로 중복 수집되는 것 방지
  - EOA / 이오에이 / eoa  →  동일 도메인이면 중복
  - (주)ABC / ABC / ABC㈜  →  같은 브랜드
  - www.brand.co.kr / brand.co.kr  →  같은 URL
"""

import re
from urllib.parse import urlparse


# ── URL 정규화 ────────────────────────────────────────────────

def normalize_url(url: str) -> str:
    """
    URL을 dedup 키로 쓸 수 있도록 정규화.
    - scheme 통일 (https)
    - www 제거
    - 소문자
    - trailing slash 제거
    """
    if not url:
        return ""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        if domain.startswith("www."):
            domain = domain[4:]
        path = parsed.path.rstrip("/")
        return f"https://{domain}{path}"
    except Exception:
        return url.lower().rstrip("/")


def get_domain(url: str) -> str:
    """URL에서 정규화된 도메인(www 제거, 소문자) 추출."""
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    try:
        domain = urlparse(url).netloc.lower()
        if domain.startswith("www."):
            domain = domain[4:]
        return domain
    except Exception:
        return ""


# ── 브랜드명 정규화 ───────────────────────────────────────────

# 법인 표기 제거 패턴
_CORP_RE = re.compile(
    r"\(주\)|\(유\)|\(사\)|주식회사|유한회사|유한책임회사|합자회사|㈜"
    r"|co\.,?\s*ltd\.?|inc\.?|llc\.?|corp\.?",
    re.IGNORECASE,
)
# 연속 공백 → 단일 공백
_SPACE_RE = re.compile(r"\s+")


def normalize_brand_name(name: str) -> str:
    """
    브랜드명을 비교용으로 정규화.
    - 법인 표기 제거: (주), 주식회사, Co.,Ltd. 등
    - 소문자 통일
    - 공백·특수문자 제거
    예) '(주)EOA코스메틱' → 'eoa코스메틱'
    """
    if not name:
        return ""
    name = _CORP_RE.sub("", name)
    name = _SPACE_RE.sub("", name)          # 공백 제거
    name = re.sub(r"[^\w가-힣]", "", name)  # 한글·영숫자만
    return name.lower().strip()
