"""
Google Sheets 연동

중복 관리:
  - URL 기준으로 중복 체크 (브랜드명 문자열 비교 X)
  - 같은 URL 재수집 시 해당 행 업데이트
  - 첫 실행 시 헤더 자동 생성

설정 (.env 또는 환경변수):
  GOOGLE_CREDENTIALS_FILE  서비스 계정 JSON 경로 (기본: credentials.json)
  GOOGLE_SHEET_ID          스프레드시트 ID
  GOOGLE_SHEET_NAME        시트 탭 이름 (기본: 브랜드목록)
"""

import os
import logging
import time

from utils.normalize import normalize_url

logger = logging.getLogger(__name__)

# ── 시트 컬럼 정의 ─────────────────────────────────────────────
# (순서가 시트 열 순서와 일치)
SHEET_COLUMNS = [
    "brand_name",
    "company_name",
    "homepage_url",       # ← dedup 키 컬럼 (C열)
    "homepage_email",
    "business_email",
    "category",
    "main_product",
    "instagram_url",
    "youtube_url",
    "kakao_url",
    "facebook_url",
    "press_title",
    "source_url",
    "priority_score",
    "collected_at",
]

SHEET_HEADERS = [
    "브랜드명",
    "사업자명",
    "홈페이지 URL",
    "홈페이지 이메일",
    "사업자 이메일",
    "카테고리",
    "대표 제품",
    "인스타그램",
    "유튜브",
    "카카오채널",
    "페이스북",
    "보도자료 제목",
    "출처 URL",
    "우선순위 점수",
    "수집일시",
]

# URL 컬럼이 몇 번째 열인지 (1-based, gspread 기준)
_URL_COL_IDX = SHEET_COLUMNS.index("homepage_url") + 1  # 3

# ── 캐시 (세션 내 재사용) ──────────────────────────────────────
_worksheet = None
_url_to_row: dict[str, int] = {}   # { normalized_url: row_number(1-based) }


def _get_worksheet():
    """워크시트 객체 반환 (싱글톤). 연결 실패 시 None."""
    global _worksheet, _url_to_row

    if _worksheet is not None:
        return _worksheet

    cred_file = os.environ.get("GOOGLE_CREDENTIALS_FILE", "credentials.json")
    sheet_id  = os.environ.get("GOOGLE_SHEET_ID", "")
    tab_name  = os.environ.get("GOOGLE_SHEET_NAME", "브랜드목록")

    if not sheet_id:
        logger.warning(
            "GOOGLE_SHEET_ID 환경변수가 없습니다. "
            "Google Sheets 업로드를 건너뜁니다."
        )
        return None

    if not os.path.exists(cred_file):
        logger.warning(
            f"Google 서비스 계정 파일 없음: {cred_file}. "
            "Google Sheets 업로드를 건너뜁니다."
        )
        return None

    try:
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_file(cred_file, scopes=scopes)
        gc    = gspread.authorize(creds)
        sh    = gc.open_by_key(sheet_id)

        try:
            _worksheet = sh.worksheet(tab_name)
        except gspread.WorksheetNotFound:
            _worksheet = sh.add_worksheet(
                title=tab_name,
                rows=5000,
                cols=len(SHEET_COLUMNS),
            )
            _worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")

        _rebuild_url_index()
        logger.info(f"Google Sheets 연결 완료 (시트: {tab_name}, {len(_url_to_row)}개 기존 항목)")
        return _worksheet

    except Exception as e:
        logger.error(f"Google Sheets 연결 실패: {e}")
        return None


def _rebuild_url_index():
    """
    시트의 URL 열을 읽어 {normalized_url: row_num} 인덱스를 재구성.
    헤더 행(1행)은 건너뜀.
    """
    global _url_to_row
    _url_to_row = {}
    if _worksheet is None:
        return
    try:
        raw_urls = _worksheet.col_values(_URL_COL_IDX)
        for i, url in enumerate(raw_urls):
            if i == 0:          # 헤더 행 스킵
                continue
            if url.strip():
                _url_to_row[normalize_url(url)] = i + 1   # 1-based
    except Exception as e:
        logger.error(f"URL 인덱스 재구성 실패: {e}")


def upload_one(data: dict) -> bool:
    """
    단건 업로드 / 업데이트.
    - 동일 URL → 해당 행 덮어쓰기
    - 신규 URL → 맨 아래 행 추가
    반환: 성공 여부
    """
    ws = _get_worksheet()
    if ws is None:
        return False

    raw_url  = (data.get("homepage_url") or "").strip()
    norm_url = normalize_url(raw_url)
    if not norm_url:
        return False

    row_values = [str(data.get(col) or "") for col in SHEET_COLUMNS]

    try:
        if norm_url in _url_to_row:
            # ── 기존 행 업데이트 ──────────────────────────
            row_num   = _url_to_row[norm_url]
            end_col   = chr(64 + len(SHEET_COLUMNS))   # 알파벳 변환 (최대 Z)
            ws.update(
                f"A{row_num}:{end_col}{row_num}",
                [row_values],
                value_input_option="USER_ENTERED",
            )
            logger.debug(f"시트 업데이트 (행 {row_num}): {norm_url}")
        else:
            # ── 새 행 추가 ────────────────────────────────
            ws.append_row(row_values, value_input_option="USER_ENTERED")
            new_row = len(_url_to_row) + 2    # 헤더 1행 + 기존 n행 + 신규
            _url_to_row[norm_url] = new_row
            logger.debug(f"시트 추가 (행 {new_row}): {norm_url}")

        time.sleep(0.3)   # API rate limit 방지
        return True

    except Exception as e:
        logger.error(f"시트 업로드 실패 [{norm_url}]: {e}")
        return False


def sync_all(brands: list[dict]) -> tuple[int, int]:
    """
    DB의 전체 브랜드 목록을 시트에 동기화.
    반환: (추가 수, 업데이트 수)
    """
    added = updated = 0
    for b in brands:
        norm = normalize_url(b.get("homepage_url", ""))
        existed = norm in _url_to_row
        ok = upload_one(b)
        if ok:
            if existed:
                updated += 1
            else:
                added += 1
        time.sleep(0.2)
    logger.info(f"시트 동기화 완료: 추가 {added}개 / 업데이트 {updated}개")
    return added, updated
