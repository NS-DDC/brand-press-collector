"""
보도자료 기반 브랜드 수집기 - 실행 진입점

실행:
  python main.py              # 전체 수집 (보도자료 → 홈페이지 스크래핑 → DB/시트 저장)
  python main.py --collect-only  # 보도자료 URL 수집만 (스크래핑 없음)
  python main.py --export     # DB → Excel 내보내기만
  python main.py --sync-sheet # DB → Google Sheets 동기화만

환경변수 (.env):
  GOOGLE_CREDENTIALS_FILE  서비스 계정 JSON 경로
  GOOGLE_SHEET_ID          스프레드시트 ID
  GOOGLE_SHEET_NAME        시트 탭 이름
  DB_PATH                  SQLite DB 파일 경로 (기본: brands.db)
"""

import argparse
import logging
import random
import sys
import time
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

from utils.db import init_db, upsert_brand, export_to_excel, get_all_brands, count_brands
from utils.sheets import upload_one, sync_all
from collectors.press_collector import collect_brands_from_press
from collectors.homepage_scraper import scrape_brand_homepage


# ── 로깅 설정 ─────────────────────────────────────────────────

def _setup_logging():
    import os
    os.makedirs("logs", exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = f"logs/run_{ts}.log"
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))

    logging.basicConfig(level=logging.INFO, handlers=[fh, ch])
    return log_file


logger = logging.getLogger(__name__)


# ── 수집 파이프라인 ───────────────────────────────────────────

def run_pipeline(max_per_query: int = 5, skip_scrape: bool = False):
    """
    전체 파이프라인:
    1. 보도자료에서 브랜드 URL 목록 수집
    2. 각 홈페이지 스크래핑
    3. DB upsert
    4. Google Sheets 업로드
    """
    print("\n[1단계] 보도자료에서 브랜드 URL 수집 중...")
    press_brands = collect_brands_from_press(max_per_query=max_per_query)

    if not press_brands:
        print("수집된 보도자료 브랜드 없음. 종료합니다.")
        return

    if skip_scrape:
        print(f"\n[스크래핑 건너뜀] {len(press_brands)}개 URL만 DB에 저장합니다.")
        for brand in press_brands:
            result = upsert_brand(brand)
            print(f"  {result:8s} {brand.get('homepage_url', '')}")
        return

    print(f"\n[2단계] {len(press_brands)}개 홈페이지 상세 수집 중...")
    stats = {"inserted": 0, "updated": 0, "skipped": 0, "failed": 0}

    for i, brand in enumerate(press_brands, 1):
        url = brand["homepage_url"]
        print(f"  [{i}/{len(press_brands)}] {url}")

        try:
            data = scrape_brand_homepage(url)

            if data:
                # 보도자료에서 가져온 메타 정보 병합
                data["category"]    = brand.get("category", data.get("category", "뷰티"))
                data["source_url"]  = brand.get("source_url", url)
                data["press_title"] = brand.get("press_title", "")
                data["collected_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                db_result = upsert_brand(data)
                stats[db_result] = stats.get(db_result, 0) + 1
                print(f"    DB: {db_result}  |  브랜드명: {data.get('brand_name', '?')}")

                # Google Sheets 업로드
                ok = upload_one(data)
                if not ok:
                    logger.debug(f"시트 업로드 실패 또는 미설정: {url}")
            else:
                stats["failed"] += 1
                print(f"    스크래핑 실패")

        except Exception as e:
            logger.error(f"오류 [{url}]: {e}")
            stats["failed"] += 1

        time.sleep(random.uniform(1.5, 2.5))

    print(f"\n{'='*55}")
    print(f"  수집 완료")
    print(f"  신규: {stats['inserted']}  업데이트: {stats['updated']}"
          f"  중복스킵: {stats['skipped']}  실패: {stats['failed']}")
    print(f"  DB 총 {count_brands()}개 브랜드")
    print(f"{'='*55}\n")


# ── CLI ──────────────────────────────────────────────────────

def main():
    log_file = _setup_logging()
    logger.info(f"로그 파일: {log_file}")

    parser = argparse.ArgumentParser(description="보도자료 브랜드 수집기")
    parser.add_argument("--collect-only", action="store_true",
                        help="보도자료 URL 수집만 (홈페이지 스크래핑 없음)")
    parser.add_argument("--export", action="store_true",
                        help="DB 데이터를 Excel로 내보내기")
    parser.add_argument("--sync-sheet", action="store_true",
                        help="DB 전체 데이터를 Google Sheets에 동기화")
    parser.add_argument("--max-per-query", type=int, default=5,
                        help="키워드당 최대 수집 기사 수 (기본: 5)")
    args = parser.parse_args()

    init_db()

    if args.export:
        path = export_to_excel()
        print(f"Excel 저장 완료: {path}" if path else "내보낼 데이터 없음")
        return

    if args.sync_sheet:
        brands = get_all_brands()
        if not brands:
            print("DB에 데이터 없음")
            return
        added, updated = sync_all(brands)
        print(f"시트 동기화 완료: 추가 {added}개 / 업데이트 {updated}개")
        return

    run_pipeline(
        max_per_query=args.max_per_query,
        skip_scrape=args.collect_only,
    )

    # 자동 Excel 내보내기
    path = export_to_excel()
    if path:
        print(f"Excel 저장: {path}")
        print("Google Sheets도 확인해 주세요.")


if __name__ == "__main__":
    main()
