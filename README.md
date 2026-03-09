# brand-press-collector

보도자료(뉴스와이어, PRnewswire 등)에서 신제품·신규 브랜드를 자동 수집하여
SQLite DB 및 Google Sheets에 저장하는 파이썬 도구입니다.

## 주요 기능

- 보도자료 사이트 키워드 검색 → 브랜드 홈페이지 URL 추출
- 홈페이지 스크래핑 → 브랜드명·이메일·SNS 링크 수집
- SQLite DB 저장 (URL 기준 upsert, 중복 방지)
- Google Sheets 자동 업로드 (URL 기준 중복 관리)
- Excel 내보내기

## 중복 방지 전략

| 레벨 | 기준 | 비고 |
|------|------|------|
| 1차 | 정규화된 URL | `www` 제거, `https` 통일, trailing slash 제거 |
| 2차 | 도메인 | `http` vs `https`, `www` 유무 차이 흡수 |
| 3차 (Google Sheets) | 정규화 URL | 브랜드명 문자열 비교 **안 함** |

> **수정된 버그**: 기존 코드에서 `EOA`가 구글 시트에 `이오에이`로 저장되어
> 중복 체크가 깨지는 문제 → URL(도메인) 기준으로 변경하여 해결

## 설치

```bash
pip install -r requirements.txt
```

## 설정

```bash
cp .env.example .env
# .env 파일에 Google Sheets ID, 서비스 계정 파일 경로 입력
```

Google Sheets 연동이 필요 없다면 `.env` 설정 없이도 로컬 DB/Excel로 동작합니다.

## 실행

```bash
# 전체 수집 (보도자료 → 홈페이지 스크래핑 → DB + 시트 저장)
python main.py

# URL만 수집 (스크래핑 없음)
python main.py --collect-only

# DB → Excel 내보내기
python main.py --export

# DB → Google Sheets 전체 동기화
python main.py --sync-sheet

# 키워드당 최대 수집 수 조정
python main.py --max-per-query 10
```

## 프로젝트 구조

```
brand-press-collector/
├── main.py                         진입점
├── requirements.txt
├── .env.example
├── collectors/
│   ├── press_collector.py          보도자료 수집
│   └── homepage_scraper.py         홈페이지 스크래핑
└── utils/
    ├── normalize.py                URL·브랜드명 정규화
    ├── db.py                       SQLite upsert / 내보내기
    └── sheets.py                   Google Sheets 연동
```

## 버그 수정 내역

- `search_press_releases_naver`: `encoded` 변수 선언 후 미사용 → 제거
- 브랜드명 추출: 본문 텍스트 파싱 제거 → `og:site_name` 우선 추출
- URL 필터: 뉴스 기사 URL 패턴 과도한 제외 → 정규식 개선
- 중복 검사: 브랜드명 문자열 비교 → URL/도메인 기준으로 변경
- `upsert_brand` 구현: 기존 `INSERT OR IGNORE` → UPDATE 포함 upsert
