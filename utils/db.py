"""
SQLite 데이터베이스 관리

중복 제거 전략 (3중 가드):
  1. homepage_url (UNIQUE) - 정규화된 URL
  2. domain 인덱스 - www 유무 / http vs https 차이 방지
  3. normalized_name 인덱스 - 브랜드명 표기 차이 방지 (보조)
"""

import os
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime

import pandas as pd

from utils.normalize import normalize_url, get_domain, normalize_brand_name

logger = logging.getLogger(__name__)

# .env 또는 환경변수로 재정의 가능
DB_PATH = os.environ.get("DB_PATH", "brands.db")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "output")

# ── DDL ──────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS brands (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_name       TEXT,
    company_name     TEXT,
    homepage_url     TEXT UNIQUE NOT NULL,   -- 정규화된 URL (1차 dedup 키)
    domain           TEXT,                   -- 도메인만 (2차 dedup 키)
    normalized_name  TEXT,                   -- 정규화 브랜드명 (3차 보조)
    homepage_email   TEXT,
    business_email   TEXT,
    contact_page_url TEXT,
    instagram_url    TEXT,
    youtube_url      TEXT,
    facebook_url     TEXT,
    kakao_url        TEXT,
    channel_email    TEXT,
    category         TEXT,
    main_product     TEXT,
    source_url       TEXT,
    press_title      TEXT,
    priority_score   INTEGER DEFAULT 0,
    notes            TEXT,
    collected_at     TEXT,
    updated_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_domain          ON brands(domain);
CREATE INDEX IF NOT EXISTS idx_normalized_name ON brands(normalized_name);
"""

# INSERT/UPDATE에 사용할 컬럼 목록 (id, created_at 제외)
_COLS = [
    "brand_name", "company_name", "homepage_url", "domain", "normalized_name",
    "homepage_email", "business_email", "contact_page_url",
    "instagram_url", "youtube_url", "facebook_url", "kakao_url", "channel_email",
    "category", "main_product", "source_url", "press_title",
    "priority_score", "notes", "collected_at", "updated_at",
]

# Excel 내보내기용 한글 헤더
COLUMN_LABELS = {
    "id":               "번호",
    "brand_name":       "브랜드명",
    "company_name":     "사업자명",
    "homepage_url":     "홈페이지 URL",
    "homepage_email":   "홈페이지 이메일",
    "business_email":   "사업자 이메일",
    "contact_page_url": "문의 페이지 URL",
    "instagram_url":    "인스타그램",
    "youtube_url":      "유튜브",
    "facebook_url":     "페이스북",
    "kakao_url":        "카카오채널",
    "channel_email":    "채널 이메일",
    "category":         "카테고리",
    "main_product":     "대표 제품",
    "source_url":       "출처 URL",
    "press_title":      "보도자료 제목",
    "priority_score":   "우선순위 점수",
    "notes":            "메모",
    "collected_at":     "수집일시",
    "updated_at":       "업데이트일시",
}


# ── DB 연결 ───────────────────────────────────────────────────

@contextmanager
def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── 초기화 ────────────────────────────────────────────────────

def init_db():
    """DB 파일 및 테이블 초기화"""
    with _conn() as conn:
        conn.executescript(_DDL)
    logger.info(f"DB 초기화 완료: {DB_PATH}")


# ── UPSERT ────────────────────────────────────────────────────

def upsert_brand(data: dict) -> str:
    """
    URL 기준으로 UPSERT.
    - 새 URL → INSERT
    - 기존 URL (또는 동일 도메인) → UPDATE (더 풍부한 데이터로 갱신)
    반환값: 'inserted' | 'updated' | 'skipped'
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    raw_url = (data.get("homepage_url") or "").strip()
    if not raw_url:
        return "skipped"

    # ── 정규화 ──────────────────────────────────────────────
    norm_url = normalize_url(raw_url)
    domain = get_domain(raw_url)
    norm_name = normalize_brand_name(data.get("brand_name", ""))

    data["homepage_url"] = norm_url
    data["domain"] = domain
    data["normalized_name"] = norm_name
    data.setdefault("collected_at", now)
    data["updated_at"] = now
    data.setdefault("notes", "")
    data.setdefault("priority_score", 0)

    try:
        with _conn() as conn:
            # 1차: URL 일치
            row = conn.execute(
                "SELECT id FROM brands WHERE homepage_url = ?", (norm_url,)
            ).fetchone()

            # 2차: 도메인 일치 (www 유무 / http-https 차이)
            if row is None and domain:
                row = conn.execute(
                    "SELECT id FROM brands WHERE domain = ?", (domain,)
                ).fetchone()

            if row:
                # ── UPDATE (기존 레코드 갱신) ──────────────
                # collected_at은 최초 수집일 보존, 나머지는 갱신
                update_cols = [
                    c for c in _COLS
                    if c != "collected_at" and data.get(c) not in (None, "", 0)
                ]
                if not update_cols:
                    return "skipped"
                set_clause = ", ".join(f"{c} = ?" for c in update_cols)
                values = [data.get(c) for c in update_cols] + [row["id"]]
                conn.execute(
                    f"UPDATE brands SET {set_clause} WHERE id = ?", values
                )
                return "updated"
            else:
                # ── INSERT ────────────────────────────────
                cols = ", ".join(_COLS)
                placeholders = ", ".join("?" for _ in _COLS)
                values = [data.get(c, "") for c in _COLS]
                conn.execute(
                    f"INSERT INTO brands ({cols}) VALUES ({placeholders})", values
                )
                return "inserted"

    except sqlite3.IntegrityError:
        # homepage_url UNIQUE 위반: 경쟁 조건에서 동시 삽입 시
        logger.debug(f"중복 무시: {norm_url}")
        return "skipped"
    except Exception as e:
        logger.error(f"DB upsert 오류 [{norm_url}]: {e}")
        return "skipped"


# ── 조회 ──────────────────────────────────────────────────────

def get_all_brands() -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM brands ORDER BY priority_score DESC, collected_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_all_domains() -> set[str]:
    """중복 체크용: 저장된 모든 도메인 반환"""
    with _conn() as conn:
        rows = conn.execute("SELECT domain FROM brands WHERE domain != ''").fetchall()
    return {r["domain"] for r in rows}


def get_all_urls() -> set[str]:
    """중복 체크용: 저장된 모든 정규화 URL 반환"""
    with _conn() as conn:
        rows = conn.execute("SELECT homepage_url FROM brands").fetchall()
    return {r["homepage_url"] for r in rows}


def count_brands() -> int:
    with _conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM brands").fetchone()[0]


# ── 내보내기 ──────────────────────────────────────────────────

def export_to_excel(filepath: str = None) -> str:
    """수집 데이터를 Excel 파일로 내보내기"""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if not filepath:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filepath = os.path.join(OUTPUT_DIR, f"brands_{ts}.xlsx")

    brands = get_all_brands()
    if not brands:
        logger.warning("내보낼 데이터 없음")
        return ""

    df = pd.DataFrame(brands)
    ordered = [c for c in COLUMN_LABELS if c in df.columns]
    df = df[ordered].rename(columns=COLUMN_LABELS)

    with pd.ExcelWriter(filepath, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="브랜드목록")
        ws = writer.sheets["브랜드목록"]
        for col_cells in ws.iter_cols(min_row=1, max_row=1):
            col_letter = col_cells[0].column_letter
            max_len = max(len(str(cell.value or "")) for cell in ws[col_letter])
            ws.column_dimensions[col_letter].width = min(max_len + 4, 50)

    logger.info(f"Excel 저장: {filepath} ({len(df)}행)")
    return filepath
