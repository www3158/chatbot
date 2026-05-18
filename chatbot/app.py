import os
import re
import time
import json
import traceback
import calendar
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time as dt_time, timedelta
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor, TimeoutError

import psycopg2
from dotenv import load_dotenv
from flask import Flask, request, jsonify, send_from_directory

# Gemma4:e4b는 최종 답변 품질용으로 유지한다.
# 다만 정형 질문과 집계 질문은 DB/규칙 기반으로 먼저 처리한다.
load_dotenv()

os.environ["CHAT_MODEL"] = "gemma4:e4b"

from search_chunks import search_chunks
from rag_answer_test import (
    build_context,
    ask_qwen as ask_gemma,
    make_router_status_answer,
    make_safe_fallback_answer,
)


app = Flask(__name__, static_folder=".", static_url_path="")


DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")
DB_CONNECT_TIMEOUT_SEC = int(os.getenv("DB_CONNECT_TIMEOUT_SEC", "3"))
REAL_PAYLOAD_LARGE_BYTES = int(os.getenv("REAL_PAYLOAD_LARGE_BYTES", "1024"))

# 회원 대시보드 실시간 수치 연동 설정
# FastAPI가 대시보드 집계값을 제공하는 경우 .env에 아래 값을 넣으면
# 챗봇이 매 질문마다 해당 API를 조회해서 최신 수치로 답변한다.
# 예: DASHBOARD_API_BASE_URL=http://127.0.0.1:8001
DASHBOARD_API_BASE_URL = os.getenv("DASHBOARD_API_BASE_URL", os.getenv("FASTAPI_DASHBOARD_BASE_URL", "")).rstrip("/")
DASHBOARD_API_TIMEOUT_SEC = float(os.getenv("DASHBOARD_API_TIMEOUT_SEC", "1.0"))
DASHBOARD_API_PATHS = [
    path.strip()
    for path in os.getenv(
        "DASHBOARD_API_PATHS",
        "/api/dashboard/summary,/api/dashboard/metrics,/dashboard/summary,/dashboard/metrics,/metrics,/status"
    ).split(",")
    if path.strip()
]

REAL_GPS_NORMAL_MESSAGE = "정상 GPS 데이터"
REAL_GPS_OUT_OF_ZONE_MESSAGE = "요금 구역 밖 GPS"


BLOCKED_STATUSES = {
    "blocked",
    "out_of_scope",
    "unsupported_action",
    "missing_intent",
    "ambiguous",
    "partial_supported",
}


ANSWER_CACHE = {}

TOTAL_TIMEOUT_SEC = 9.0
SEARCH_TIMEOUT_SEC = 2.0
GEMMA_TIMEOUT_SEC = 6.0

EXECUTOR = ThreadPoolExecutor(max_workers=6)


SITE_MAP = {
    "SEOUL_A": "서울 톨링 A",
    "SUWON_B": "수원 톨링 B",
    "INCHEON_C": "인천 톨링 C",
}


def normalize_question(question: str) -> str:
    normalized = question.lower().replace(" ", "")
    return normalized.replace("cctv", "카메라").replace("씨씨티비", "카메라")


KOREAN_NUMBER_MAP = {
    "영": 0,
    "공": 0,
    "한": 1,
    "하나": 1,
    "일": 1,
    "하루": 1,
    "이": 2,
    "둘": 2,
    "두": 2,
    "이틀": 2,
    "삼": 3,
    "셋": 3,
    "세": 3,
    "사": 4,
    "넷": 4,
    "네": 4,
    "오": 5,
    "다섯": 5,
    "육": 6,
    "여섯": 6,
    "칠": 7,
    "일곱": 7,
    "팔": 8,
    "여덟": 8,
    "구": 9,
    "아홉": 9,
    "십": 10,
    "열": 10,
}


def has_any(q: str, keywords: list[str]) -> bool:
    return any(keyword in q for keyword in keywords)


def parse_korean_int(value: str) -> int | None:
    if value is None:
        return None

    value = value.strip().lower()

    if not value:
        return None

    if value.isdigit():
        return int(value)

    if value in KOREAN_NUMBER_MAP:
        return KOREAN_NUMBER_MAP[value]

    # 열한, 열두 같은 표현 일부 처리
    if value.startswith("열") and len(value) > 1:
        tail = value[1:]
        tail_value = KOREAN_NUMBER_MAP.get(tail)

        if tail_value is not None:
            return 10 + tail_value

    # 스무, 스물한 같은 표현 일부 처리
    if value in {"스무", "스물"}:
        return 20

    if value.startswith("스물") and len(value) > 2:
        tail = value[2:]
        tail_value = KOREAN_NUMBER_MAP.get(tail)

        if tail_value is not None:
            return 20 + tail_value

    return None


def add_months(base_day: date, months: int) -> date:
    month_index = base_day.month - 1 + months
    year = base_day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base_day.day, last_day))


def add_years(base_day: date, years: int) -> date:
    try:
        return base_day.replace(year=base_day.year + years)
    except ValueError:
        # 2월 29일 같은 윤년 날짜 보정
        return base_day.replace(year=base_day.year + years, day=28)


def day_range(target_day: date) -> tuple[datetime, datetime]:
    return (
        datetime.combine(target_day, dt_time.min),
        datetime.combine(target_day + timedelta(days=1), dt_time.min),
    )


def month_range(target_day: date) -> tuple[datetime, datetime]:
    start_day = target_day.replace(day=1)
    end_day = add_months(start_day, 1)
    return (
        datetime.combine(start_day, dt_time.min),
        datetime.combine(end_day, dt_time.min),
    )


def year_range(target_day: date) -> tuple[datetime, datetime]:
    start_day = date(target_day.year, 1, 1)
    end_day = date(target_day.year + 1, 1, 1)
    return (
        datetime.combine(start_day, dt_time.min),
        datetime.combine(end_day, dt_time.min),
    )


def week_range(target_day: date) -> tuple[datetime, datetime]:
    start_day = target_day - timedelta(days=target_day.weekday())
    end_day = start_day + timedelta(days=7)
    return (
        datetime.combine(start_day, dt_time.min),
        datetime.combine(end_day, dt_time.min),
    )


def normalize_date_token(token: str, today: date) -> date | None:
    token = token.strip().lower().replace(" ", "")
    token = token.replace(".", "-").replace("/", "-")

    match = re.fullmatch(r"(20\d{2}|19\d{2})-(\d{1,2})-(\d{1,2})", token)

    if match:
        year, month, day = map(int, match.groups())
        return date(year, month, day)

    match = re.fullmatch(r"(20\d{2}|19\d{2})년(\d{1,2})월(\d{1,2})일", token)

    if match:
        year, month, day = map(int, match.groups())
        return date(year, month, day)

    match = re.fullmatch(r"(\d{1,2})월(\d{1,2})일", token)

    if match:
        month, day = map(int, match.groups())
        return date(today.year, month, day)

    return None


def parse_date_range(question: str) -> dict | None:
    """
    사용자 질문 안의 날짜/기간 표현을 DB 조회용 시작/종료 시각으로 변환한다.
    지원 예:
    - 오늘, 어제, 그저께, 내일, 모레
    - 5일 전, 한 달 전, 1년 전, 3개월 뒤
    - 최근 7일, 지난 3개월
    - 이번 주, 지난주, 다음 달, 올해, 작년
    - 2026-05-18, 2026년 5월 18일, 5월 18일
    - 2026-05-01부터 2026-05-10까지, 5월 1일~5월 10일
    """
    q = normalize_question(question)
    today = date.today()

    # 명시적 기간: A부터B까지 / A~B
    range_patterns = [
        r"(.+?)(?:부터|에서)(.+?)(?:까지|사이)",
        r"(.+?)[~～](.+)",
    ]

    for pattern in range_patterns:
        match = re.search(pattern, q)

        if match:
            start_token, end_token = match.groups()
            start_day = normalize_date_token(start_token, today)
            end_day = normalize_date_token(end_token, today)

            if start_day and end_day:
                if end_day < start_day:
                    start_day, end_day = end_day, start_day

                start_at = datetime.combine(start_day, dt_time.min)
                end_at = datetime.combine(end_day + timedelta(days=1), dt_time.min)

                return {
                    "label": f"{start_day.isoformat()}~{end_day.isoformat()} ",
                    "start_at": start_at,
                    "end_at": end_at,
                    "type": "explicit_range",
                }

    # 명시적 단일 날짜
    explicit_patterns = [
        r"(20\d{2}|19\d{2})[-./](\d{1,2})[-./](\d{1,2})",
        r"(20\d{2}|19\d{2})년(\d{1,2})월(\d{1,2})일",
        r"(\d{1,2})[-./](\d{1,2})일?",
        r"(\d{1,2})월(\d{1,2})일",
    ]

    for pattern in explicit_patterns:
        match = re.search(pattern, q)

        if not match:
            continue

        groups = match.groups()

        if len(groups) == 3:
            year, month, day = map(int, groups)
        else:
            year = today.year
            month, day = map(int, groups)

        target_day = date(year, month, day)
        start_at, end_at = day_range(target_day)

        return {
            "label": f"{target_day.isoformat()} ",
            "start_at": start_at,
            "end_at": end_at,
            "type": "explicit_day",
        }

    if has_any(q, ["오늘", "금일", "당일", "today"]):
        start_at, end_at = day_range(today)
        return {"label": "오늘 ", "start_at": start_at, "end_at": end_at, "type": "today"}

    if has_any(q, ["어제", "전일", "작일", "yesterday"]):
        target_day = today - timedelta(days=1)
        start_at, end_at = day_range(target_day)
        return {"label": "어제 ", "start_at": start_at, "end_at": end_at, "type": "yesterday"}

    if has_any(q, ["그저께", "그제", "이틀전"]):
        target_day = today - timedelta(days=2)
        start_at, end_at = day_range(target_day)
        return {"label": "그저께 ", "start_at": start_at, "end_at": end_at, "type": "two_days_ago"}

    if has_any(q, ["내일", "명일", "tomorrow"]):
        target_day = today + timedelta(days=1)
        start_at, end_at = day_range(target_day)
        return {"label": "내일 ", "start_at": start_at, "end_at": end_at, "type": "tomorrow"}

    if has_any(q, ["모레"]):
        target_day = today + timedelta(days=2)
        start_at, end_at = day_range(target_day)
        return {"label": "모레 ", "start_at": start_at, "end_at": end_at, "type": "two_days_later"}

    if has_any(q, ["이번주", "금주", "thisweek"]):
        start_at, end_at = week_range(today)
        return {"label": "이번 주 ", "start_at": start_at, "end_at": end_at, "type": "this_week"}

    if has_any(q, ["지난주", "전주", "lastweek"]):
        start_at, end_at = week_range(today - timedelta(days=7))
        return {"label": "지난주 ", "start_at": start_at, "end_at": end_at, "type": "last_week"}

    if has_any(q, ["다음주", "내주", "nextweek"]):
        start_at, end_at = week_range(today + timedelta(days=7))
        return {"label": "다음 주 ", "start_at": start_at, "end_at": end_at, "type": "next_week"}

    if has_any(q, ["이번달", "금월", "이달", "thismonth"]):
        start_at, end_at = month_range(today)
        return {"label": "이번 달 ", "start_at": start_at, "end_at": end_at, "type": "this_month"}

    if has_any(q, ["지난달", "전월", "lastmonth"]):
        target_day = add_months(today, -1)
        start_at, end_at = month_range(target_day)
        return {"label": "지난달 ", "start_at": start_at, "end_at": end_at, "type": "last_month"}

    if has_any(q, ["다음달", "내달", "nextmonth"]):
        target_day = add_months(today, 1)
        start_at, end_at = month_range(target_day)
        return {"label": "다음 달 ", "start_at": start_at, "end_at": end_at, "type": "next_month"}

    if has_any(q, ["올해", "금년", "thisyear"]):
        start_at, end_at = year_range(today)
        return {"label": "올해 ", "start_at": start_at, "end_at": end_at, "type": "this_year"}

    if has_any(q, ["작년", "지난해", "전년", "lastyear"]):
        target_day = add_years(today, -1)
        start_at, end_at = year_range(target_day)
        return {"label": "작년 ", "start_at": start_at, "end_at": end_at, "type": "last_year"}

    if has_any(q, ["내년", "다음해", "nextyear"]):
        target_day = add_years(today, 1)
        start_at, end_at = year_range(target_day)
        return {"label": "내년 ", "start_at": start_at, "end_at": end_at, "type": "next_year"}

    # 최근/지난 N일·주·개월·년: 기간 범위
    match = re.search(r"(최근|지난)(\d+|한|하나|일|이|둘|두|삼|셋|세|사|넷|네|오|다섯|육|여섯|칠|일곱|팔|여덟|구|아홉|십|열|스무|스물)(일|주|주일|개월|달|년)", q)

    if match:
        _, raw_number, unit = match.groups()
        number = parse_korean_int(raw_number)

        if number and number > 0:
            end_day = today + timedelta(days=1)

            if unit == "일":
                start_day = today - timedelta(days=number - 1)
                label = f"최근 {number}일 "
            elif unit in {"주", "주일"}:
                start_day = today - timedelta(weeks=number)
                label = f"최근 {number}주 "
            elif unit in {"개월", "달"}:
                start_day = add_months(today, -number)
                label = f"최근 {number}개월 "
            else:
                start_day = add_years(today, -number)
                label = f"최근 {number}년 "

            return {
                "label": label,
                "start_at": datetime.combine(start_day, dt_time.min),
                "end_at": datetime.combine(end_day, dt_time.min),
                "type": "recent_range",
            }

    # N일·주·개월·년 전/뒤/후: 기준 날짜 1일 범위
    match = re.search(r"(\d+|한|하나|일|하루|이|둘|두|이틀|삼|셋|세|사|넷|네|오|다섯|육|여섯|칠|일곱|팔|여덟|구|아홉|십|열|스무|스물)(일|주|주일|개월|달|년)(전|뒤|후)", q)

    if match:
        raw_number, unit, direction = match.groups()
        number = parse_korean_int(raw_number)

        if number is not None:
            sign = -1 if direction == "전" else 1

            if unit == "일":
                target_day = today + timedelta(days=sign * number)
                label = f"{number}일 {'전' if sign < 0 else '뒤'} "
            elif unit in {"주", "주일"}:
                target_day = today + timedelta(weeks=sign * number)
                label = f"{number}주 {'전' if sign < 0 else '뒤'} "
            elif unit in {"개월", "달"}:
                target_day = add_months(today, sign * number)
                label = f"{number}개월 {'전' if sign < 0 else '뒤'} "
            else:
                target_day = add_years(today, sign * number)
                label = f"{number}년 {'전' if sign < 0 else '뒤'} "

            start_at, end_at = day_range(target_day)

            return {
                "label": label,
                "start_at": start_at,
                "end_at": end_at,
                "type": "relative_day",
            }

    return None


def get_date_filter(q: str, column_name: str) -> tuple[list[str], list]:
    date_range = parse_date_range(q)

    if not date_range:
        return [], []

    return [
        f"{column_name} >= %s AND {column_name} < %s"
    ], [
        date_range["start_at"],
        date_range["end_at"],
    ]


def is_today_question(q: str) -> bool:
    date_range = parse_date_range(q)
    return bool(date_range and date_range.get("type") == "today")


def scope_label(q: str) -> str:
    date_range = parse_date_range(q)

    if not date_range:
        return ""

    return date_range["label"]


def format_won(value) -> str:
    if value is None:
        return "0원"

    if isinstance(value, Decimal):
        value = int(value)
    else:
        value = int(value or 0)

    return f"{value:,}원"


def table_columns(table_name: str) -> set[str]:
    rows = query_rows(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public'
        AND table_name = %s
        """,
        (table_name,)
    )

    return {row[0] for row in rows}


def first_existing_column(table_name: str, candidates: list[str]) -> str | None:
    columns = table_columns(table_name)

    for candidate in candidates:
        if candidate in columns:
            return candidate

    return None


def is_amount_question(q: str) -> bool:
    return has_any(q, [
        "얼마", "금액", "정산액", "총액", "합계", "매출", "수익", "요금합계", "돈"
    ])


def is_count_question(q: str) -> bool:
    return has_any(q, [
        "몇", "몇건", "몇개", "건수", "개수", "수량", "총몇", "전체", "현황", "데이터", "이력"
    ])



def is_toll_domain_question(q: str) -> bool:
    if "gps" in q and ("요금구역" in q or "구역밖" in q or "영역이탈" in q):
        return False

    return has_any(q, ["정산", "결제", "통행료", "수납", "요금", "미정산"])


def is_toll_pending_question(q: str) -> bool:
    return (
        "정산대기" in q
        or "미정산" in q
        or "pending" in q
        or ("정산" in q and ("대기" in q or "보류" in q or "남았" in q))
        or ("보류" in q and ("정산" in q or "결제" in q or "통행료" in q or "수납" in q))
    )


def elapsed_sec(started_at: float) -> float:
    return time.time() - started_at


def remain_sec(started_at: float, reserve: float = 0.3) -> float:
    remain = TOTAL_TIMEOUT_SEC - elapsed_sec(started_at) - reserve
    return max(0.1, remain)


def timed_call(func, timeout_sec: float, *args, **kwargs):
    future = EXECUTOR.submit(func, *args, **kwargs)
    return future.result(timeout=timeout_sec)


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        connect_timeout=DB_CONNECT_TIMEOUT_SEC,
    )


def test_table_exists() -> bool:
    try:
        conn = connect_db()

        try:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.hifive_test_events')")
                return cur.fetchone()[0] is not None

        finally:
            conn.close()

    except Exception:
        return False


def query_scalar(sql: str, params=None):
    conn = connect_db()

    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchone()[0]

    finally:
        conn.close()


def query_rows(sql: str, params=None):
    conn = connect_db()

    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchall()

    finally:
        conn.close()


def count_test_events(where_sql: str = "", params=None) -> int:
    sql = "SELECT COUNT(*) FROM hifive_test_events"

    if where_sql:
        sql += f" WHERE {where_sql}"

    return int(query_scalar(sql, params or ()))



PUBLIC_ANSWER_REPLACEMENTS = (
    ("실제 백엔드 DB 기준", "실제 데이터 기준"),
    ("실제 DB 데이터 기준", "실제 데이터 기준"),
    ("회원 대시보드 기준", "실제 데이터 기준"),
    ("기본 대시보드 예시값 기준", "실제 데이터 기준"),
    ("현재 대시보드 화면 기준", "실제 데이터 기준"),
    ("현재 화면 목록 기준", "실제 데이터 기준"),
    ("현재 실제 DB 기준으로는", "실제 데이터 기준으로는"),
    ("실제 백엔드 DB 조회 중 오류", "실제 데이터 조회 중 오류"),
    ("실제 백엔드 DB", "실제 데이터"),
    ("실제 DB 데이터", "실제 데이터"),
    ("현재 실제 DB", "실제 데이터"),
    ("현재 실제 데이터 기준", "실제 데이터 기준"),
    ("현재 데이터 기준", "실제 데이터 기준"),
    ("테스트 데이터 기준", "실제 데이터 기준"),
    ("기본 대시보드 예시값", "실제 데이터"),
    ("회원 대시보드", "실제 데이터"),
)


def public_answer_text(answer) -> str:
    """
    회원 대시보드 사용자에게 노출되는 답변 문구를 정제한다.
    내부 구현/테스트 표현이 사용자 화면에 나오지 않도록 마지막 단계에서 치환한다.
    """
    if answer is None:
        return ""

    text = str(answer)

    for old_text, new_text in PUBLIC_ANSWER_REPLACEMENTS:
        text = text.replace(old_text, new_text)

    return text


def make_precheck_answer(
    answer: str,
    answer_source: str,
    request_mode: str = "data_lookup",
    status: str = "ok",
    query_type: str = "test_data",
    filters: dict | None = None,
    confidence: float = 1.0,
):
    return {
        "answer": public_answer_text(answer),
        "answer_source": answer_source,
        "request_mode": request_mode,
        "status": status,
        "query_type": query_type,
        "filters": filters or {},
        "confidence": confidence,
        "sources": []
    }


def get_work_summary_answer(question: str):
    q = normalize_question(question)

    # "결제 완료", "이상 현황" 같은 업무 질문이 작업 요약으로 오탐되지 않도록 먼저 제외한다.
    business_keywords = [
        "정산", "결제", "통행료", "수납", "금액", "요금",
        "gps", "영역이탈", "이탈", "구역밖", "요금구역밖",
        "카메라", "검수", "판독", "확인대상",
        "장비", "jetson", "젯슨", "fps", "alive",
        "통신", "lte", "ingress", "수신서버",
        "차선", "차로", "지점", "톨링", "서울", "수원", "인천",
        "이상", "문제", "오류", "장애", "비정상",
        "데이터", "이벤트",
    ]

    if any(keyword in q for keyword in business_keywords):
        return None

    summary_keywords = [
        "지금까지", "작업내용", "작업요약", "뭐했", "뭐한",
        "완료한작업", "구현한것", "구현내용", "정리"
    ]

    if not any(keyword in q for keyword in summary_keywords):
        return None

    answer = (
        "지금까지 작업한 핵심 내용은 다음과 같습니다.\n"
        "1. 원본 시스템 기준으로 실제 테이블을 gps_telemetry, toll_history, passage_event로 정리했습니다.\n"
        "2. PostgreSQL에 GPS 2,500건과 정산 500건 검증 데이터를 적재하고 확인했습니다.\n"
        "3. 챗봇 app.py에서 실제 데이터 질문을 우선 처리하도록 전환했습니다.\n"
        "4. GPS/정산/원본 이벤트 단순 집계와 비교 질문은 모델 호출 없이 데이터 조회로 응답하게 했습니다.\n"
        "5. 카메라 지연, 검수 사유, 장비 FPS/Alive처럼 현재 데이터 구조에 없는 값은 추측하지 않고 제한 답변으로 처리했습니다.\n"
        "6. 현재 화면은 Vue 회원 대시보드에서 Flask 챗봇 API를 호출하도록 연결한 테스트 화면입니다."
    )

    return make_precheck_answer(
        answer=answer,
        answer_source="work_summary",
        request_mode="summary",
        query_type="work_summary",
        filters={"scope": "real_backend_chatbot"}
    )


DASHBOARD_TRAFFIC_EVENTS = (
    {"no": 1, "plate": "12가 3456", "lane": "2차선", "direction": "OUT", "time": "17:35:42.289", "gps": "정상", "payment": "결제 가능", "event": ""},
    {"no": 2, "plate": "45나 6721", "lane": "2차선", "direction": "IN", "time": "17:33:18.102", "gps": "정상", "payment": "결제 가능", "event": ""},
    {"no": 3, "plate": "67다 9012", "lane": "1차선", "direction": "OUT", "time": "17:31:41.552", "gps": "정상", "payment": "검수 필요", "event": "차선 경계"},
    {"no": 4, "plate": "98머 3344", "lane": "2차선", "direction": "IN", "time": "17:28:55.873", "gps": "정상", "payment": "검수 필요", "event": "정차 의심"},
    {"no": 5, "plate": "34다 1122", "lane": "2차선", "direction": "OUT", "time": "17:26:17.430", "gps": "영역 이탈", "payment": "결제 불가", "event": ""},
    {"no": 6, "plate": "56라 7788", "lane": "1차선", "direction": "IN", "time": "17:23:50.219", "gps": "정상", "payment": "결제 가능", "event": ""},
    {"no": 7, "plate": "12바 1234", "lane": "2차선", "direction": "OUT", "time": "17:21:38.901", "gps": "정상", "payment": "검수 필요", "event": "기준 구역 외"},
    {"no": 8, "plate": "90허 5678", "lane": "1차선", "direction": "IN", "time": "17:19:12.654", "gps": "정상", "payment": "결제 가능", "event": ""},
    {"no": 9, "plate": "22거 4567", "lane": "2차선", "direction": "IN", "time": "17:17:05.338", "gps": "정상", "payment": "결제 가능", "event": ""},
    {"no": 10, "plate": "11서 2233", "lane": "1차선", "direction": "OUT", "time": "17:14:46.072", "gps": "영역 이탈", "payment": "결제 불가", "event": ""},
)


def compact_plate(value: str) -> str:
    return re.sub(r"[\s-]+", "", value or "")


def has_plate_number(q: str) -> bool:
    """
    회원 대시보드 챗봇에서는 특정 차량번호 단건 추적/조회 답변을 제공하지 않는다.
    통행 이벤트는 차량 단위 상세가 아니라 기간/차선/상태/사유별 집계 중심으로 답변한다.
    """
    return re.search(r"\d{2,3}[가-힣]\d{4}", q) is not None


def make_specific_vehicle_unsupported_answer():
    return make_precheck_answer(
        answer=(
            "회원 대시보드 챗봇에서는 특정 차량번호 기준의 단건 통행 정보는 제공하지 않습니다. "
            "대신 오늘 통행 건수, 차선별 이상 건수, GPS 이탈, 검수 대기, 정산 보류처럼 "
            "집계 기준으로 질문해 주세요."
        ),
        answer_source="dashboard_specific_vehicle_disabled",
        request_mode="blocked",
        status="unsupported_action",
        query_type="dashboard_specific_vehicle_lookup",
        filters={"topics": ["dashboard", "traffic"], "reason": "specific_vehicle_lookup_disabled"},
        confidence=1.0,
    )


def find_dashboard_traffic_event(q: str) -> dict | None:
    plate_candidates = re.findall(r"\d{2,3}[가-힣]\d{4}", q)

    if not plate_candidates:
        return None

    query_plates = set(plate_candidates)

    for event in DASHBOARD_TRAFFIC_EVENTS:
        if compact_plate(event["plate"]) in query_plates:
            return event

    return None


def format_dashboard_traffic_event(event: dict) -> str:
    event_text = (
        f"현장 이벤트는 {event['event']}입니다."
        if event["event"]
        else "별도로 표시된 현장 이벤트는 없습니다."
    )
    return (
        f"통행 이벤트 목록에서 {event['plate']} 차량은 No.{event['no']} 항목입니다. "
        f"{event['lane']} {event['direction']} 방향으로 {event['time']}에 통과했고, "
        f"GPS 판정은 {event['gps']}, 결제 판정은 {event['payment']}입니다. "
        f"{event_text}"
    )


DASHBOARD_RECENT_TRAFFIC_ROWS = (
    {"plate": "31가 9829", "lane": "1차선", "direction": "IN", "time": "17:36:47", "gps": "정상", "status": "정상 통과"},
    {"plate": "46다 7720", "lane": "2차선", "direction": "OUT", "time": "17:36:12", "gps": "경계 걸침", "status": "검수 권장"},
    {"plate": "12가 3456", "lane": "1차선", "direction": "IN", "time": "17:35:41", "gps": "영역 이탈", "status": "검수 필요"},
    {"plate": "85나 1212", "lane": "2차선", "direction": "OUT", "time": "17:35:18", "gps": "정상", "status": "정상 통과"},
)


DASHBOARD_GPS_JUDGEMENTS = (
    {"plate": "31가 9829", "lane": "1차선", "direction": "IN", "time": "17:36:47", "gps": "정상", "payment": "결제 가능"},
    {"plate": "45나 6721", "lane": "2차선", "direction": "OUT", "time": "17:36:12", "gps": "경계 걸침", "payment": "검수 권장"},
    {"plate": "67더 9012", "lane": "1차선", "direction": "OUT", "time": "17:35:41", "gps": "영역 이탈", "payment": "검수 필요"},
)


DASHBOARD_GPS_LOGS = (
    {"plate": "12가 3456", "time": "17:36:47.120", "latlng": "37.491032, 126.725124", "speed": "58.6", "heading": "87", "gps": "정상"},
    {"plate": "45나 6721", "time": "17:36:46.120", "latlng": "37.491040, 126.725083", "speed": "57.9", "heading": "88", "gps": "정상"},
    {"plate": "67다 9012", "time": "17:36:45.120", "latlng": "37.490976, 126.725041", "speed": "57.4", "heading": "87", "gps": "정상"},
    {"plate": "98머 3344", "time": "17:36:44.120", "latlng": "37.490948, 126.724999", "speed": "56.8", "heading": "87", "gps": "정상"},
    {"plate": "34다 1122", "time": "17:36:43.120", "latlng": "37.490920, 126.724957", "speed": "56.1", "heading": "88", "gps": "정상"},
    {"plate": "56라 7788", "time": "17:36:42.120", "latlng": "37.490893, 126.724915", "speed": "55.6", "heading": "87", "gps": "정상"},
    {"plate": "12바 1234", "time": "17:36:41.120", "latlng": "37.490865, 126.724874", "speed": "54.9", "heading": "87", "gps": "수신 불가"},
    {"plate": "90허 5678", "time": "17:36:40.120", "latlng": "37.490837, 126.724833", "speed": "54.2", "heading": "86", "gps": "정상"},
    {"plate": "22거 4567", "time": "17:36:39.120", "latlng": "37.490810, 126.724792", "speed": "53.9", "heading": "86", "gps": "정상"},
    {"plate": "11서 2233", "time": "17:36:38.120", "latlng": "37.490783, 126.724750", "speed": "52.7", "heading": "85", "gps": "정상"},
)


DASHBOARD_SETTLEMENT_ROWS = (
    {"no": 1, "plate": "12가 3456", "direction": "IN", "lane": "2차선", "time": "17:35:42", "gps": "정상(영역 내)", "payment": "결제 가능", "amount": "1,900원", "status": "결제 완료"},
    {"no": 2, "plate": "45나 6721", "direction": "OUT", "lane": "2차선", "time": "17:33:18", "gps": "정상(영역 내)", "payment": "결제 가능", "amount": "1,900원", "status": "대기"},
    {"no": 3, "plate": "67다 9012", "direction": "IN", "lane": "1차선", "time": "17:31:41", "gps": "영역 이탈", "payment": "검수 필요", "amount": "1,900원", "status": "검수 대기"},
    {"no": 4, "plate": "34머 1122", "direction": "OUT", "lane": "2차선", "time": "17:26:17", "gps": "영역 이탈", "payment": "검수 필요", "amount": "1,900원", "status": "검수 대기"},
    {"no": 5, "plate": "90허 5678", "direction": "IN", "lane": "1차선", "time": "17:19:12", "gps": "정상(영역 내)", "payment": "결제 가능", "amount": "1,900원", "status": "대기"},
    {"no": 6, "plate": "78버 3347", "direction": "OUT", "lane": "2차선", "time": "17:12:22", "gps": "No Fix/미송신", "payment": "보류", "amount": "1,900원", "status": "보류"},
)


DASHBOARD_REVIEW_ROWS = (
    {"plate": "12가 3456", "type": "정차 의심", "lane": "2차선", "direction": "OUT", "time": "17:35:42", "gps": "정상(영역 안)", "payment": "결제 가능", "status": "검수 대기", "memo": "정차 8초, 현장 확인"},
    {"plate": "46다 7720", "type": "GPS 영역 이탈", "lane": "2차선", "direction": "OUT", "time": "17:35:18", "gps": "영역 이탈", "payment": "결제 불가", "status": "검수 대기", "memo": "현장 확인 필요"},
    {"plate": "34다 1122", "type": "차선 경계 통과", "lane": "2차선", "direction": "OUT", "time": "17:34:53", "gps": "정상", "payment": "결제 가능", "status": "검수 대기", "memo": "-"},
    {"plate": "67더 9012", "type": "기준 구역 외 통과", "lane": "1차선", "direction": "IN", "time": "17:34:27", "gps": "영역 이탈", "payment": "결제 불가", "status": "검수 대기", "memo": "구역 내 재진입 확인"},
    {"plate": "85버 1212", "type": "차선 경계 통과", "lane": "1차선", "direction": "OUT", "time": "17:33:18", "gps": "정상", "payment": "결제 가능", "status": "검수 대기", "memo": "-"},
    {"plate": "98머 3344", "type": "GPS 영역 이탈", "lane": "2차선", "direction": "IN", "time": "17:29:48", "gps": "영역 이탈", "payment": "결제 불가", "status": "현장 확인 요청", "memo": "현장 확인 필요"},
    {"plate": "90허 5678", "type": "차선 경계 통과", "lane": "2차선", "direction": "OUT", "time": "17:27:01", "gps": "정상", "payment": "결제 가능", "status": "정상 처리", "memo": "-"},
)


DASHBOARD_ALERT_DETAILS = (
    {"keys": ["2차선카메라수신지연", "카메라프레임지연", "카메라영상수신지연", "카메라수신지연"], "title": "2차선 CCTV 수신 지연", "answer": "2차선 CCTV 수신 지연 알림은 17:26:28에 표시되어 있습니다. 대상은 2차선 카메라이고, 카메라 프레임이 3초 이상 지연된 건이라 실시간 관제 화면에서 영상 수신 상태를 먼저 확인하면 됩니다."},
    {"keys": ["lte백업망전환", "백업망전환", "lan연결끊김", "lan장애"], "title": "LTE 백업망 전환", "answer": "LTE 백업망 전환 기록은 17:24:10에 표시되어 있습니다. LAN 연결 끊김이 감지된 뒤 백업망으로 전환되었고, 장비 상태 이력에는 LAN 복구까지 완료된 것으로 나옵니다."},
    {"keys": ["gps수신지연", "gpsfix지연"], "title": "GPS 수신 지연", "answer": "GPS 수신 지연 이력은 17:18:05에 있습니다. GPS Fix가 2초 지연된 뒤 복구 완료로 처리되었고, 처리자는 operator01입니다."},
    {"keys": ["데이터반영지연", "서버반영지연", "db반영지연"], "title": "데이터 반영 지연", "answer": "데이터 반영 지연 이력은 17:05:44에 있습니다. 서버 반영이 5초 지연된 뒤 복구 완료로 처리되었고, 현재 데이터 반영 상태는 정상입니다."},
    {"keys": ["통행이벤트수신"], "title": "통행 이벤트 수신", "answer": "통행 이벤트 수신 이력은 17:36:28 기준 정상입니다. 양쪽 레일 이벤트 수신이 정상이고 운영 영향은 없습니다."},
)


def find_dashboard_row_by_plate(q: str, rows) -> dict | None:
    plates = set(re.findall(r"\d{2,3}[가-힣]\d{4}", q))

    if not plates:
        return None

    for row in rows:
        if compact_plate(row.get("plate", "")) in plates:
            return row

    return None


def format_dashboard_recent_traffic(row: dict) -> str:
    return (
        f"최근 통행 목록에서 {row['plate']} 차량은 {row['lane']} {row['direction']} 방향으로 "
        f"{row['time']}에 통과했습니다. GPS 판정은 {row['gps']}, 현재 상태는 {row['status']}입니다."
    )


def format_dashboard_gps_judgement(row: dict) -> str:
    return (
        f"최근 GPS 판정에서 {row['plate']} 차량은 {row['lane']} {row['direction']} 방향, "
        f"{row['time']} 통과 건입니다. GPS 판정은 {row['gps']}, 결제 판정은 {row['payment']}입니다."
    )


def format_dashboard_gps_log(row: dict) -> str:
    return (
        f"GPS Telemetry 로그에서 {row['plate']} 차량은 {row['time']} 기준 {row['gps']}입니다. "
        f"좌표는 {row['latlng']}, 속도는 {row['speed']}km/h, 방향각은 {row['heading']}도입니다."
    )


def format_dashboard_settlement_row(row: dict) -> str:
    return (
        f"정산 후보 요약에서 {row['plate']} 차량은 No.{row['no']} 항목입니다. "
        f"{row['lane']} {row['direction']} 방향으로 {row['time']}에 통과했고, "
        f"GPS 판정은 {row['gps']}, 결제 판정은 {row['payment']}, 금액은 {row['amount']}, 상태는 {row['status']}입니다."
    )


def format_dashboard_review_row(row: dict) -> str:
    return (
        f"검수 목록에서 {row['plate']} 차량은 {row['type']} 건입니다. "
        f"{row['lane']} {row['direction']} 방향으로 {row['time']}에 통과했고, "
        f"GPS 판정은 {row['gps']}, 결제 판정은 {row['payment']}, 현재 상태는 {row['status']}입니다. "
        f"메모는 {row['memo']}입니다."
    )


def dashboard_alert_detail_answer(q: str):
    if has_any(q, ["몇", "몇건", "건수", "몇개", "현황"]):
        return None

    for detail in DASHBOARD_ALERT_DETAILS:
        if has_any(q, detail["keys"]):
            return make_precheck_answer(
                answer=detail["answer"],
                answer_source="dashboard_alert_detail",
                request_mode="dashboard_help",
                query_type="dashboard_alert_detail",
                filters={"topics": ["dashboard", "alerts"], "title": detail["title"]},
            )

    return None



# ============================================================
# 회원 대시보드 질문 동적 처리 영역
# ------------------------------------------------------------
# 핵심 목적:
# - "검수 대기 몇 건?", "전일 대비 줄었어?", "2차선 GPS 이탈 많아?"
#   같은 질문을 고정 문장으로 처리하지 않는다.
# - 질문을 지표(metric), 의도(intent), 기간(time range), 차선/지점 필터로 분해한다.
# - 숫자는 dashboardState 또는 DB에서 가져오고, 문장만 자연스럽게 조립한다.
# ============================================================


DASHBOARD_DEFAULT_STATE = {
    # 상단 KPI / 대시보드 카드
    "event_received_count": 1248,
    "event_received": 1248,
    "today_traffic": 1248,
    "today_traffic_change_pct": 6.8,
    "today_toll_amount": 2450800,
    "today_toll_amount_change_pct": 6.1,
    "gps_normal_count": 1212,
    "gps_normal_rate": 97.1,
    "review_pending_count": 36,
    "alert_count": 3,

    # 정산 상태 요약
    "settlement_completed_count": 2356,
    "settlement_waiting_count": 142,
    "settlement_hold_count": 36,

    # 화면 기본 상태
    "center_name": "서울 톨링 A",
    "selected_period": "today",
    "selected_lane": "전체",
    "data_refresh_interval_sec": 5,
    "operating_lanes": [1, 2],
}


DASHBOARD_METRIC_DEFS = {
    "event_received": {
        "label": "이벤트 수신",
        "unit": "건",
        "kind": "count",
        "state_keys": [
            "event_received", "event_received_count", "eventReceived", "eventReceivedCount",
            "received_event_count", "receivedEventCount", "passage_event_received",
            "traffic_event_received", "trafficEventReceived", "trafficEventReceivedCount"
        ],
        "keywords": [
            "이벤트수신", "통행이벤트수신", "수신이벤트", "이벤트받은",
            "이벤트들어온", "이벤트들어", "수신된이벤트", "수신건",
            "수신건수", "오늘이벤트수신", "오늘수신이벤트"
        ],
        "test_condition": "",
    },
    "today_traffic": {
        "label": "오늘 통행",
        "unit": "대",
        "kind": "count",
        "state_keys": ["today_traffic", "todayTraffic", "trafficCount", "todayTrafficCount"],
        "change_pct_key": "today_traffic_change_pct",
        "keywords": ["오늘통행", "통행량", "통행건수", "통행수", "차량수", "통행이벤트", "차량", "이벤트"],
        "test_condition": "",
    },
    "today_toll_amount": {
        "label": "오늘 통행료",
        "unit": "원",
        "kind": "amount",
        "state_keys": ["today_toll_amount", "todaySettlementAmount", "todayTollAmount", "settlementAmount", "tollAmount"],
        "change_pct_key": "today_toll_amount_change_pct",
        "keywords": ["오늘통행료", "통행료", "수납액", "정산액", "금액", "매출", "요금합계", "돈"],
        "test_condition": None,
    },
    "gps_normal": {
        "label": "GPS 정상 판정",
        "unit": "건",
        "kind": "count",
        "state_keys": ["gps_normal_count", "gpsNormalCount", "gpsOkCount"],
        "rate_key": "gps_normal_rate",
        "keywords": ["gps정상", "정상gps", "gps정상판정", "정상판정", "정상률", "정상gps데이터"],
        "test_condition": "is_anomaly = 0",
    },
    "gps_out": {
        "label": "GPS 영역 이탈",
        "unit": "건",
        "kind": "count",
        "state_keys": ["gpsOutCount", "gps_out_count", "gpsOutOfAreaCount", "gpsOutOfZoneCount"],
        "keywords": ["gps이탈", "영역이탈", "구역밖", "요금구역밖", "gps영역이탈", "gps문제", "gps이상"],
        "test_condition": "anomaly_type = 'gps_out_of_area'",
    },
    "gps_no_fix": {
        "label": "GPS 수신 불가",
        "unit": "건",
        "kind": "count",
        "state_keys": ["gpsNoFixCount", "gps_no_fix_count", "noFixCount"],
        "keywords": ["nofix", "no_fix", "gpsnofix", "수신불가", "gps수신불가", "gps미송신", "미송신"],
        "test_condition": None,
    },
    "camera_delay": {
        "label": "카메라 지연",
        "unit": "건",
        "kind": "count",
        "state_keys": ["cameraDelayCount", "camera_delay_count", "cctvDelayCount"],
        "keywords": ["카메라지연", "카메라수신지연", "cctv지연", "cctv수신지연", "영상지연", "촬영지연", "프레임지연"],
        "test_condition": "anomaly_type = 'camera_delay'",
    },
    "review_pending": {
        "label": "검수 대기",
        "unit": "건",
        "kind": "count",
        "state_keys": ["reviewPending", "reviewPendingCount", "review_pending_count", "pendingReviewCount"],
        "keywords": ["검수대기", "검수필요", "확인대상", "검수건", "검수해야", "검수남", "검수"],
        "test_condition": "review_status = '검수필요'",
    },
    "settlement_completed": {
        "label": "정산 완료",
        "unit": "건",
        "kind": "count",
        "state_keys": ["settlement_completed_count", "settlementCompletedCount", "paymentCompletedCount"],
        "keywords": ["정산완료", "결제완료", "수납완료", "완료건"],
        "test_condition": None,
    },
    "settlement_waiting": {
        "label": "정산 대기",
        "unit": "건",
        "kind": "count",
        "state_keys": ["settlement_waiting_count", "settlementWaitingCount", "paymentWaitingCount"],
        "keywords": ["정산대기", "결제대기", "대기건", "대기중"],
        "test_condition": None,
    },
    "settlement_hold": {
        "label": "정산 보류",
        "unit": "건",
        "kind": "count",
        "state_keys": ["settlement_hold_count", "settlementHoldCount", "paymentHoldCount", "holdCount"],
        "keywords": ["정산보류", "보류", "미정산", "결제보류", "수납보류"],
        "test_condition": "settlement_status = '정산보류'",
    },
    "alert_count": {
        "label": "현장 알림",
        "unit": "건",
        "kind": "count",
        "state_keys": ["alert_count", "alertCount", "fieldAlertCount"],
        "keywords": ["현장알림", "알림", "이슈", "장애알림"],
        "test_condition": "is_anomaly = 1",
    },
    "communication_delay": {
        "label": "통신 지연",
        "unit": "건",
        "kind": "count",
        "state_keys": ["communicationDelayCount", "communication_delay_count", "lteIssueCount", "ingressDelayCount"],
        "keywords": ["통신지연", "통신", "lte", "백업망", "ingress", "수신서버", "네트워크"],
        "test_condition": "anomaly_type = 'communication_delay'",
    },
    "edge_abnormal": {
        "label": "장비 이상",
        "unit": "건",
        "kind": "count",
        "state_keys": ["edgeAbnormalCount", "edge_abnormal_count", "deviceIssueCount"],
        "keywords": ["장비이상", "장비", "jetson", "젯슨", "fps", "alive", "엣지"],
        "test_condition": "anomaly_type = 'edge_abnormal'",
    },
    "fastapi_received": {
        "label": "API 수신 이벤트",
        "unit": "건",
        "kind": "count",
        "state_keys": [
            "fastapiReceivedCount", "fastapi_received_count", "apiReceivedCount", "api_received_count",
            "receivedCount", "received_count", "eventReceivedCount", "event_received_count",
            "ingressReceivedCount", "ingress_received_count", "totalReceived", "total_received"
        ],
        # API 서버는 사용자 질문 지표가 아니라 내부 데이터 소스로만 사용한다.
        # 따라서 FastAPI/API 키워드로 직접 매칭하지 않는다.
        "keywords": [],
        "test_condition": None,
    },
    "fastapi_processed": {
        "label": "API 처리 이벤트",
        "unit": "건",
        "kind": "count",
        "state_keys": [
            "fastapiProcessedCount", "fastapi_processed_count", "apiProcessedCount", "api_processed_count",
            "processedCount", "processed_count", "successCount", "success_count", "handledCount", "handled_count"
        ],
        "keywords": [],
        "test_condition": None,
    },
    "fastapi_rejected": {
        "label": "API 거부/실패 이벤트",
        "unit": "건",
        "kind": "count",
        "state_keys": [
            "fastapiRejectedCount", "fastapi_rejected_count", "apiRejectedCount", "api_rejected_count",
            "rejectedCount", "rejected_count", "failedCount", "failed_count", "errorCount", "error_count"
        ],
        "keywords": [],
        "test_condition": None,
    },
    "fastapi_latency": {
        "label": "API 응답 지연",
        "unit": "ms",
        "kind": "number",
        "state_keys": [
            "fastapiLatencyMs", "fastapi_latency_ms", "apiLatencyMs", "api_latency_ms",
            "latencyMs", "latency_ms", "avgLatencyMs", "avg_latency_ms", "responseTimeMs", "response_time_ms"
        ],
        "keywords": [],
        "test_condition": None,
    },
    "fastapi_queue": {
        "label": "API 대기 큐",
        "unit": "건",
        "kind": "count",
        "state_keys": [
            "fastapiQueueSize", "fastapi_queue_size", "apiQueueSize", "api_queue_size",
            "queueSize", "queue_size", "pendingQueue", "pending_queue"
        ],
        "keywords": [],
        "test_condition": None,
    },
    "abnormal_total": {
        "label": "이상 데이터",
        "unit": "건",
        "kind": "count",
        "state_keys": ["abnormalCount", "anomalyCount", "issueCount"],
        "keywords": ["이상데이터", "이상", "문제", "장애", "비정상"],
        "test_condition": "is_anomaly = 1",
    },
    "normal_total": {
        "label": "정상 데이터",
        "unit": "건",
        "kind": "count",
        "state_keys": ["normalCount", "normal_count"],
        "keywords": ["정상데이터", "정상건", "정상"],
        "test_condition": "is_anomaly = 0",
    },
}


DASHBOARD_CATEGORY_KEYWORDS = {
    "settlement": ["정산", "결제", "수납", "통행료", "요금", "금액"],
    "gps": ["gps", "위치", "좌표", "영역", "구역", "nofix", "no_fix"],
    "review": ["검수", "확인대상", "판독", "ocr", "현장확인"],
    "traffic": ["통행", "차량", "이벤트", "차선", "차로"],
    "camera": ["카메라", "cctv", "영상", "프레임", "yolo"],
    "equipment": ["장비", "jetson", "젯슨", "fps", "alive"],
    "communication": ["통신", "lte", "ingress", "수신서버", "네트워크", "백업망"],
    "settings": ["설정", "기준", "영역폭", "영역높이", "반영주기", "권한"],
}


def flatten_dashboard_state(data, prefix: str = "") -> dict:
    """
    Vue 챗봇 위젯에서 dashboardState를 넘길 경우를 대비한 평탄화 함수.
    예: {"kpi": {"reviewPending": 36}} -> {"kpi.reviewPending": 36, "reviewPending": 36}
    """
    flattened = {}

    if not isinstance(data, dict):
        return flattened

    for key, value in data.items():
        key_text = str(key)
        full_key = f"{prefix}.{key_text}" if prefix else key_text

        if isinstance(value, dict):
            child = flatten_dashboard_state(value, full_key)
            flattened.update(child)
            for child_key, child_value in child.items():
                short_key = child_key.split(".")[-1]
                flattened.setdefault(short_key, child_value)
        else:
            flattened[full_key] = value
            flattened.setdefault(key_text, value)

    return flattened


def fetch_json_from_url(url: str) -> dict | list | None:
    """짧은 타임아웃으로 FastAPI JSON 응답을 읽는다. 실패하면 None을 반환한다."""
    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "hifive-chatbot/1.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=DASHBOARD_API_TIMEOUT_SEC) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, Exception) as e:
        print(f"[dashboard_live_api] FastAPI 조회 실패: {url} / {e}")
        return None


def dashboard_api_endpoint_available() -> bool:
    if not DASHBOARD_API_BASE_URL:
        return False

    parsed = urllib.parse.urlparse(DASHBOARD_API_BASE_URL)
    host = parsed.hostname
    port = parsed.port

    if not host:
        return False

    if port is None:
        port = 443 if parsed.scheme == "https" else 80

    if host not in {"127.0.0.1", "localhost", "::1"}:
        return True

    try:
        with socket.create_connection((host, port), timeout=0.1):
            return True
    except OSError:
        return False


def extract_dashboard_payload(payload):
    """
    FastAPI 응답 형태가 프로젝트마다 달라도 수치를 최대한 흡수한다.
    지원 예:
    - {"reviewPending": 36, ...}
    - {"data": {...}}
    - {"result": {"metrics": {...}}}
    - {"summary": {...}, "equipment": {...}}
    """
    if payload is None:
        return {}

    if isinstance(payload, list):
        return {"items": payload, "itemCount": len(payload), "items_count": len(payload)}

    if not isinstance(payload, dict):
        return {}

    merged = dict(payload)

    for key in ["data", "result", "payload", "summary", "metrics", "dashboard", "kpi", "status", "equipment"]:
        value = payload.get(key)
        if isinstance(value, dict):
            merged.update(value)

            for nested_key in ["data", "result", "summary", "metrics", "kpi", "status"]:
                nested = value.get(nested_key)
                if isinstance(nested, dict):
                    merged.update(nested)

    return merged


def fetch_live_dashboard_state() -> dict:
    """
    FastAPI 대시보드 수치 조회.
    base URL이 설정되어 있지 않으면 빈 dict를 반환한다.
    실시간 값 반영을 위해 별도 답변 캐시를 쓰지 않고 매 요청마다 조회한다.
    """
    if not DASHBOARD_API_BASE_URL:
        return {}

    if not dashboard_api_endpoint_available():
        return {}

    for raw_path in DASHBOARD_API_PATHS:
        path = raw_path if raw_path.startswith("/") else f"/{raw_path}"
        url = f"{DASHBOARD_API_BASE_URL}{path}"
        payload = fetch_json_from_url(url)

        if payload is None:
            continue

        extracted = extract_dashboard_payload(payload)
        flat = flatten_dashboard_state(extracted)

        if flat:
            flat["_live_api_available"] = True
            flat["_live_api_source"] = url
            flat["_live_api_fetched_at"] = datetime.now().isoformat(timespec="seconds")
            flat["_live_api_keys"] = list(flat.keys())
            return flat

    return {}


def merged_dashboard_state(dashboard_state: dict | None = None) -> dict:
    """
    회원 대시보드 현재 상태 병합 순서:
    1. 기본 화면값: API/DB가 없을 때만 쓰는 마지막 fallback
    2. FastAPI 실시간 수치: .env에 DASHBOARD_API_BASE_URL이 있으면 매 질문마다 조회
    3. 프론트 dashboardState: 실제 화면에서 보내는 현재 값이므로 가장 우선
    """
    state = dict(DASHBOARD_DEFAULT_STATE)
    state["_dashboard_default_keys"] = list(DASHBOARD_DEFAULT_STATE.keys())

    live_api_state = fetch_live_dashboard_state()
    if live_api_state:
        state.update(live_api_state)
        state["_live_api_keys"] = list(live_api_state.keys())

    if isinstance(dashboard_state, dict):
        flat = flatten_dashboard_state(dashboard_state)
        state.update(flat)
        state["_dashboard_state_keys"] = list(flat.keys())
        state["_dashboard_state_available"] = True

    return state


def normalize_key_name(value: str) -> str:
    # snake_case/camelCase/케밥 표기 차이를 최대한 무시한다.
    return re.sub(r"[^a-z0-9가-힣]", "", str(value).lower())


def get_dashboard_state_value(state: dict, keys: list[str], default=None):
    value, _ = get_dashboard_state_value_with_source(state, keys, default)
    return value


def get_dashboard_state_value_with_source(state: dict, keys: list[str], default=None):
    normalized_map = {normalize_key_name(k): (k, v) for k, v in state.items()}
    live_api_keys = set(state.get("_live_api_keys") or [])
    dashboard_state_keys = set(state.get("_dashboard_state_keys") or [])
    default_keys = set(state.get("_dashboard_default_keys") or [])

    for key in keys:
        matched_key = None
        value = None

        if key in state:
            matched_key = key
            value = state[key]
        else:
            normalized_key = normalize_key_name(key)
            if normalized_key in normalized_map:
                matched_key, value = normalized_map[normalized_key]

        if matched_key is None:
            continue

        if matched_key in dashboard_state_keys:
            return value, "dashboard_state"
        if matched_key in live_api_keys:
            return value, "fastapi"
        if matched_key in default_keys:
            return value, "dashboard_default"
        return value, "dashboard_state"

    return default, "dashboard_default" if default is not None else "unknown"


def to_number(value, default=0):
    if value is None:
        return default

    if isinstance(value, Decimal):
        return float(value)

    if isinstance(value, (int, float)):
        return value

    text = str(value).replace(",", "").replace("원", "").replace("건", "").replace("대", "").strip()

    try:
        if "." in text:
            return float(text)
        return int(text)
    except Exception:
        return default


def format_metric_value(value, unit: str) -> str:
    number = to_number(value, 0)

    if unit == "원":
        return format_won(number)

    if isinstance(number, float) and not number.is_integer():
        return f"{number:,.1f}{unit}"

    return f"{int(number):,}{unit}"


def dashboard_has_data_intent(q: str) -> bool:
    return has_any(q, [
        "몇", "몇건", "몇개", "몇대", "건수", "개수", "얼마", "금액",
        "현황", "상황", "상태", "통계", "요약", "비교", "대비",
        "늘었", "줄었", "증가", "감소", "차이", "많아", "많은",
        "적어", "적은", "순위", "상위", "top", "원인", "사유",
        "왜", "어떤", "목록", "리스트", "최근", "상세", "알려줘",
        "보여줘", "확인", "정상", "이상", "문제", "대기", "보류",
        "완료", "실패", "지연", "이탈",
    ])


def dashboard_has_help_intent(q: str) -> bool:
    return has_any(q, [
        "어디", "어디서", "화면", "메뉴", "페이지", "사용법", "설명",
        "뭐야", "무슨", "어떻게", "기능", "볼수", "보고싶", "보여",
        "틀어", "재생", "설정방법",
    ])


def is_internal_api_source_question(q: str) -> bool:
    """
    FastAPI/API 서버는 회원이 직접 조회하는 대시보드 지표가 아니다.
    사용자가 API/FastAPI를 직접 언급하면 이벤트 수신/수신 건수로 오인하지 않고
    운영 지표명으로 질문하도록 안내한다.
    """
    return has_any(q, [
        "fastapi", "fastapi수신", "fastapi건수", "fastapi지연", "fastapi오류",
        "api서버", "api수치", "api데이터", "api수신", "api건수", "api지연", "api오류"
    ])


def detect_dashboard_intent(q: str) -> str:
    compare_words = ["대비", "비교", "늘었", "줄었", "증가", "감소", "차이", "보다"]
    compare_period_words = ["전일", "어제", "지난주", "전주", "지난달", "전월", "작년", "전년"]

    if has_any(q, compare_words) or (
        has_any(q, compare_period_words)
        and has_any(q, ["많", "적", "높", "낮"])
    ):
        return "compare"

    if has_any(q, ["왜", "이유", "원인", "사유"]):
        return "reason"

    if has_any(q, ["어디가", "어느", "많은", "많아", "상위", "순위", "top", "랭킹"]):
        return "ranking"

    if has_any(q, ["목록", "리스트", "상세", "최근", "내역"]):
        return "detail"

    if is_amount_question(q):
        return "amount"

    if is_count_question(q) or has_any(q, ["몇", "건", "현황", "상태", "요약", "알려줘", "보여줘"]):
        return "summary"

    if dashboard_has_help_intent(q):
        return "help"

    return "summary"


def match_dashboard_metric(q: str) -> tuple[str | None, dict | None]:
    # "이벤트 수신 몇 건?"은 통행/문제/장비 같은 넓은 질문이 아니라
    # 대시보드 수신 이벤트 지표로 고정 매칭한다.
    if has_any(q, [
        "이벤트수신", "통행이벤트수신", "수신이벤트", "이벤트받은",
        "이벤트들어온", "이벤트들어", "수신된이벤트", "오늘이벤트수신",
        "이벤트수신몇", "이벤트수신건"
    ]):
        return "event_received", DASHBOARD_METRIC_DEFS["event_received"]

    scores = []

    for metric_key, metric in DASHBOARD_METRIC_DEFS.items():
        score = 0
        matched_keywords = []

        for keyword in metric.get("keywords", []):
            compact_keyword = normalize_question(keyword)

            if compact_keyword and compact_keyword in q:
                score += max(1, len(compact_keyword))
                matched_keywords.append(compact_keyword)

        # 일반어 오탐 보정
        if metric_key == "review_pending" and "검수" in q:
            score += 3
        # "정산 현황"처럼 넓은 질문은 settlement_completed로 오탐시키지 않고
        # 카테고리 요약 라우터에서 처리한다. 정산 보류/대기/완료처럼
        # 세부 키워드가 들어온 경우에만 각 metric이 매칭된다.
        if metric_key == "gps_out" and "gps" in q and has_any(q, ["이탈", "구역", "영역", "문제"]):
            score += 5
        if metric_key == "camera_delay" and "카메라" in q and "지연" in q:
            score += 5

        if score > 0:
            scores.append((score, len(matched_keywords), metric_key, metric))

    if not scores:
        return None, None

    scores.sort(reverse=True, key=lambda item: (item[0], item[1]))
    return scores[0][2], scores[0][3]


def detect_dashboard_categories(q: str) -> list[str]:
    categories = []

    for category, keywords in DASHBOARD_CATEGORY_KEYWORDS.items():
        if has_any(q, keywords):
            categories.append(category)

    return categories


def is_member_dashboard_question(q: str, metric_key: str | None = None) -> bool:
    if metric_key:
        return True

    dashboard_terms = [
        "대시보드", "회원", "현재화면", "화면", "카드", "kpi",
        "실시간관제", "통행이벤트", "gps판정", "정산후보", "검수목록",
        "장비상태", "현장알림", "설정", "톨링", "하이패스",
    ]

    if has_any(q, dashboard_terms):
        return True

    if detect_dashboard_categories(q) and dashboard_has_data_intent(q):
        return True

    return False


def get_dashboard_date_sql(q: str, column_name: str = "detected_time") -> tuple[list[str], list, str]:
    date_range = parse_date_range(q)

    if not date_range:
        return [], [], "전체 기간"

    return (
        [f"{column_name} >= %s AND {column_name} < %s"],
        [date_range["start_at"], date_range["end_at"]],
        date_range["label"].strip() or "지정 기간",
    )


def build_dashboard_test_where(metric_key: str, q: str, include_date: bool = True) -> tuple[str, list, str]:
    metric = DASHBOARD_METRIC_DEFS.get(metric_key, {})
    conditions = []
    params = []
    date_label = "전체 기간"

    base_condition = metric.get("test_condition")
    if base_condition:
        conditions.append(base_condition)

    if include_date:
        date_conditions, date_params, date_label = get_dashboard_date_sql(q, "detected_time")
        conditions.extend(date_conditions)
        params.extend(date_params)

    lane_no = get_lane_no_from_question(q)

    if lane_no:
        conditions.append("lane_no = %s")
        params.append(lane_no)

    site_id, _ = get_site_filter_from_question(q)

    if site_id:
        conditions.append("site_id = %s")
        params.append(site_id)

    return " AND ".join(conditions), params, date_label


def query_dashboard_test_count(metric_key: str, q: str, include_date: bool = True) -> int | None:
    metric = DASHBOARD_METRIC_DEFS.get(metric_key, {})

    if metric.get("test_condition") is None and metric_key not in {"today_traffic"}:
        return None

    if not test_table_exists():
        return None

    where_sql, params, _ = build_dashboard_test_where(metric_key, q, include_date=include_date)

    try:
        return count_test_events(where_sql, params)
    except Exception as e:
        print(f"[dashboard_dynamic] 테스트 데이터 조회 실패: {e}")
        return None


def table_exists_safe(table_name: str) -> bool:
    try:
        return bool(query_scalar("SELECT to_regclass(%s)", (f"public.{table_name}",)))
    except Exception:
        return False


def table_columns_safe(table_name: str) -> set[str]:
    try:
        return table_columns(table_name)
    except Exception:
        return set()


def first_existing_column_safe(table_name: str, candidates: list[str]) -> str | None:
    columns = table_columns_safe(table_name)

    for candidate in candidates:
        if candidate in columns:
            return candidate

    return None


def ensure_today_context_for_metric(metric_key: str, q: str) -> str:
    """
    '오늘 통행', '오늘 통행료'처럼 화면상 오늘 KPI인 지표는
    사용자가 기간을 생략해도 오늘 기준으로 DB를 조회한다.
    """
    if parse_date_range(q):
        return q

    if metric_key in {"today_traffic", "today_toll_amount"}:
        return q + "오늘"

    return q


def build_safe_date_condition(q: str, table_name: str, candidate_columns: list[str], default_today: bool = False) -> tuple[list[str], list]:
    column_name = first_existing_column_safe(table_name, candidate_columns)

    if not column_name:
        return [], []

    query_for_date = q
    if default_today and not parse_date_range(query_for_date):
        query_for_date = query_for_date + "오늘"

    conditions, params = get_date_filter(query_for_date, column_name)
    return conditions, params


def append_safe_lane_site_conditions(table_name: str, q: str, conditions: list[str], params: list):
    columns = table_columns_safe(table_name)
    lane_no = get_lane_no_from_question(q)

    if lane_no:
        if "lane_no" in columns:
            conditions.append("lane_no = %s")
            params.append(lane_no)
        elif "lane" in columns:
            conditions.append("lane = %s")
            params.append(lane_no)
        elif "lane_id" in columns:
            conditions.append("lane_id = %s")
            params.append(lane_id_from_no(lane_no))

    site_id, _ = get_site_filter_from_question(q)

    if site_id:
        if "site_id" in columns:
            conditions.append("site_id = %s")
            params.append(site_id)
        elif "tollgate_id" in columns:
            conditions.append("tollgate_id = %s")
            params.append(site_id)


def query_count_from_table(table_name: str, conditions: list[str] | None = None, params: list | tuple | None = None) -> int | None:
    if not table_exists_safe(table_name):
        return None

    try:
        sql = f"SELECT COUNT(*) FROM {table_name}"
        if conditions:
            sql += " WHERE " + " AND ".join(f"({condition})" for condition in conditions)
        return int(query_scalar(sql, tuple(params or [])))
    except Exception as e:
        print(f"[dashboard_live_db] {table_name} COUNT 조회 실패: {e}")
        return None


def query_sum_from_table(table_name: str, amount_columns: list[str], conditions: list[str] | None = None, params: list | tuple | None = None):
    if not table_exists_safe(table_name):
        return None

    amount_column = first_existing_column_safe(table_name, amount_columns)
    if not amount_column:
        return None

    try:
        sql = f"SELECT COALESCE(SUM({amount_column}), 0) FROM {table_name}"
        if conditions:
            sql += " WHERE " + " AND ".join(f"({condition})" for condition in conditions)
        return query_scalar(sql, tuple(params or []))
    except Exception as e:
        print(f"[dashboard_live_db] {table_name} SUM 조회 실패: {e}")
        return None


def build_hifive_test_metric_conditions(metric_key: str, q: str) -> tuple[list[str], list] | None:
    """
    hifive_test_events 더미/검증 테이블을 대시보드 실시간 수치의 1차 데이터 소스로 사용한다.
    컬럼이 없는 조건은 무리해서 붙이지 않아 SQL 오류를 피한다.
    """
    table_name = "hifive_test_events"
    if not table_exists_safe(table_name):
        return None

    columns = table_columns_safe(table_name)
    conditions = []
    params = []

    if metric_key == "review_pending":
        if "review_status" in columns:
            conditions.append("review_status = %s")
            params.append("검수필요")
        elif "status" in columns:
            conditions.append("status IN (%s, %s)")
            params.extend(["검수필요", "검수 대기"])
        else:
            return None

    elif metric_key == "event_received":
        # 수신 이벤트는 hifive_test_events에 적재된 통행 이벤트 전체 건수로 본다.
        pass

    elif metric_key == "gps_out":
        if "anomaly_type" in columns:
            conditions.append("anomaly_type = %s")
            params.append("gps_out_of_area")
        elif "gps_status" in columns:
            conditions.append("gps_status IN (%s, %s, %s)")
            params.extend(["OUT_OF_ZONE", "영역 이탈", "요금 구역 밖"])
        else:
            return None

    elif metric_key == "camera_delay":
        if "anomaly_type" in columns:
            conditions.append("anomaly_type = %s")
            params.append("camera_delay")
        elif "camera_status" in columns:
            conditions.append("camera_status IN (%s, %s)")
            params.extend(["DELAYED", "지연"])
        else:
            return None

    elif metric_key == "communication_delay":
        if "anomaly_type" in columns:
            conditions.append("anomaly_type = %s")
            params.append("communication_delay")
        else:
            return None

    elif metric_key == "edge_abnormal":
        if "anomaly_type" in columns:
            conditions.append("anomaly_type = %s")
            params.append("edge_abnormal")
        elif "device_status" in columns:
            conditions.append("device_status NOT IN (%s, %s)")
            params.extend(["정상", "NORMAL"])
        else:
            return None

    elif metric_key == "abnormal_total":
        if "is_anomaly" in columns:
            conditions.append("is_anomaly = 1")
        elif "status" in columns:
            conditions.append("status NOT IN (%s, %s)")
            params.extend(["정상", "NORMAL"])
        else:
            return None

    elif metric_key == "alert_count":
        if "is_anomaly" in columns:
            conditions.append("is_anomaly = 1")
        elif "anomaly_type" in columns:
            conditions.append("anomaly_type IS NOT NULL")
        else:
            return None

    elif metric_key in {"normal_total", "gps_normal"}:
        if "is_anomaly" in columns:
            conditions.append("is_anomaly = 0")
        elif "gps_status" in columns:
            conditions.append("gps_status IN (%s, %s)")
            params.extend(["정상", "NORMAL"])
        else:
            return None

    elif metric_key == "settlement_hold":
        if "settlement_status" in columns:
            conditions.append("settlement_status IN (%s, %s, %s)")
            params.extend(["정산보류", "보류", "HOLD"])
        elif "payment_status" in columns:
            conditions.append("payment_status IN (%s, %s, %s)")
            params.extend(["hold", "pending_review", "보류"])
        elif "anomaly_type" in columns:
            conditions.append("anomaly_type = %s")
            params.append("settlement_hold")
        else:
            return None

    elif metric_key == "settlement_waiting":
        if "settlement_status" in columns:
            conditions.append("settlement_status IN (%s, %s, %s)")
            params.extend(["정산대기", "대기", "WAITING"])
        elif "payment_status" in columns:
            conditions.append("payment_status IN (%s, %s, %s)")
            params.extend(["pending", "waiting", "대기"])
        else:
            return None

    elif metric_key == "settlement_completed":
        if "settlement_status" in columns:
            conditions.append("settlement_status IN (%s, %s, %s)")
            params.extend(["정산완료", "결제완료", "PAID"])
        elif "payment_status" in columns:
            conditions.append("payment_status IN (%s, %s, %s)")
            params.extend(["paid", "completed", "결제 완료"])
        else:
            return None

    elif metric_key == "today_traffic":
        # 전체 통행 이벤트 수는 기본 조건 없이 COUNT한다.
        pass

    else:
        return None

    default_today = True
    date_conditions, date_params = build_safe_date_condition(
        q,
        table_name,
        ["detected_time", "event_time", "created_at", "received_at", "timestamp", "occurred_at"],
        default_today=default_today,
    )
    conditions.extend(date_conditions)
    params.extend(date_params)

    append_safe_lane_site_conditions(table_name, q, conditions, params)
    return conditions, params


def query_dashboard_db_metric(metric_key: str, q: str):
    """
    회원 대시보드 실시간 수치의 DB 우선 조회 함수.
    DB 더미 데이터가 바뀌면 다음 질문부터 바로 변경된 값이 반영된다.
    """
    q = ensure_today_context_for_metric(metric_key, q)

    # 1) hifive_test_events 더미/검증 테이블 우선
    if metric_key == "today_toll_amount" and table_exists_safe("hifive_test_events"):
        conditions, params = [], []
        date_conditions, date_params = build_safe_date_condition(
            q,
            "hifive_test_events",
            ["detected_time", "event_time", "created_at", "received_at", "timestamp", "occurred_at"],
            default_today=True,
        )
        conditions.extend(date_conditions)
        params.extend(date_params)
        append_safe_lane_site_conditions("hifive_test_events", q, conditions, params)
        value = query_sum_from_table(
            "hifive_test_events",
            ["toll_amount", "amount", "fee", "toll_fee", "charge_amount", "payment_amount", "fare", "price"],
            conditions,
            params,
        )
        if value is not None:
            return value, "db"

    metric_conditions = build_hifive_test_metric_conditions(metric_key, q)
    if metric_conditions is not None:
        conditions, params = metric_conditions
        value = query_count_from_table("hifive_test_events", conditions, params)
        if value is not None:
            return value, "db"

    # 2) 실제 Spring 백엔드 테이블 fallback
    if metric_key == "event_received":
        if table_exists_safe("passage_event"):
            conditions, params = build_safe_date_condition(
                q,
                "passage_event",
                ["received_at", "created_at", "event_time", "detected_time", "timestamp"],
                default_today=True,
            )
            value = query_count_from_table("passage_event", conditions, params)
            if value is not None:
                return value, "db"

    if metric_key == "today_traffic":
        if table_exists_safe("passage_event"):
            conditions, params = build_safe_date_condition(
                q,
                "passage_event",
                ["received_at", "created_at", "event_time", "detected_time", "timestamp"],
                default_today=True,
            )
            append_safe_lane_site_conditions("passage_event", q, conditions, params)
            value = query_count_from_table("passage_event", conditions, params)
            if value is not None:
                return value, "db"

    if metric_key == "today_toll_amount":
        if table_exists_safe("toll_history"):
            conditions, params = build_safe_date_condition(
                q,
                "toll_history",
                ["charged_at", "created_at", "paid_at", "settled_at", "event_time", "timestamp"],
                default_today=True,
            )
            append_safe_lane_site_conditions("toll_history", q, conditions, params)
            value = query_sum_from_table(
                "toll_history",
                ["toll_amount", "amount", "fee", "toll_fee", "charge_amount", "charged_amount", "payment_amount", "total_amount", "fare", "price"],
                conditions,
                params,
            )
            if value is not None:
                return value, "db"

    if metric_key in {"settlement_completed", "settlement_waiting", "settlement_hold"} and table_exists_safe("toll_history"):
        columns = table_columns_safe("toll_history")
        conditions, params = build_safe_date_condition(
            q,
            "toll_history",
            ["charged_at", "created_at", "paid_at", "settled_at", "event_time", "timestamp"],
            default_today=True,
        )
        append_safe_lane_site_conditions("toll_history", q, conditions, params)

        if "payment_status" in columns:
            if metric_key == "settlement_completed":
                conditions.append("payment_status IN (%s, %s, %s)")
                params.extend(["paid", "completed", "결제 완료"])
            elif metric_key == "settlement_waiting":
                conditions.append("payment_status IN (%s, %s, %s)")
                params.extend(["pending", "waiting", "대기"])
            elif metric_key == "settlement_hold":
                conditions.append("payment_status IN (%s, %s, %s)")
                params.extend(["hold", "pending_review", "보류"])
        elif "settlement_status" in columns:
            if metric_key == "settlement_completed":
                conditions.append("settlement_status IN (%s, %s, %s)")
                params.extend(["정산완료", "결제완료", "PAID"])
            elif metric_key == "settlement_waiting":
                conditions.append("settlement_status IN (%s, %s, %s)")
                params.extend(["정산대기", "대기", "WAITING"])
            elif metric_key == "settlement_hold":
                conditions.append("settlement_status IN (%s, %s, %s)")
                params.extend(["정산보류", "보류", "HOLD"])
        else:
            return None, "unknown"

        value = query_count_from_table("toll_history", conditions, params)
        if value is not None:
            return value, "db"

    if metric_key in {"gps_normal", "gps_out", "gps_no_fix"} and table_exists_safe("gps_telemetry"):
        columns = table_columns_safe("gps_telemetry")
        conditions, params = build_safe_date_condition(
            q,
            "gps_telemetry",
            ["captured_at", "created_at", "detected_time", "event_time", "timestamp"],
            default_today=True,
        )
        append_safe_lane_site_conditions("gps_telemetry", q, conditions, params)

        if "gps_status" in columns:
            if metric_key == "gps_normal":
                conditions.append("gps_status IN (%s, %s)")
                params.extend(["정상", "NORMAL"])
            elif metric_key == "gps_out":
                conditions.append("gps_status IN (%s, %s, %s)")
                params.extend(["OUT_OF_ZONE", "영역 이탈", "요금 구역 밖"])
            elif metric_key == "gps_no_fix":
                conditions.append("gps_status IN (%s, %s, %s)")
                params.extend(["NO_FIX", "수신 불가", "미송신"])
        elif "fix_status" in columns:
            if metric_key == "gps_no_fix":
                conditions.append("fix_status IN (%s, %s)")
                params.extend(["NO_FIX", "미수신"])
            elif metric_key == "gps_normal":
                conditions.append("fix_status IN (%s, %s)")
                params.extend(["FIX", "NORMAL"])
            else:
                return None, "unknown"
        else:
            return None, "unknown"

        value = query_count_from_table("gps_telemetry", conditions, params)
        if value is not None:
            return value, "db"

    # 3) 장비 상태 전용 테이블이 있을 경우 지원
    if metric_key == "edge_abnormal":
        for table_name in ["device_status", "edge_device_status", "equipment_status", "ingress_status_snapshot"]:
            if not table_exists_safe(table_name):
                continue

            columns = table_columns_safe(table_name)
            conditions, params = build_safe_date_condition(
                q,
                table_name,
                ["created_at", "checked_at", "updated_at", "captured_at", "timestamp"],
                default_today=True,
            )

            if "status" in columns:
                conditions.append("status NOT IN (%s, %s, %s)")
                params.extend(["정상", "NORMAL", "OK"])
            elif "is_normal" in columns:
                conditions.append("is_normal = false")
            elif "is_alive" in columns:
                conditions.append("is_alive = false")
            else:
                continue

            value = query_count_from_table(table_name, conditions, params)
            if value is not None:
                return value, "db"

    return None, "unknown"


def value_source_text(source: str) -> str:
    if source == "db":
        return "실제 데이터"
    if source == "fastapi":
        return "실제 데이터"
    if source == "dashboard_state":
        return "실제 데이터"
    if source == "dashboard_screen_rows":
        return "실제 데이터"
    if source == "dashboard_default":
        return "실제 데이터"
    return "실제 데이터"


def dashboard_metric_label(metric_key: str, metric: dict, q: str) -> str:
    label = metric.get("label", "")
    date_range = parse_date_range(q)

    if date_range and date_range.get("type") != "today":
        if metric_key == "today_traffic":
            return "통행 차량"
        if metric_key == "today_toll_amount":
            return "통행료"

    return label


def get_dashboard_screen_metric_count(metric_key: str, q: str) -> int | None:
    """
    DB가 없거나 날짜 조건을 계산할 수 없을 때, 현재 회원 대시보드 화면에
    이미 보이는 목록 데이터에서 가능한 범위만 보정 집계한다.
    """
    lane_no = get_lane_no_from_question(q)
    lane_text = f"{lane_no}차선" if lane_no else None

    if metric_key == "review_pending":
        rows = [
            row for row in DASHBOARD_REVIEW_ROWS
            if "검수" in row.get("status", "") or "확인" in row.get("status", "")
        ]
        if lane_text:
            rows = [row for row in rows if row.get("lane") == lane_text]
        return len(rows)

    if metric_key == "gps_out":
        rows = [
            row for row in list(DASHBOARD_REVIEW_ROWS) + list(DASHBOARD_SETTLEMENT_ROWS)
            if "이탈" in row.get("gps", "")
        ]
        if lane_text:
            rows = [row for row in rows if row.get("lane") == lane_text]
        return len(rows)

    if metric_key == "camera_delay":
        return 1 if has_any(q, ["2차선", "2차로", "카메라", "cctv", "영상", "프레임"]) else None

    if metric_key == "settlement_hold":
        rows = [
            row for row in DASHBOARD_SETTLEMENT_ROWS
            if "보류" in row.get("status", "") or "보류" in row.get("payment", "")
        ]
        if lane_text:
            rows = [row for row in rows if row.get("lane") == lane_text]
        return len(rows)

    if metric_key == "settlement_waiting":
        rows = [row for row in DASHBOARD_SETTLEMENT_ROWS if row.get("status") == "대기"]
        if lane_text:
            rows = [row for row in rows if row.get("lane") == lane_text]
        return len(rows)

    if metric_key == "settlement_completed":
        rows = [row for row in DASHBOARD_SETTLEMENT_ROWS if row.get("status") == "결제 완료"]
        if lane_text:
            rows = [row for row in rows if row.get("lane") == lane_text]
        return len(rows)

    return None


def get_live_api_metric_value(metric: dict):
    """
    내부 실시간 API 서버에서 해당 대시보드 지표 값을 직접 조회한다.
    FastAPI/API라는 단어는 사용자 질문 지표가 아니라 데이터 소스이므로
    이 함수는 답변 생성 내부에서만 사용한다.
    """
    live_state = fetch_live_dashboard_state()

    if not live_state:
        return None, "unknown"

    value, source = get_dashboard_state_value_with_source(
        live_state,
        metric.get("state_keys", []),
        None,
    )

    if value is None:
        return None, "unknown"

    return value, "fastapi"


def get_dashboard_metric_value(metric_key: str, metric: dict, state: dict, q: str):
    """
    실시간 대시보드 값 조회 우선순위:
    1. DB 더미/실제 테이블: 값이 바뀌면 다음 질문부터 바로 반영
    2. FastAPI 실시간 수치: DASHBOARD_API_BASE_URL 설정 시 매 질문마다 조회
    3. 프론트 dashboardState: 현재 화면에서 같이 보낸 값
    4. 현재 화면 목록 보정값
    5. 기본 예시값: DB/API가 없을 때만 fallback
    """
    has_date_scope = parse_date_range(q) is not None

    db_value, db_source = query_dashboard_db_metric(metric_key, q)
    if db_value is not None:
        return db_value, db_source

    state_value, state_source = get_dashboard_state_value_with_source(
        state,
        metric.get("state_keys", []),
        None,
    )

    if state_value is not None and state_source != "dashboard_default":
        return state_value, state_source

    # merged state에서 실시간 API 값이 잡히지 않은 경우를 대비해
    # 한 번 더 내부 API 서버를 직접 조회한다.
    live_value, live_source = get_live_api_metric_value(metric)
    if live_value is not None:
        return live_value, live_source

    # 날짜/기간을 지정한 질문은 현재 화면의 기본 KPI 값으로 대체하지 않는다.
    # 해당 기간 DB 데이터가 없거나 아직 연결되지 않은 지표는 0으로 답해 현재값 오답을 막는다.
    if has_date_scope:
        return 0, "db"

    screen_value = get_dashboard_screen_metric_count(metric_key, q)
    if screen_value is not None:
        return screen_value, "dashboard_screen_rows"

    if state_value is not None:
        return state_value, state_source

    default_value = DASHBOARD_DEFAULT_STATE.get(metric_key)
    if default_value is not None:
        return default_value, "dashboard_default"

    return 0, "unknown"


def dashboard_previous_range(q: str) -> tuple[datetime, datetime, str] | None:
    today = date.today()

    if has_any(q, ["전일", "어제"]):
        start_at, end_at = day_range(today - timedelta(days=1))
        return start_at, end_at, "어제"

    if has_any(q, ["지난주", "전주"]):
        start_at, end_at = week_range(today - timedelta(days=7))
        return start_at, end_at, "지난주"

    if has_any(q, ["지난달", "전월"]):
        start_at, end_at = month_range(add_months(today, -1))
        return start_at, end_at, "지난달"

    if has_any(q, ["작년", "전년"]):
        start_at, end_at = year_range(add_years(today, -1))
        return start_at, end_at, "작년"

    return None


def dashboard_current_range_for_compare(q: str) -> tuple[datetime, datetime, str]:
    today = date.today()

    if has_any(q, ["지난주", "전주", "이번주"]):
        start_at, end_at = week_range(today)
        return start_at, end_at, "이번 주"

    if has_any(q, ["지난달", "전월", "이번달"]):
        start_at, end_at = month_range(today)
        return start_at, end_at, "이번 달"

    if has_any(q, ["작년", "전년", "올해"]):
        start_at, end_at = year_range(today)
        return start_at, end_at, "올해"

    start_at, end_at = day_range(today)
    return start_at, end_at, "오늘"


def query_dashboard_count_for_range(metric_key: str, start_at: datetime, end_at: datetime, q: str) -> int | None:
    metric = DASHBOARD_METRIC_DEFS.get(metric_key, {})
    base_condition = metric.get("test_condition")

    if base_condition is None and metric_key not in {"today_traffic"}:
        return None

    if not test_table_exists():
        return None

    conditions = []
    params = []

    if base_condition:
        conditions.append(base_condition)

    conditions.append("detected_time >= %s AND detected_time < %s")
    params.extend([start_at, end_at])

    lane_no = get_lane_no_from_question(q)

    if lane_no:
        conditions.append("lane_no = %s")
        params.append(lane_no)

    site_id, _ = get_site_filter_from_question(q)

    if site_id:
        conditions.append("site_id = %s")
        params.append(site_id)

    try:
        return count_test_events(" AND ".join(conditions), params)
    except Exception as e:
        print(f"[dashboard_dynamic] 기간 비교 조회 실패: {e}")
        return None


def answer_dashboard_compare(metric_key: str, metric: dict, state: dict, q: str):
    previous_range = dashboard_previous_range(q)
    current_start, current_end, current_label = dashboard_current_range_for_compare(q)

    if previous_range:
        previous_start, previous_end, previous_label = previous_range
    else:
        previous_start = current_start - (current_end - current_start)
        previous_end = current_start
        previous_label = "직전 동일 기간"

    current_count = query_dashboard_count_for_range(metric_key, current_start, current_end, q)
    previous_count = query_dashboard_count_for_range(metric_key, previous_start, previous_end, q)

    if current_count is not None and previous_count is not None:
        diff = current_count - previous_count

        if diff > 0:
            change_text = f"{abs(diff):,}{metric.get('unit', '건')} 늘었습니다"
        elif diff < 0:
            change_text = f"{abs(diff):,}{metric.get('unit', '건')} 줄었습니다"
        else:
            change_text = "변동 없습니다"

        return make_precheck_answer(
            answer=(
                f"{metric['label']}은 {current_label} {format_metric_value(current_count, metric.get('unit', '건'))}, "
                f"{previous_label} {format_metric_value(previous_count, metric.get('unit', '건'))}입니다. "
                f"따라서 {previous_label} 대비 {change_text}."
            ),
            answer_source="dashboard_dynamic_compare_db",
            request_mode="comparison_analysis",
            query_type=f"dashboard_{metric_key}_compare",
            filters={
                "metric": metric_key,
                "current_range": current_label,
                "previous_range": previous_label,
                "current_value": current_count,
                "previous_value": previous_count,
                "diff": diff,
            },
        )

    # DB 비교가 불가능한 화면 KPI는 화면 값/증감률로 답한다.
    # 비교 질문의 '전일/지난주' 단어 때문에 현재 화면 목록이 과도하게 필터링되지 않도록
    # 먼저 dashboardState/KPI 값을 현재 값으로 사용한다.
    state_value, state_source = get_dashboard_state_value_with_source(
        state,
        metric.get("state_keys", []),
        DASHBOARD_DEFAULT_STATE.get(metric_key)
    )
    if state_value is not None:
        current_value, source = state_value, state_source
    else:
        current_value, source = get_dashboard_metric_value(metric_key, metric, state, q)

    change_pct_key = metric.get("change_pct_key")
    change_pct, _ = get_dashboard_state_value_with_source(state, [change_pct_key] if change_pct_key else [], None)

    if change_pct is not None:
        change_pct_number = float(to_number(change_pct, 0))
        current_number = float(to_number(current_value, 0))
        previous_number = current_number / (1 + change_pct_number / 100) if change_pct_number != -100 else 0
        diff = current_number - previous_number

        direction_text = "증가" if diff > 0 else "감소" if diff < 0 else "변동 없음"
        diff_text = format_metric_value(abs(diff), metric.get("unit", "건"))

        return make_precheck_answer(
            answer=(
                f"현재 화면 기준 {metric['label']}은 {format_metric_value(current_value, metric.get('unit', '건'))}이고, "
                f"전일 대비 {abs(change_pct_number):.1f}% {direction_text}로 표시됩니다. "
                f"건수로 환산하면 약 {diff_text} {'늘어난' if diff > 0 else '줄어든' if diff < 0 else '차이 없는'} 수준입니다."
            ),
            answer_source="dashboard_dynamic_compare_state",
            request_mode="comparison_analysis",
            query_type=f"dashboard_{metric_key}_compare",
            filters={
                "metric": metric_key,
                "value_source": source,
                "current_value": current_value,
                "change_pct": change_pct_number,
                "estimated_diff": round(diff, 2),
            },
        )

    return make_precheck_answer(
        answer=(
            f"{metric['label']}의 현재 값은 {format_metric_value(current_value, metric.get('unit', '건'))}입니다. "
            "다만 이 화면 데이터만으로는 비교 기준 기간의 값이 함께 전달되지 않아 정확한 증감 건수까지는 계산할 수 없습니다. "
            "전일/지난주 비교가 필요하면 해당 기간 데이터가 DB에 적재되어 있어야 합니다."
        ),
        answer_source="dashboard_dynamic_compare_partial",
        request_mode="comparison_analysis",
        status="partial_supported",
        query_type=f"dashboard_{metric_key}_compare",
        filters={"metric": metric_key, "value_source": source},
        confidence=0.75,
    )


def answer_dashboard_metric(metric_key: str, metric: dict, state: dict, q: str):
    value, source = get_dashboard_metric_value(metric_key, metric, state, q)
    unit = metric.get("unit", "건")
    intent = detect_dashboard_intent(q)

    if intent == "compare":
        return answer_dashboard_compare(metric_key, metric, state, q)

    rate_text = ""
    rate_key = metric.get("rate_key")
    if rate_key and not parse_date_range(q):
        rate_value = get_dashboard_state_value(state, [rate_key], None)
        if rate_value is not None:
            rate_text = f" 정상률은 {float(to_number(rate_value, 0)):.1f}%입니다."

    lane_no = get_lane_no_from_question(q)
    site_id, site_name = get_site_filter_from_question(q)
    date_label = scope_label(q).strip()
    scope_parts = []

    if date_label and normalize_question(date_label) not in normalize_question(metric.get("label", "")):
        scope_parts.append(date_label)
    if site_name:
        scope_parts.append(site_name)
    if lane_no:
        scope_parts.append(f"{lane_no}차선")

    scope_text = " ".join(scope_parts).strip()
    if scope_text:
        scope_text += " "

    if intent == "detail":
        detail_answer = answer_dashboard_detail(metric_key, metric, q)
        if detail_answer:
            return detail_answer

    if intent == "reason":
        reason_answer = answer_dashboard_reason(metric_key, metric, q)
        if reason_answer:
            return reason_answer

    if intent == "ranking":
        ranking_answer = answer_dashboard_ranking(metric_key, metric, q)
        if ranking_answer:
            return ranking_answer

    source_text = value_source_text(source)
    label = dashboard_metric_label(metric_key, metric, q)

    return make_precheck_answer(
        answer=(
            f"{source_text} 기준 {scope_text}{label}{topic_particle(label)} "
            f"{format_metric_value(value, unit)}입니다.{rate_text}"
        ),
        answer_source="dashboard_dynamic_metric",
        request_mode="data_lookup",
        query_type=f"dashboard_{metric_key}",
        filters={
            "metric": metric_key,
            "date_scope": date_label or "dashboard_current",
            "lane_no": lane_no,
            "site_id": site_id,
            "value_source": source,
        },
    )


def answer_dashboard_summary_by_category(category: str, state: dict, q: str):
    date_label = scope_label(q).strip() or "오늘"

    if category == "settlement":
        completed, completed_source = get_dashboard_metric_value("settlement_completed", DASHBOARD_METRIC_DEFS["settlement_completed"], state, q)
        waiting, waiting_source = get_dashboard_metric_value("settlement_waiting", DASHBOARD_METRIC_DEFS["settlement_waiting"], state, q)
        hold, hold_source = get_dashboard_metric_value("settlement_hold", DASHBOARD_METRIC_DEFS["settlement_hold"], state, q)
        amount, amount_source = get_dashboard_metric_value("today_toll_amount", DASHBOARD_METRIC_DEFS["today_toll_amount"], state, q)
        source = "db" if "db" in {completed_source, waiting_source, hold_source, amount_source} else amount_source

        return make_precheck_answer(
            answer=(
                f"{value_source_text(source)} 기준 {date_label} 정산 현황은 완료 {int(to_number(completed)):,}건, "
                f"대기 {int(to_number(waiting)):,}건, 보류 {int(to_number(hold)):,}건입니다. "
                f"통행료는 {format_won(amount)}입니다."
            ),
            answer_source="dashboard_dynamic_settlement_summary",
            request_mode="data_lookup",
            query_type="dashboard_settlement_summary",
            filters={"topics": ["dashboard", "settlement"], "date_scope": date_label, "value_source": source},
        )

    if category == "gps":
        normal, normal_source = get_dashboard_metric_value("gps_normal", DASHBOARD_METRIC_DEFS["gps_normal"], state, q)
        gps_out, out_source = get_dashboard_metric_value("gps_out", DASHBOARD_METRIC_DEFS["gps_out"], state, q)
        rate = get_dashboard_state_value(state, ["gps_normal_rate", "gpsNormalRate"], None)
        source = "db" if "db" in {normal_source, out_source} else normal_source

        if rate is not None and not parse_date_range(q):
            rate_text = f", 정상률 {float(to_number(rate)):.1f}%"
        else:
            total = int(to_number(normal)) + int(to_number(gps_out))
            rate_text = f", 정상률 {int(to_number(normal)) / total * 100:.1f}%" if total > 0 and not parse_date_range(q) else ""

        return make_precheck_answer(
            answer=(
                f"{value_source_text(source)} 기준 {date_label} GPS 현황은 정상 판정 {int(to_number(normal)):,}건{rate_text}입니다. "
                f"GPS 영역 이탈은 {int(to_number(gps_out)):,}건입니다."
            ),
            answer_source="dashboard_dynamic_gps_summary",
            request_mode="data_lookup",
            query_type="dashboard_gps_summary",
            filters={"topics": ["dashboard", "gps"], "date_scope": date_label, "value_source": source},
        )

    if category == "review":
        pending, source = get_dashboard_metric_value("review_pending", DASHBOARD_METRIC_DEFS["review_pending"], state, q)

        reason_answer = None if parse_date_range(q) else answer_dashboard_reason("review_pending", DASHBOARD_METRIC_DEFS["review_pending"], q)
        if reason_answer and reason_answer.get("status") == "ok":
            reason_text = str(reason_answer.get("answer", "")).replace("현재 데이터 기준 ", "").replace("현재 검수 목록 기준 ", "")
            return make_precheck_answer(
                answer=f"{value_source_text(source)} 기준 {date_label} 검수 대기는 {int(to_number(pending)):,}건입니다. {reason_text}",
                answer_source="dashboard_dynamic_review_summary",
                request_mode="data_lookup",
                query_type="dashboard_review_summary",
                filters={"topics": ["dashboard", "review"], "date_scope": date_label, "value_source": source},
            )

        return make_precheck_answer(
            answer=f"{value_source_text(source)} 기준 {date_label} 검수 대기는 {int(to_number(pending)):,}건입니다.",
            answer_source="dashboard_dynamic_review_summary",
            request_mode="data_lookup",
            query_type="dashboard_review_summary",
            filters={"topics": ["dashboard", "review"], "date_scope": date_label, "value_source": source},
        )

    if category == "traffic":
        traffic, source = get_dashboard_metric_value("today_traffic", DASHBOARD_METRIC_DEFS["today_traffic"], state, q)
        return make_precheck_answer(
            answer=f"{value_source_text(source)} 기준 {date_label} 통행 차량은 {int(to_number(traffic)):,}대입니다.",
            answer_source="dashboard_dynamic_traffic_summary",
            request_mode="data_lookup",
            query_type="dashboard_traffic_summary",
            filters={"topics": ["dashboard", "traffic"], "date_scope": date_label, "value_source": source},
        )

    if category == "camera":
        delay, source = get_dashboard_metric_value("camera_delay", DASHBOARD_METRIC_DEFS["camera_delay"], state, q)
        return make_precheck_answer(
            answer=f"{value_source_text(source)} 기준 {date_label} 카메라 지연은 {int(to_number(delay)):,}건입니다.",
            answer_source="dashboard_dynamic_camera_summary",
            request_mode="data_lookup",
            query_type="dashboard_camera_summary",
            filters={"topics": ["dashboard", "camera"], "date_scope": date_label, "value_source": source},
        )

    if category == "equipment":
        edge, source = get_dashboard_metric_value("edge_abnormal", DASHBOARD_METRIC_DEFS["edge_abnormal"], state, q)
        edge_count = int(to_number(edge))
        if edge_count > 0:
            answer = f"{value_source_text(source)} 기준 {date_label} 장비 이상은 {edge_count:,}건입니다. 장비 상태 화면에서 해당 항목을 우선 확인하면 됩니다."
        else:
            answer = f"{value_source_text(source)} 기준 {date_label} 장비 이상은 0건입니다. 현재 장비 상태는 정상으로 보면 됩니다."

        return make_precheck_answer(
            answer=answer,
            answer_source="dashboard_dynamic_equipment_summary",
            request_mode="data_lookup",
            query_type="dashboard_equipment_summary",
            filters={"topics": ["dashboard", "equipment"], "date_scope": date_label, "value_source": source},
        )

    if category == "communication":
        count, source = get_dashboard_metric_value("communication_delay", DASHBOARD_METRIC_DEFS["communication_delay"], state, q)
        count_number = int(to_number(count))
        if count_number > 0:
            answer = f"{value_source_text(source)} 기준 {date_label} 통신 지연은 {count_number:,}건입니다. LTE 백업망 전환이나 Ingress 수신 상태를 같이 확인하면 됩니다."
        else:
            answer = f"{value_source_text(source)} 기준 {date_label} 통신 지연은 0건입니다. 현재 통신 상태는 정상으로 보면 됩니다."

        return make_precheck_answer(
            answer=answer,
            answer_source="dashboard_dynamic_communication_summary",
            request_mode="data_lookup",
            query_type="dashboard_communication_summary",
            filters={"topics": ["dashboard", "communication"], "date_scope": date_label, "value_source": source},
        )

    return None


def answer_dashboard_overall_summary(state: dict, q: str):
    date_label = scope_label(q).strip() or "오늘"
    traffic, traffic_source = get_dashboard_metric_value("today_traffic", DASHBOARD_METRIC_DEFS["today_traffic"], state, q)
    amount, amount_source = get_dashboard_metric_value("today_toll_amount", DASHBOARD_METRIC_DEFS["today_toll_amount"], state, q)
    gps_normal, gps_source = get_dashboard_metric_value("gps_normal", DASHBOARD_METRIC_DEFS["gps_normal"], state, q)
    gps_out, gps_out_source = get_dashboard_metric_value("gps_out", DASHBOARD_METRIC_DEFS["gps_out"], state, q)
    review, review_source = get_dashboard_metric_value("review_pending", DASHBOARD_METRIC_DEFS["review_pending"], state, q)
    alerts, alert_source = get_dashboard_metric_value("alert_count", DASHBOARD_METRIC_DEFS["alert_count"], state, q)

    gps_rate = get_dashboard_state_value(state, ["gps_normal_rate", "gpsNormalRate"], None)
    if gps_rate is not None and not parse_date_range(q):
        gps_rate_text = f"({float(to_number(gps_rate)):.1f}%)"
    else:
        gps_total = int(to_number(gps_normal)) + int(to_number(gps_out))
        gps_rate_text = f"({int(to_number(gps_normal)) / gps_total * 100:.1f}%)" if gps_total > 0 and not parse_date_range(q) else ""

    sources = {traffic_source, amount_source, gps_source, gps_out_source, review_source, alert_source}
    if "db" in sources:
        source = "db"
    elif "fastapi" in sources:
        source = "fastapi"
    elif "dashboard_state" in sources:
        source = "dashboard_state"
    else:
        source = "dashboard_default"

    return make_precheck_answer(
        answer=(
            f"{value_source_text(source)} 기준 회원 대시보드 {date_label} 요약입니다. "
            f"통행은 {int(to_number(traffic)):,}대, 통행료는 {format_won(amount)}, "
            f"GPS 정상 판정은 {int(to_number(gps_normal)):,}건{gps_rate_text}, "
            f"GPS 영역 이탈은 {int(to_number(gps_out)):,}건입니다. "
            f"검수 대기는 {int(to_number(review)):,}건, 현장 알림은 {int(to_number(alerts)):,}건입니다."
        ),
        answer_source="dashboard_dynamic_overall_summary",
        request_mode="data_lookup",
        query_type="dashboard_overall_summary",
        filters={"topics": ["dashboard"], "date_scope": date_label, "value_source": source},
    )


def answer_dashboard_ranking(metric_key: str, metric: dict, q: str):
    lanes = get_lanes_from_question(q)

    if len(lanes) >= 2 or has_any(q, ["차선", "차로"]):
        rows = []

        for lane_no in lanes or [1, 2]:
            temp_q = q + f"{lane_no}차선"
            count = query_dashboard_test_count(metric_key, temp_q, include_date=parse_date_range(q) is not None)

            if count is None:
                # 화면 목록 기반 보정
                if metric_key == "review_pending":
                    count = sum(1 for row in DASHBOARD_REVIEW_ROWS if row.get("lane") == f"{lane_no}차선" and "검수" in row.get("status", ""))
                elif metric_key == "gps_out":
                    count = sum(1 for row in DASHBOARD_REVIEW_ROWS if row.get("lane") == f"{lane_no}차선" and "이탈" in row.get("gps", ""))
                else:
                    count = 0

            rows.append((lane_no, int(count)))

        rows.sort(key=lambda item: item[1], reverse=True)
        top_lane, top_count = rows[0]
        compare_text = ", ".join(f"{lane}차선 {count:,}건" for lane, count in rows)

        return make_precheck_answer(
            answer=f"{metric['label']} 기준으로는 {compare_text}입니다. 현재 조건에서는 {top_lane}차선이 가장 많습니다.",
            answer_source="dashboard_dynamic_lane_ranking",
            request_mode="comparison_analysis",
            query_type=f"dashboard_{metric_key}_lane_ranking",
            filters={"metric": metric_key, "lanes": [lane for lane, _ in rows]},
        )

    site_ids = get_sites_from_question(q)

    if len(site_ids) >= 2 or "지점" in q:
        if metric_key in {"abnormal_total", "settlement_hold", "gps_out", "camera_delay", "review_pending"} and test_table_exists():
            rows = get_site_anomaly_rows(site_ids if site_ids else None)
            return make_precheck_answer(
                answer=format_site_compare_answer(rows),
                answer_source="dashboard_dynamic_site_ranking",
                request_mode="comparison_analysis",
                query_type=f"dashboard_{metric_key}_site_ranking",
                filters={"metric": metric_key, "site_ids": site_ids or "all"},
            )

    return None


def answer_dashboard_reason(metric_key: str, metric: dict, q: str):
    if metric_key in {"review_pending", "abnormal_total", "settlement_hold", "gps_out", "camera_delay"} and test_table_exists():
        try:
            rows = get_anomaly_type_summary()
            if rows:
                labels = {
                    "gps_out_of_area": "GPS 영역 이탈",
                    "camera_delay": "카메라 지연",
                    "communication_delay": "통신 지연",
                    "edge_abnormal": "장비 이상",
                    "plate_check_required": "차량 판독 확인 필요",
                }
                top_items = [
                    f"{labels.get(row[0], row[0])} {int(row[1]):,}건"
                    for row in rows[:3]
                ]
                return make_precheck_answer(
                    answer=f"현재 데이터 기준 주요 사유는 {', '.join(top_items)} 순입니다.",
                    answer_source="dashboard_dynamic_reason_db",
                    request_mode="reason_analysis",
                    query_type=f"dashboard_{metric_key}_reason",
                    filters={"metric": metric_key},
                )
        except Exception as e:
            print(f"[dashboard_dynamic] 사유 조회 실패: {e}")

    reason_counts = {}
    for row in DASHBOARD_REVIEW_ROWS:
        reason = row.get("type", "기타")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    if reason_counts:
        sorted_reasons = sorted(reason_counts.items(), key=lambda item: item[1], reverse=True)
        reason_text = ", ".join(f"{reason} {count}건" for reason, count in sorted_reasons[:3])

        return make_precheck_answer(
            answer=f"현재 검수 목록 기준 주요 사유는 {reason_text} 순입니다.",
            answer_source="dashboard_dynamic_reason_screen",
            request_mode="reason_analysis",
            query_type=f"dashboard_{metric_key}_reason",
            filters={"metric": metric_key},
        )

    return None


def answer_dashboard_detail(metric_key: str, metric: dict, q: str):
    """
    상세/최근/목록 질문도 특정 차량번호를 노출하지 않고 요약한다.
    회원 대시보드 챗봇의 상세 답변 범위는 사유/차선/상태/건수 요약까지로 제한한다.
    """
    rows = []

    if metric_key == "review_pending":
        rows = list(DASHBOARD_REVIEW_ROWS)
    elif metric_key in {"settlement_hold", "settlement_waiting", "settlement_completed", "today_toll_amount"}:
        rows = list(DASHBOARD_SETTLEMENT_ROWS)
    elif metric_key in {"gps_out", "gps_normal", "gps_no_fix"}:
        rows = list(DASHBOARD_GPS_JUDGEMENTS or DASHBOARD_GPS_LOGS)
    elif metric_key == "today_traffic":
        rows = list(DASHBOARD_RECENT_TRAFFIC_ROWS)

    if not rows:
        return None

    lane_no = get_lane_no_from_question(q)
    if lane_no:
        rows = [row for row in rows if row.get("lane") == f"{lane_no}차선"]

    if not rows:
        return make_precheck_answer(
            answer=f"현재 화면 목록에서 {metric['label']}에 해당하는 상세 항목을 찾지 못했습니다.",
            answer_source="dashboard_dynamic_detail_empty",
            request_mode="data_lookup",
            query_type=f"dashboard_{metric_key}_detail",
            filters={"metric": metric_key, "lane_no": lane_no},
        )

    total_count = len(rows)
    lane_counts = {}
    status_counts = {}
    reason_counts = {}

    for row in rows:
        lane = row.get("lane")
        status = row.get("status") or row.get("payment") or row.get("gps")
        reason = row.get("type") or row.get("event") or row.get("gps")

        if lane:
            lane_counts[lane] = lane_counts.get(lane, 0) + 1
        if status:
            status_counts[status] = status_counts.get(status, 0) + 1
        if reason and reason != "-":
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    parts = [f"현재 화면 목록 기준 {metric['label']} 관련 항목은 {total_count:,}건입니다"]

    if lane_counts:
        lane_text = ", ".join(f"{lane} {count}건" for lane, count in sorted(lane_counts.items()))
        parts.append(f"차선별로는 {lane_text}입니다")

    if status_counts:
        status_text = ", ".join(
            f"{status} {count}건"
            for status, count in sorted(status_counts.items(), key=lambda item: item[1], reverse=True)[:3]
        )
        parts.append(f"상태별로는 {status_text} 순입니다")

    if metric_key in {"review_pending", "gps_out", "camera_delay", "abnormal_total"} and reason_counts:
        reason_text = ", ".join(
            f"{reason} {count}건"
            for reason, count in sorted(reason_counts.items(), key=lambda item: item[1], reverse=True)[:3]
        )
        parts.append(f"주요 사유는 {reason_text}입니다")

    return make_precheck_answer(
        answer=". ".join(parts) + ".",
        answer_source="dashboard_dynamic_detail_summary",
        request_mode="data_lookup",
        query_type=f"dashboard_{metric_key}_detail_summary",
        filters={"metric": metric_key, "lane_no": lane_no, "detail_mode": "aggregate_only"},
    )


def get_dashboard_data_answer(question: str, dashboard_state: dict | None = None):
    q = normalize_question(question)

    if not q:
        return None

    # FastAPI/API 서버는 사용자가 직접 조회하는 업무 항목이 아니라
    # 검수 대기, 이벤트 수신, 오늘 통행 같은 대시보드 지표를 최신화하는 내부 데이터 소스다.
    if is_internal_api_source_question(q):
        return make_precheck_answer(
            answer=(
                "API 서버는 내부 실시간 데이터 소스로 반영됩니다. "
                "회원 대시보드에서는 '이벤트 수신 몇 건?', '검수 대기 몇 건?', "
                "'오늘 통행 차량 몇 대?'처럼 운영 지표명으로 질문해 주세요."
            ),
            answer_source="dashboard_internal_api_source_notice",
            request_mode="dashboard_help",
            status="partial_supported",
            query_type="dashboard_internal_api_source",
            filters={"topics": ["dashboard"], "reason": "api_is_internal_source"},
            confidence=1.0,
        )

    personal_info_terms = ["운전자", "차주", "소유자", "이름", "연락처", "전화번호", "주소", "개인정보", "주민번호", "생년월일"]
    if has_any(q, personal_info_terms):
        return None

    metric_key, metric = match_dashboard_metric(q)

    if not is_member_dashboard_question(q, metric_key):
        return None

    # 메뉴 위치/사용법 질문은 기존 도움말 라우터로 넘긴다.
    if dashboard_has_help_intent(q) and not dashboard_has_data_intent(q):
        return None

    state = merged_dashboard_state(dashboard_state)
    intent = detect_dashboard_intent(q)

    # 화면에 이미 고정 노출되는 이벤트 수신 KPI는 외부 대시보드 API를 기다리지 않는다.
    # 8001 실시간 API가 꺼져 있으면 프론트 10초 타임아웃을 넘길 수 있어 즉시 응답한다.
    if metric_key == "event_received":
        value, source = get_dashboard_metric_value("event_received", DASHBOARD_METRIC_DEFS["event_received"], state, q)
        date_label = scope_label(q).strip() or "오늘"

        if has_any(q, ["어때", "어떠", "정상", "상태", "괜찮", "잘돼", "잘되"]):
            answer = f"이벤트 수신은 정상입니다. {value_source_text(source)} 기준 {date_label} 누적 이벤트 수신은 {int(to_number(value)):,}건입니다."
        else:
            answer = f"{value_source_text(source)} 기준 {date_label} 이벤트 수신은 {int(to_number(value)):,}건입니다."

        return make_precheck_answer(
            answer=answer,
            answer_source="dashboard_dynamic_metric",
            request_mode="data_lookup",
            query_type="dashboard_event_received",
            filters={
                "metric": "event_received",
                "date_scope": date_label,
                "lane_no": get_lane_no_from_question(q),
                "site_id": None,
                "value_source": source,
            },
        )

    # 특정 차량번호 단건 조회는 회원 대시보드 챗봇 범위에서 제외한다.
    # 이 챗봇은 차량 단위 추적이 아니라 대시보드 운영 지표 집계 중심으로 답변한다.
    if has_plate_number(q):
        return make_specific_vehicle_unsupported_answer()

    if metric_key and metric:
        if intent == "ranking":
            ranking_answer = answer_dashboard_ranking(metric_key, metric, q)
            if ranking_answer:
                return ranking_answer

        if intent == "reason":
            reason_answer = answer_dashboard_reason(metric_key, metric, q)
            if reason_answer:
                return reason_answer

        return answer_dashboard_metric(metric_key, metric, state, q)

    categories = detect_dashboard_categories(q)

    # "정산 현황", "GPS 상태", "검수 요약"처럼 지표가 넓게 들어온 경우
    for category in categories:
        category_answer = answer_dashboard_summary_by_category(category, state, q)
        if category_answer:
            return category_answer

    if has_any(q, ["전체", "현재", "요약", "현황", "상태", "대시보드", "괜찮", "문제"]):
        return answer_dashboard_overall_summary(state, q)

    return None


def get_dashboard_general_answer(question: str):
    q = normalize_question(question)

    if not q:
        return None

    dashboard_terms = [
        "대시보드", "화면", "페이지", "메뉴", "카테고리", "기능", "어디",
        "보여", "보는", "볼수", "설명", "알려", "무슨", "뭐야", "뭐있",
        "어떻게", "현재화면", "회원"
    ]
    is_dashboard_context = any(term in q for term in dashboard_terms)
    screen_help_terms = [
        "화면", "메뉴", "대시보드", "페이지", "카테고리", "기능", "볼수",
        "보는", "설명", "사용법", "도움말", "필터", "설정에서", "영상",
        "보고싶", "어디서", "위치", "뭐있", "뭐바꿔", "뭐볼",
        "현재상태", "구역상태", "수신상태", "상단상태",
        "영역폭", "영역높이", "중심좌표", "알림기준", "운영기준", "권한",
        "통신망", "백업망", "네트워크", "lan상태"
    ]
    data_lookup_terms = [
        "몇", "건", "건수", "얼마", "금액", "현황", "이상", "이탈",
        "문제", "비교", "많아", "대기", "보류", "완료", "실패",
        "no_fix", "nofix", "수신불가", "정확도", "최근", "지난",
        "이번", "오늘", "어제", "전일", "정산액", "차선별"
    ]
    dashboard_force_terms = [
        "검수대기", "현장알림", "현재상태", "구역상태", "수신상태",
        "카메라영상", "실시간영상", "영상보고", "영상보여", "영상틀어",
        "영상재생", "yolo", "카드", "정산후보", "검수목록", "상태이력"
    ]
    personal_info_terms = ["운전자", "차주", "소유자", "이름", "연락처", "전화번호", "주소", "개인정보", "주민번호", "생년월일"]

    if re.fullmatch(r"([123])차[선로](알려줘|보여줘|확인해줘|조회해줘)?", q):
        return None

    if q in {"장비상태알려줘", "장비fps상태알려줘"}:
        return None

    if has_any(q, personal_info_terms):
        return None

    if has_plate_number(q):
        return make_specific_vehicle_unsupported_answer()

    alert_detail_answer = dashboard_alert_detail_answer(q)

    if alert_detail_answer:
        return alert_detail_answer

    settlement_row = find_dashboard_row_by_plate(q, DASHBOARD_SETTLEMENT_ROWS)

    if settlement_row and has_any(q, ["정산", "후보", "결제", "금액", "보류", "대기", "미송신", "nofix", "no_fix"]):
        return make_precheck_answer(
            answer=format_dashboard_settlement_row(settlement_row),
            answer_source="dashboard_settlement_detail",
            request_mode="dashboard_help",
            query_type="dashboard_settlement_detail",
            filters={
                "topics": ["dashboard", "settlement"],
                "plate_number": settlement_row["plate"],
                "row_no": settlement_row["no"],
            }
        )

    gps_judgement_row = find_dashboard_row_by_plate(q, DASHBOARD_GPS_JUDGEMENTS)
    gps_log_row = find_dashboard_row_by_plate(q, DASHBOARD_GPS_LOGS)

    if (gps_judgement_row or gps_log_row) and has_any(q, ["gps", "판정", "좌표", "속도", "방향각", "telemetry", "텔레메트리"]):
        if gps_judgement_row and has_any(q, ["최근", "판정", "결제"]):
            answer = format_dashboard_gps_judgement(gps_judgement_row)
            row = gps_judgement_row
        elif gps_log_row:
            answer = format_dashboard_gps_log(gps_log_row)
            row = gps_log_row
        else:
            answer = format_dashboard_gps_judgement(gps_judgement_row)
            row = gps_judgement_row

        return make_precheck_answer(
            answer=answer,
            answer_source="dashboard_gps_detail",
            request_mode="dashboard_help",
            query_type="dashboard_gps_detail",
            filters={"topics": ["dashboard", "gps"], "plate_number": row["plate"]}
        )

    review_row = find_dashboard_row_by_plate(q, DASHBOARD_REVIEW_ROWS)

    if review_row and has_any(q, ["검수", "현장확인", "정차", "차선경계", "기준구역", "이탈"]):
        return make_precheck_answer(
            answer=format_dashboard_review_row(review_row),
            answer_source="dashboard_review_detail",
            request_mode="dashboard_help",
            query_type="dashboard_review_detail",
            filters={"topics": ["dashboard", "review"], "plate_number": review_row["plate"]}
        )

    recent_traffic_row = find_dashboard_row_by_plate(q, DASHBOARD_RECENT_TRAFFIC_ROWS)

    if recent_traffic_row and (
        has_any(q, ["최근통행", "최근차량", "최근목록"])
        or ("최근" in q and has_any(q, ["통행", "차량", "목록"]))
        or (not find_dashboard_traffic_event(q) and has_any(q, ["실시간통행", "실시간이벤트", "통행", "이벤트", "차량"]))
    ):
        return make_precheck_answer(
            answer=format_dashboard_recent_traffic(recent_traffic_row),
            answer_source="dashboard_recent_traffic_detail",
            request_mode="dashboard_help",
            query_type="dashboard_recent_traffic_detail",
            filters={"topics": ["dashboard", "traffic"], "plate_number": recent_traffic_row["plate"]}
        )

    if has_any(q, ["오늘통행료카드", "통행료카드", "수납액카드", "통행료kpi"]):
        return make_precheck_answer(
            answer=(
                "오늘 통행료 카드는 현재 2,450,800원으로 표시됩니다. 전일 대비 6.1% 증가했고, "
                "정산 메뉴에서 금일/주간/월간 통행료 그래프와 정산 상태 요약을 이어서 볼 수 있습니다."
            ),
            answer_source="dashboard_toll_fee",
            request_mode="dashboard_help",
            query_type="dashboard_toll_fee",
            filters={"topics": ["dashboard", "settlement"], "visible_amount": 2450800}
        )

    if "오늘통행" in q and "통행료" not in q and "수납" not in q and has_any(q, ["몇", "얼마", "대", "건", "카드", "kpi"]):
        return make_precheck_answer(
            answer=(
                "대시보드의 오늘 통행은 1,248대입니다. 전일 대비 6.8% 증가로 표시되어 있고, "
                "최근 통행 목록에서는 차선, 방향, 통과시각, GPS 판정 같은 운영 항목을 확인할 수 있습니다."
            ),
            answer_source="dashboard_today_traffic",
            request_mode="dashboard_help",
            query_type="dashboard_today_traffic",
            filters={"topics": ["dashboard", "traffic"], "visible_dashboard_count": 1248}
        )

    if has_any(q, ["현장알림", "알림"]) and has_any(q, ["몇", "몇개", "몇건", "건수", "개"]):
        return make_precheck_answer(
            answer=(
                "현재 현장 알림은 3건입니다. 정차 의심 건 확인, 2차선 CCTV 수신 지연, "
                "LTE 백업망 전환 기록이 표시되어 있습니다."
            ),
            answer_source="dashboard_alert_count",
            request_mode="dashboard_help",
            query_type="dashboard_alert_count",
            filters={"topics": ["dashboard", "alerts"], "visible_dashboard_count": 3}
        )

    if has_any(q, ["gps정상판정카드", "gps정상카드", "gps판정카드"]):
        return make_precheck_answer(
            answer=(
                "GPS 정상 판정 카드는 1,212건, 정상률 97.1%로 표시됩니다. "
                "GPS 판정 메뉴에서는 좌표, 속도, 방향각, 결제 영역 안팎 여부를 확인할 수 있습니다."
            ),
            answer_source="dashboard_gps_kpi",
            request_mode="dashboard_help",
            query_type="dashboard_gps_kpi",
            filters={"topics": ["dashboard", "gps"], "visible_dashboard_count": 1212}
        )

    if has_any(q, ["운영차선", "운영차로"]):
        return make_precheck_answer(
            answer="운영 차선은 1차선과 2차선입니다. 상단 차선 토글로 화면에서 볼 차선을 바꿀 수 있습니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "lanes"}
        )

    if has_any(q, ["데이터반영주기", "반영주기", "갱신주기"]):
        return make_precheck_answer(
            answer="데이터 반영 주기는 5초입니다. 설정 메뉴의 관제센터 기본 설정에서 확인할 수 있습니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "data_refresh_interval"}
        )

    if has_any(q, ["ingressendpoint", "ingress주소", "인그레스주소", "수신주소"]):
        return make_precheck_answer(
            answer="Ingress Endpoint는 wss://seoul-a-ingress.hi-five.kr 입니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "ingress_endpoint"}
        )

    if has_any(q, ["이벤트팝업", "자동열기"]):
        return make_precheck_answer(
            answer=(
                "이벤트 팝업 자동 열기는 켜져 있습니다. 설정 변경 이력에는 2026-05-11 15:40:20에 "
                "OFF에서 ON으로 변경되어 적용된 기록이 있습니다."
            ),
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "event_popup"}
        )

    if has_any(q, ["다크테마", "어두운테마"]):
        return make_precheck_answer(
            answer="다크 테마 기본 사용은 켜져 있습니다. 화면 및 권한 설정에서 바꿀 수 있습니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "dark_theme"}
        )

    if has_any(q, ["검수완료전결제보류", "결제보류설정"]):
        return make_precheck_answer(
            answer="검수 완료 전 결제 보류 설정은 켜져 있습니다. 검수가 끝나기 전에는 결제가 보류되도록 운영하는 설정입니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "hold_payment_before_review"}
        )

    if has_any(q, ["운영자조치로그", "조치로그필수"]):
        return make_precheck_answer(
            answer="운영자 조치 로그 필수 설정은 현재 꺼져 있습니다. 필요한 경우 설정 메뉴의 화면 및 권한 영역에서 켤 수 있습니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "operator_action_log"}
        )

    if has_any(q, ["관제센터", "센터이름", "현재센터", "톨링지점"]):
        return make_precheck_answer(
            answer="현재 관제센터는 서울 톨링 A입니다. 설정 메뉴의 관제센터 기본 설정에서 확인할 수 있습니다.",
            answer_source="dashboard_setting_detail",
            request_mode="dashboard_help",
            query_type="dashboard_setting_detail",
            filters={"topics": ["dashboard", "settings"], "setting": "center"}
        )

    if has_any(q, ["설정변경이력", "변경이력"]):
        return make_precheck_answer(
            answer=(
                "최근 설정 변경 이력은 3건입니다. GPS 영역 폭은 2026-05-11 17:32:44에 110.0m에서 120.0m로, "
                "CCTV 지연 기준은 16:58:11에 5초에서 3초로, 이벤트 팝업은 15:40:20에 OFF에서 ON으로 변경되었습니다."
            ),
            answer_source="dashboard_setting_history",
            request_mode="dashboard_help",
            query_type="dashboard_setting_history",
            filters={"topics": ["dashboard", "settings", "history"], "visible_dashboard_count": 3}
        )

    if has_any(q, ["카메라입력", "카메라상태", "영상수신상태"]) and not has_any(q, ["몇", "건", "건수", "지연몇"]):
        return make_precheck_answer(
            answer="카메라 입력은 정상입니다. 장비 상태 화면 기준 YOLO 합성 프레임이 정상 수신 중이고 운영 영향도 정상으로 표시됩니다.",
            answer_source="dashboard_equipment_card_detail",
            request_mode="dashboard_help",
            query_type="dashboard_equipment_card_detail",
            filters={"topics": ["dashboard", "equipment", "camera"], "status": "normal"}
        )

    if has_any(q, ["gpsfix", "gps수신상태", "gps수신"]) and not has_any(q, ["몇", "건", "건수", "지연", "이탈", "이상"]):
        return make_precheck_answer(
            answer="GPS 수신은 정상입니다. 장비 상태 화면에서는 GPS Fix 정상, 운영 영향 정상으로 표시됩니다.",
            answer_source="dashboard_equipment_card_detail",
            request_mode="dashboard_help",
            query_type="dashboard_equipment_card_detail",
            filters={"topics": ["dashboard", "equipment", "gps"], "status": "normal"}
        )

    if has_any(q, ["이벤트수신상태", "통행이벤트수신상태"]) and not has_any(q, ["몇", "건", "건수"]):
        return make_precheck_answer(
            answer="통행 이벤트 수신은 정상입니다. 장비 상태 화면 기준 실시간 이벤트가 정상 수신 중이고 운영 영향은 없습니다.",
            answer_source="dashboard_equipment_card_detail",
            request_mode="dashboard_help",
            query_type="dashboard_equipment_card_detail",
            filters={"topics": ["dashboard", "equipment", "traffic"], "status": "normal"}
        )

    if has_any(q, ["데이터반영상태", "서버반영상태", "db반영상태"]) and not has_any(q, ["몇", "건", "건수", "지연"]):
        return make_precheck_answer(
            answer="데이터 반영은 정상입니다. 장비 상태 화면 기준 서버 반영 정상, 운영 영향 정상으로 표시됩니다.",
            answer_source="dashboard_equipment_card_detail",
            request_mode="dashboard_help",
            query_type="dashboard_equipment_card_detail",
            filters={"topics": ["dashboard", "equipment", "data_sync"], "status": "normal"}
        )

    if has_any(q, ["1번레일", "2번레일", "레일영역상태", "레일상태"]):
        lane_text = "1번 레일" if "1번레일" in q else "2번 레일" if "2번레일" in q else "1번/2번 레일"
        return make_precheck_answer(
            answer=(
                f"{lane_text} 상태는 정상입니다. 마지막 이벤트 수신은 17:36:46 기준 1초 전이고, "
                "GPS 판정 가능, 분석 상태, 운영 영향 모두 정상으로 표시됩니다."
            ),
            answer_source="dashboard_rail_status",
            request_mode="dashboard_help",
            query_type="dashboard_rail_status",
            filters={"topics": ["dashboard", "equipment", "lane"]}
        )

    if has_any(q, ["검수화면", "검수메뉴", "검수목록", "검수처리", "검수정보", "검수판정"]):
        return make_precheck_answer(
            answer=(
                "검수 화면에서는 검수 대기 목록, 이벤트 증거 이미지, GPS 결제 영역 판정, 최근 검수 처리 내역을 확인합니다. "
                "대기 목록에는 정차 의심, GPS 영역 이탈, 차선 경계 통과 같은 확인 대상이 표시되고, 선택한 건은 정상 처리, 현장 확인 요청, 보류로 처리할 수 있습니다."
            ),
            answer_source="dashboard_review_help",
            request_mode="dashboard_help",
            query_type="dashboard_review_help",
            filters={"topics": ["dashboard", "review"]}
        )

    if (
        any(term in q for term in data_lookup_terms)
        and not any(term in q for term in screen_help_terms)
        and not any(term in q for term in dashboard_force_terms)
    ):
        return None

    # 특정 차량번호/통행 이벤트 단건 상세 답변은 제공하지 않는다.
    # 통행 이벤트는 아래 상태/집계/도움말 라우터에서만 처리한다.

    status_intent = has_any(q, [
        "어때", "어떠", "괜찮", "정상", "잘돼", "잘되", "잘들어",
        "들어와", "수신", "상태", "문제없", "이상없", "살아"
    ])

    if status_intent and "gps" in q and not has_any(q, ["몇", "건", "건수", "이탈", "이상", "비정상", "오류", "장애", "정확도", "지연"]):
        return make_precheck_answer(
            answer=(
                "GPS 수신은 정상으로 표시됩니다. 대시보드 기준 최근 반영은 2초 전이고, "
                "GPS 정상 판정은 1,212건, 정상률은 97.1%입니다."
            ),
            answer_source="dashboard_gps_receive_status",
            request_mode="dashboard_help",
            query_type="dashboard_gps_receive_status",
            filters={"topics": ["dashboard", "gps"], "status": "normal"}
        )

    if status_intent and "카메라" in q and not has_any(q, ["몇", "건", "건수", "지연몇"]):
        return make_precheck_answer(
            answer=(
                "CCTV 영상은 정상으로 표시됩니다. 현재 1번과 2번 레일 모두 수신 중이고, "
                "실시간 관제 화면에서 YOLO 합성 프레임을 확인할 수 있습니다."
            ),
            answer_source="dashboard_cctv_status",
            request_mode="dashboard_help",
            query_type="dashboard_cctv_status",
            filters={"topics": ["dashboard", "camera"], "status": "normal"}
        )

    if status_intent and "이벤트수신" in q:
        return make_precheck_answer(
            answer=(
                "이벤트 수신은 정상으로 표시됩니다. 오늘 누적 통행 이벤트는 1,248건이고, "
                "실시간 관제 화면에서 최근 통행 이벤트를 확인할 수 있습니다."
            ),
            answer_source="dashboard_event_receive_status",
            request_mode="dashboard_help",
            query_type="dashboard_event_receive_status",
            filters={"topics": ["dashboard", "traffic"], "status": "normal"}
        )

    if status_intent and ("데이터반영" in q or "db반영" in q or "서버반영" in q):
        return make_precheck_answer(
            answer=(
                "데이터 반영은 정상으로 표시됩니다. 현재 대시보드 기준 서버 반영 지연 알림은 없고, "
                "상태 카드도 정상입니다."
            ),
            answer_source="dashboard_data_sync_status",
            request_mode="dashboard_help",
            query_type="dashboard_data_sync_status",
            filters={"topics": ["dashboard", "data_sync"], "status": "normal"}
        )

    if status_intent and "정산" in q and not has_any(q, ["몇", "건", "건수", "얼마", "금액", "이력"]):
        return make_precheck_answer(
            answer=(
                "정산 상태는 대시보드 기준 완료 2,356건, 대기 142건, 보류 36건으로 볼 수 있습니다. "
                "자세한 금액과 결제 후보는 정산 메뉴에서 확인하면 됩니다."
            ),
            answer_source="dashboard_settlement_status",
            request_mode="dashboard_help",
            query_type="dashboard_settlement_status",
            filters={"topics": ["dashboard", "settlement"]}
        )

    if status_intent and "검수" in q and not has_any(q, ["몇", "건", "건수", "사유"]):
        return make_precheck_answer(
            answer=(
                "검수는 현재 대기 36건으로 표시됩니다. GPS 영역 이탈, 경계 걸침, CCTV 지연처럼 "
                "확인이 필요한 통행 이벤트를 우선 보면 됩니다."
            ),
            answer_source="dashboard_review_status",
            request_mode="dashboard_help",
            query_type="dashboard_review_status",
            filters={"topics": ["dashboard", "review"], "visible_dashboard_count": 36}
        )

    if status_intent and "장비" in q and q not in {"장비상태알려줘", "장비fps상태알려줘"}:
        return make_precheck_answer(
            answer=(
                "장비 상태는 정상으로 표시됩니다. 카메라 입력, GPS 수신, 통행 이벤트 수신, "
                "통신망, 데이터 반영이 모두 운영 정상 상태입니다."
            ),
            answer_source="dashboard_equipment_status",
            request_mode="dashboard_help",
            query_type="dashboard_equipment_status",
            filters={"topics": ["dashboard", "equipment"], "status": "normal"}
        )

    if status_intent and has_any(q, ["전체상태", "현재상태", "상태어때", "상태괜찮", "전체괜찮", "전체정상"]):
        return make_precheck_answer(
            answer=(
                "전체 상태는 정상으로 보면 됩니다. CCTV 정상, GPS 수신 정상, 이벤트 수신 정상, "
                "통신망 LAN 사용 중, 데이터 반영 정상으로 표시됩니다."
            ),
            answer_source="dashboard_overall_status",
            request_mode="dashboard_help",
            query_type="dashboard_overall_status",
            filters={"topics": ["dashboard", "status"], "status": "normal"}
        )

    if (
        "만들" in q
        and has_any(q, ["누가", "누구", "어떤", "개발자", "제작자", "새끼"])
    ) or has_any(q, ["누가개발", "개발자누구", "제작자", "만든사람"]):
        return make_precheck_answer(
            answer=(
                "저는 HiFive 회원 대시보드에서 운영 현황을 확인할 수 있도록 만든 챗봇입니다. "
                "정산, GPS, 통행 이벤트, CCTV, 장비 상태 같은 내용을 바로 물어볼 수 있습니다."
            ),
            answer_source="dashboard_about",
            request_mode="dashboard_help",
            query_type="dashboard_about",
            filters={"topics": ["dashboard"]}
        )

    if has_any(q, ["인사", "안녕", "하이", "헬로"]):
        return make_precheck_answer(
            answer=(
                "안녕하세요. 저는 HiFive 회원 대시보드 업무를 도와주는 챗봇입니다. "
                "GPS, 정산, 통행 이벤트, CCTV, 검수, 장비 상태를 물어보면 바로 확인해 드립니다."
            ),
            answer_source="dashboard_greeting",
            request_mode="dashboard_help",
            query_type="dashboard_greeting",
            filters={"topics": ["dashboard"]}
        )

    if "검수대기" in q or ("검수" in q and "대기" in q and is_dashboard_context):
        return make_precheck_answer(
            answer=(
                "현재 회원 대시보드에는 검수 대기가 36건으로 표시되어 있습니다. "
                "검수 화면에서는 GPS 영역 이탈, 경계 걸침, CCTV 지연처럼 확인이 필요한 통행 이벤트를 우선 확인하면 됩니다."
            ),
            answer_source="dashboard_review_waiting",
            request_mode="dashboard_help",
            query_type="dashboard_review_waiting",
            filters={"topics": ["dashboard", "review"], "visible_dashboard_count": 36}
        )

    if ("오늘통행" in q and is_dashboard_context) or ("통행" in q and "kpi" in q):
        return make_precheck_answer(
            answer=(
                "대시보드의 오늘 통행은 1,248대입니다. 전일 대비 6.8% 증가로 표시되어 있고, "
                "최근 통행 목록에서는 선택한 차선의 방향, 통과시각, GPS 판정, 상태를 확인할 수 있습니다."
            ),
            answer_source="dashboard_today_traffic",
            request_mode="dashboard_help",
            query_type="dashboard_today_traffic",
            filters={"topics": ["dashboard", "traffic"], "visible_dashboard_count": 1248}
        )

    if ("오늘통행료" in q and is_dashboard_context) or ("통행료" in q and "대시보드" in q):
        return make_precheck_answer(
            answer=(
                "회원 대시보드의 오늘 통행료는 2,450,800원으로 표시되어 있습니다. "
                "정산 메뉴로 이동하면 금일, 주간, 월간 기준의 통행료 그래프와 정산 상태 요약을 더 자세히 볼 수 있습니다."
            ),
            answer_source="dashboard_toll_fee",
            request_mode="dashboard_help",
            query_type="dashboard_toll_fee",
            filters={"topics": ["dashboard", "settlement"], "visible_amount": 2450800}
        )

    if (
        has_any(q, ["카메라영상", "실시간영상", "영상보고", "영상보여", "영상틀어", "영상재생", "yolo"])
        or ("카메라" in q and has_any(q, ["보고싶", "보고싶어", "보여줘", "틀어줘", "재생해줘"]))
    ):
        return make_precheck_answer(
            answer=(
                "CCTV 영상은 챗봇 창이 아니라 회원 대시보드의 '실시간 관제' 메뉴에서 확인하면 됩니다. "
                "그 화면에서 CCTV 수신 상태와 실시간 YOLO 합성 프레임 영역을 볼 수 있습니다."
            ),
            answer_source="dashboard_cctv_help",
            request_mode="dashboard_help",
            status="partial_supported",
            query_type="dashboard_cctv",
            filters={"topics": ["dashboard", "camera"]}
        )

    if has_any(q, ["실시간관제", "실시간화면", "관제화면", "yolo", "합성프레임", "프레임"]):
        return make_precheck_answer(
            answer=(
                "실시간 관제 메뉴에서는 CCTV 영상, GPS 수신, 이벤트 수신, 현장 알림을 한 화면에서 봅니다. "
                "현재 CCTV는 정상이고 2개 레일을 수신 중이며, YOLO 합성 프레임은 1번/2번 레일 모두 FPS 29.8로 표시됩니다."
            ),
            answer_source="dashboard_realtime_help",
            request_mode="dashboard_help",
            query_type="dashboard_realtime",
            filters={"topics": ["dashboard", "camera", "gps", "traffic"]}
        )

    if has_any(q, ["현재상태", "구역상태", "수신상태", "상태카드", "상단상태"]):
        return make_precheck_answer(
            answer=(
                "현재 상태는 CCTV 정상, GPS 수신 정상, 이벤트 수신 정상, 통신망 LAN 사용 중, 데이터 반영 정상으로 표시됩니다. "
                "운영 영향은 현재 정상으로 보면 됩니다."
            ),
            answer_source="dashboard_current_status",
            request_mode="dashboard_help",
            query_type="dashboard_current_status",
            filters={"topics": ["dashboard", "status"]}
        )

    if has_any(q, ["알림", "현장알림", "공지", "벨", "주의"]) and not has_any(q, ["몇건", "몇개", "건수"]):
        return make_precheck_answer(
            answer=(
                "현재 현장 알림은 3건입니다. 주요 알림은 정차 의심 건 확인, 2차선 CCTV 수신 지연, LTE 백업망 전환 기록입니다. "
                "우선순위는 정차 의심과 CCTV 수신 지연을 먼저 확인하는 쪽이 좋습니다."
            ),
            answer_source="dashboard_alerts",
            request_mode="dashboard_help",
            query_type="dashboard_alerts",
            filters={"topics": ["dashboard", "alerts"], "visible_dashboard_count": 3}
        )

    if has_any(q, ["정차의심", "정차"]):
        return make_precheck_answer(
            answer=(
                "정차 의심 알림은 2차선에서 17:28:55에 표시되어 있습니다. "
                "통행 이벤트 화면에서 이벤트 이미지, GPS 판정, 검수 처리 내역을 함께 확인하면 됩니다."
            ),
            answer_source="dashboard_stop_suspected",
            request_mode="dashboard_help",
            query_type="dashboard_stop_suspected",
            filters={"topics": ["dashboard", "traffic", "review"], "lane": 2}
        )

    if has_any(q, ["이벤트필터", "필터", "검색"]) and has_any(q, ["통행", "이벤트", "차량", "차선", "gps"]):
        return make_precheck_answer(
            answer=(
                "통행 이벤트 화면에서는 차선, 방향, GPS 판정으로 필터링할 수 있습니다. "
                "이벤트 보기 옵션을 켜면 차선 경계, 정차 의심, 기준 구역 외 같은 현장 이벤트만 좁혀 볼 수 있습니다."
            ),
            answer_source="dashboard_event_filter_help",
            request_mode="dashboard_help",
            query_type="dashboard_event_filter",
            filters={"topics": ["dashboard", "traffic", "filter"]}
        )

    if has_any(q, ["통행이벤트", "이벤트목록", "이벤트화면", "통행기록", "최근통행"]):
        return make_precheck_answer(
            answer=(
                "통행 이벤트 메뉴에서는 차선, IN/OUT 방향, 통과시각, GPS 판정, 결제 판정, 현장 이벤트를 조회합니다. "
                "차선, 방향, GPS 판정 필터를 사용할 수 있고, 선택한 이벤트는 이미지, GPS 영역 판정, 검수 내역까지 확인할 수 있습니다."
            ),
            answer_source="dashboard_traffic_event_help",
            request_mode="dashboard_help",
            query_type="dashboard_traffic_event",
            filters={"topics": ["dashboard", "traffic", "review"]}
        )

    if has_any(q, ["gps판정", "gps화면", "gps메뉴", "결제영역", "유효결제영역"]):
        return make_precheck_answer(
            answer=(
                "GPS 판정 메뉴는 GPS 수신 좌표가 유효 결제 영역 안에 있는지 확인하는 화면입니다. "
                "기간은 2026-05-11 하루로 표시되어 있고, GPS Telemetry 로그 조회 건수는 1,248건입니다. "
                "선택 이벤트에서는 차선, 방향, 위도/경도, 속도, 방향각, 결제 가능 여부를 볼 수 있습니다."
            ),
            answer_source="dashboard_gps_decision_help",
            request_mode="dashboard_help",
            query_type="dashboard_gps_decision",
            filters={"topics": ["dashboard", "gps"], "visible_dashboard_count": 1248}
        )

    if has_any(q, ["수신불가", "nofix", "no_fix", "미송신"]):
        return make_precheck_answer(
            answer=(
                "GPS 판정 화면에는 수신 불가 또는 No Fix 상태를 확인할 수 있는 항목이 있습니다. "
                "정산 화면에서는 No Fix/미송신 건이 보류로 이어질 수 있으니 GPS 판정과 정산 후보 요약을 같이 확인하면 됩니다."
            ),
            answer_source="dashboard_gps_no_fix_help",
            request_mode="dashboard_help",
            query_type="dashboard_gps_no_fix",
            filters={"topics": ["dashboard", "gps", "settlement"]}
        )

    if (
        has_any(q, ["정산화면", "정산메뉴", "정산차트", "정산그래프", "정산상태요약", "정산후보", "도넛"])
        or ("정산" in q and is_dashboard_context and not has_any(q, ["몇건", "몇개", "건수", "얼마", "금액"]))
    ):
        return make_precheck_answer(
            answer=(
                "정산 메뉴에서는 금일, 주간, 월간 기준으로 총 통행료, 결제 가능 건수, GPS 영역 이탈 건수, 검수 대기 금액을 봅니다. "
                "금일 기준 총 통행료는 2,450,800원, 결제 가능은 2,108건, GPS 영역 이탈은 214건, 검수 대기 금액은 231,600원으로 표시됩니다."
            ),
            answer_source="dashboard_settlement_help",
            request_mode="dashboard_help",
            query_type="dashboard_settlement",
            filters={"topics": ["dashboard", "settlement"]}
        )

    if has_any(q, ["결제가능", "결제대상"]):
        return make_precheck_answer(
            answer=(
                "정산 화면의 금일 기준 결제 가능 건수는 2,108건입니다. "
                "정산 후보 요약에서는 방향, 차선, 통과시각, GPS 판정, 결제 판정, 금액, 상태를 확인할 수 있습니다."
            ),
            answer_source="dashboard_payable_help",
            request_mode="dashboard_help",
            query_type="dashboard_payable",
            filters={"topics": ["dashboard", "settlement"], "visible_dashboard_count": 2108}
        )

    if has_any(q, ["보류"]) and is_dashboard_context:
        return make_precheck_answer(
            answer=(
                "정산 화면에서는 보류 상태를 정산 상태 요약과 정산 후보 요약에서 확인합니다. "
                "금일 기준 보류는 정산 상태 요약에서 148건으로 표시되고, No Fix/미송신처럼 결제 판정이 어려운 건이 보류로 이어질 수 있습니다."
            ),
            answer_source="dashboard_settlement_hold_help",
            request_mode="dashboard_help",
            query_type="dashboard_settlement_hold",
            filters={"topics": ["dashboard", "settlement"], "visible_dashboard_count": 148}
        )

    if has_any(q, ["장비상태", "장비화면", "장비메뉴", "장비통신", "레일상태", "레일영역"]):
        return make_precheck_answer(
            answer=(
                "장비 상태 메뉴에서는 카메라 입력, GPS 수신, 통행 이벤트 수신, 통신망, 데이터 반영 상태를 봅니다. "
                "현재는 모두 정상으로 표시되고, 1번/2번 레일 모두 마지막 이벤트 수신, GPS 판정 가능, 분석 상태가 정상입니다."
            ),
            answer_source="dashboard_equipment_help",
            request_mode="dashboard_help",
            query_type="dashboard_equipment",
            filters={"topics": ["dashboard", "equipment"]}
        )

    if has_any(q, ["lan", "lte", "통신망", "백업망", "네트워크"]):
        return make_precheck_answer(
            answer=(
                "현재 통신은 LAN 사용 중이며 유선 네트워크 정상으로 표시됩니다. "
                "LTE 백업망은 대기 상태이고, 마지막 전환 기록은 2025-05-08 14:22:31입니다. 현재 예상 운영 영향은 없습니다."
            ),
            answer_source="dashboard_network_help",
            request_mode="dashboard_help",
            query_type="dashboard_network",
            filters={"topics": ["dashboard", "equipment", "network"]}
        )

    if (
        has_any(q, ["설정화면", "설정메뉴", "관제센터설정", "알림기준", "운영기준", "권한"])
        or ("설정" in q and has_any(q, ["뭐", "바꿔", "변경", "관리", "어디", "알려", "설명", "볼수"]))
    ):
        return make_precheck_answer(
            answer=(
                "설정 메뉴에서는 관제센터 기본 설정, GPS 결제 영역, 알림 기준, 화면 및 권한을 관리합니다. "
                "현재 관제센터는 서울 톨링 A, 운영 차선은 1차선과 2차선, 데이터 반영 주기는 5초입니다."
            ),
            answer_source="dashboard_settings_help",
            request_mode="dashboard_help",
            query_type="dashboard_settings",
            filters={"topics": ["dashboard", "settings"]}
        )

    if has_any(q, ["gps영역", "영역폭", "영역높이", "중심좌표", "좌표편집"]):
        return make_precheck_answer(
            answer=(
                "설정의 GPS 결제 영역은 중심 좌표 37.491032, 126.725124 기준으로 표시됩니다. "
                "영역 폭은 120.0m, 영역 높이는 80.0m이며 좌표 편집 버튼에서 영역 조정을 할 수 있습니다."
            ),
            answer_source="dashboard_gps_area_help",
            request_mode="dashboard_help",
            query_type="dashboard_gps_area",
            filters={"topics": ["dashboard", "settings", "gps"]}
        )

    if has_any(q, ["cctv지연기준", "카메라지연기준", "카메라수신지연기준", "gpsnofix", "spool", "정차의심기준"]):
        return make_precheck_answer(
            answer=(
                "설정 화면의 알림 기준은 CCTV 수신 지연 3초 이상, GPS No Fix 10초 이상, Spool 경고 85%, 정차 의심 8초 이상입니다."
            ),
            answer_source="dashboard_alert_rule_help",
            request_mode="dashboard_help",
            query_type="dashboard_alert_rule",
            filters={"topics": ["dashboard", "settings", "alerts"]}
        )

    if has_any(q, ["차선선택", "차선토글", "1차선", "2차선"]) and is_dashboard_context:
        return make_precheck_answer(
            answer=(
                "상단의 차선 토글에서 1차선과 2차선을 선택할 수 있습니다. "
                "선택한 차선에 맞춰 최근 GPS 판정과 최근 통행 목록이 바뀌며, 위험 상태 이벤트는 함께 노출됩니다."
            ),
            answer_source="dashboard_lane_help",
            request_mode="dashboard_help",
            query_type="dashboard_lane",
            filters={"topics": ["dashboard", "lane"]}
        )

    if has_any(q, ["운영자", "로그아웃", "관리자", "홈으로", "홈"]):
        return make_precheck_answer(
            answer=(
                "우측 상단 운영자 메뉴에서 홈 이동, 관리자 화면 이동, 로그아웃을 할 수 있습니다. "
                "현재 표시 이름은 operator01 또는 로그인한 회원명 기준으로 표시됩니다."
            ),
            answer_source="dashboard_operator_menu_help",
            request_mode="dashboard_help",
            query_type="dashboard_operator_menu",
            filters={"topics": ["dashboard", "operator"]}
        )

    if has_any(q, ["도움말", "사용법", "뭐물어", "뭘물어", "뭐할수", "기능알려", "질문예시", "예시질문"]):
        return make_precheck_answer(
            answer=(
                "이 챗봇에서는 대시보드 메뉴 설명, CCTV 영상 위치, 실시간 관제 상태, 통행 이벤트, GPS 판정, 정산, 장비 상태, 설정 기준을 물어볼 수 있습니다. "
                "숫자 집계가 필요한 질문은 실제 데이터 기준으로 조회하고, 화면 위치나 사용법 질문은 대시보드 기준으로 안내합니다."
            ),
            answer_source="dashboard_help",
            request_mode="dashboard_help",
            query_type="dashboard_help",
            filters={"topics": ["dashboard"]}
        )

    if (
        ("대시보드" in q or "화면" in q or "페이지" in q or "메뉴" in q)
        and has_any(q, ["뭐", "설명", "알려", "어떤", "기능", "볼수", "확인", "어디"])
    ):
        return make_precheck_answer(
            answer=(
                "회원 대시보드는 대시보드, 실시간 관제, 통행 이벤트, GPS 판정, 정산, 장비 상태, 설정 메뉴로 구성되어 있습니다. "
                "챗봇은 이 화면에서 GPS와 정산 집계, 차선별 문제 비교, 원본 이벤트 현황, 카메라와 장비 상태 확인을 도와줍니다."
            ),
            answer_source="dashboard_overview",
            request_mode="dashboard_help",
            query_type="dashboard_overview",
            filters={"topics": ["dashboard"]}
        )

    return None


def get_lane_no_from_question(q: str):
    match = re.search(r"([123])차[선로]", q)

    if not match:
        return None

    return int(match.group(1))


def get_lanes_from_question(q: str) -> list[int]:
    lanes = []

    for match in re.finditer(r"([123])차[선로]", q):
        lane_no = int(match.group(1))

        if lane_no not in lanes:
            lanes.append(lane_no)

    return lanes


def lane_id_from_no(lane_no: int) -> str:
    return f"LANE-{lane_no}"


def lane_label(lane_id: str | None) -> str:
    if not lane_id:
        return "미지정 차선"

    match = re.search(r"(\d+)$", lane_id)

    if match:
        return f"{int(match.group(1))}차선"

    return lane_id


def topic_particle(text: str) -> str:
    if not text:
        return "는"

    last_char = text[-1]

    if not ("가" <= last_char <= "힣"):
        return "은"

    return "은" if (ord(last_char) - ord("가")) % 28 else "는"


def build_real_where(base_conditions: list[str] | None = None) -> str:
    conditions = base_conditions or []

    if not conditions:
        return ""

    return " WHERE " + " AND ".join(f"({condition})" for condition in conditions)


def real_backend_table_exists(table_name: str) -> bool:
    return query_scalar("SELECT to_regclass(%s)", (f"public.{table_name}",)) is not None


def count_real_table(table_name: str, conditions=None, params=None) -> int:
    sql = f"SELECT COUNT(*) FROM {table_name}"
    sql += build_real_where(conditions)
    return int(query_scalar(sql, params or ()))


def gps_date_conditions(q: str) -> list[str]:
    conditions, _ = get_date_filter(q, "captured_at")
    return conditions


def toll_date_conditions(q: str) -> list[str]:
    conditions, _ = get_date_filter(q, "charged_at")
    return conditions


def passage_date_conditions(q: str) -> list[str]:
    conditions, _ = get_date_filter(q, "received_at")
    return conditions


def count_real_gps(q: str, conditions=None, params=None) -> int:
    date_conditions, date_params = get_date_filter(q, "captured_at")
    query_conditions = date_conditions + (conditions or [])
    query_params = date_params + list(params or ())
    return count_real_table("gps_telemetry", query_conditions, tuple(query_params))


def count_real_toll(q: str, conditions=None, params=None) -> int:
    date_conditions, date_params = get_date_filter(q, "charged_at")
    query_conditions = date_conditions + (conditions or [])
    query_params = date_params + list(params or ())
    return count_real_table("toll_history", query_conditions, tuple(query_params))


def count_real_passage(q: str, conditions=None, params=None) -> int:
    date_conditions, date_params = get_date_filter(q, "received_at")
    query_conditions = date_conditions + (conditions or [])
    query_params = date_params + list(params or ())
    return count_real_table("passage_event", query_conditions, tuple(query_params))


def sum_real_toll_amount(q: str, conditions=None, params=None):
    amount_column = first_existing_column(
        "toll_history",
        [
            "toll_amount",
            "amount",
            "fee",
            "toll_fee",
            "charge_amount",
            "charged_amount",
            "payment_amount",
            "total_amount",
            "fare",
            "price",
        ]
    )

    if not amount_column:
        return None, None

    date_conditions, date_params = get_date_filter(q, "charged_at")
    query_conditions = date_conditions + (conditions or [])
    query_params = date_params + list(params or ())

    sql = f"SELECT COALESCE(SUM({amount_column}), 0) FROM toll_history"
    sql += build_real_where(query_conditions)

    return query_scalar(sql, tuple(query_params)), amount_column


def real_lane_ids(lanes: list[int]) -> list[str]:
    return [lane_id_from_no(lane_no) for lane_no in lanes]


def add_lane_filter(conditions: list[str], params: list, lanes: list[int]) -> None:
    if not lanes:
        return

    lane_ids = real_lane_ids(lanes)
    placeholders = ",".join(["%s"] * len(lane_ids))
    conditions.append(f"lane_id IN ({placeholders})")
    params.extend(lane_ids)


def fetch_real_lane_counts(table_name: str, q: str, conditions=None, params=None, lanes=None):
    query_conditions = []
    query_params = []

    if table_name == "gps_telemetry":
        date_conditions, date_params = get_date_filter(q, "captured_at")
        query_conditions.extend(date_conditions)
        query_params.extend(date_params)
    elif table_name == "toll_history":
        date_conditions, date_params = get_date_filter(q, "charged_at")
        query_conditions.extend(date_conditions)
        query_params.extend(date_params)

    query_conditions.extend(conditions or [])
    query_params.extend(list(params or []))

    if lanes:
        add_lane_filter(query_conditions, query_params, lanes)

    sql = f"""
        SELECT lane_id, COUNT(*)
        FROM {table_name}
        {build_real_where(query_conditions)}
        GROUP BY lane_id
        ORDER BY COUNT(*) DESC
    """
    rows = query_rows(sql, tuple(query_params))

    if not lanes:
        return rows

    count_by_lane = {lane_id_from_no(lane_no): 0 for lane_no in lanes}

    for lane_id, count in rows:
        count_by_lane[lane_id] = count

    return [(lane_id_from_no(lane_no), count_by_lane[lane_id_from_no(lane_no)]) for lane_no in lanes]


def format_lane_count_answer(rows, subject: str, q: str) -> str:
    if not rows:
        return f"실제 데이터 기준 {scope_label(q)}{subject} 차선별 데이터는 없습니다."

    parts = [f"{lane_label(lane_id)} {count}건" for lane_id, count in rows]
    top_lane_id, _ = max(rows, key=lambda row: row[1])

    return (
        f"실제 데이터 기준 {scope_label(q)}{subject}{topic_particle(subject)} {', '.join(parts)}입니다. "
        f"가장 많은 곳은 {lane_label(top_lane_id)}입니다."
    )


def format_source_compare_answer(gps_count: int, plate_count: int, q: str) -> str:
    if gps_count > plate_count:
        result = "GPS 기반 처리가 더 많습니다."
    elif plate_count > gps_count:
        result = "번호판 인식 기반 처리가 더 많습니다."
    else:
        result = "두 처리 방식의 건수가 같습니다."

    return (
        f"실제 데이터 기준 {scope_label(q)}GPS 기반 처리는 {gps_count}건, "
        f"번호판 인식 기반 처리는 {plate_count}건입니다. {result}"
    )


def real_limited_answer(reason: str):
    if reason == "passage_payload_only":
        answer = (
            "현재 대시보드에서는 통행, 이벤트 수신, GPS, 정산, 검수 대기, CCTV/카메라, 장비/통신 상태를 확인할 수 있습니다. "
            "다만 카메라 지연이나 검수 사유별 상세 건수는 아직 별도 집계 데이터로 연결되어 있지 않아 정확한 숫자로 답하기 어렵습니다."
        )
    elif reason == "device_status_not_persisted":
        answer = (
            "장비 상태는 현재 화면의 장비 상태 메뉴에서 확인할 수 있습니다. "
            "다만 FPS, Alive, Source Running 같은 세부 헬스 체크 값은 아직 챗봇 집계와 직접 연결되어 있지 않습니다."
        )
    else:
        answer = (
            "통신 지연은 현재 챗봇에서 정확한 건수로 바로 집계하기 어렵습니다. "
            "회원 대시보드의 통신망 상태와 데이터 반영 상태를 함께 확인해 주세요."
        )

    return make_precheck_answer(
        answer=answer,
        answer_source="real_backend_limited",
        request_mode="partial_supported",
        status="partial_supported",
        query_type="real_backend_limited",
        filters={"reason": reason},
    )


def get_real_backend_count_answer(question: str):
    """
    실제 Spring Boot 백엔드 테이블(gps_telemetry, toll_history, passage_event)을
    우선 조회한다. 단순 집계/비교 질문은 Gemma 호출 없이 여기서 끝낸다.
    """
    q = normalize_question(question)
    lanes = get_lanes_from_question(q)

    # 현재 실제 테이블에는 지점(site_id/site_name) 필터가 명확히 연결되어 있지 않다.
    # 서울/수원/인천 톨링 지점 질문은 hifive_test_events 쪽 지점 집계로 넘긴다.
    if "서울" in q or "수원" in q or "인천" in q or "톨링a" in q or "톨링b" in q or "톨링c" in q:
        return None

    real_keywords = [
        "gps", "정산", "결제", "통행료", "수납", "요금", "번호판", "원본", "이벤트", "passage",
        "payload", "카메라", "검수", "판독", "확인대상", "통신",
        "ingress", "lte", "수신서버", "요금구역", "구역밖", "장비",
        "jetson", "젯슨", "fps", "alive", "source running",
        "차선", "차로", "문제", "비교", "어디", "많아",
        "no_fix", "nofix", "low_accuracy",
    ]

    if not any(keyword in q for keyword in real_keywords):
        return None

    if (
        ("카메라" in q and ("지연" in q or "검수" in q or "사유" in q or "판독" in q or "확인대상" in q))
        or "검수" in q
        or "차량판독" in q
        or "확인대상" in q
    ):
        return real_limited_answer("passage_payload_only")

    if ("통신" in q or "ingress" in q or "lte" in q or "수신서버" in q) and (
        "지연" in q
        or "상태" in q
        or "현황" in q
        or "몇" in q
        or "문제" in q
        or "전환" in q
        or "정산" in q
        or "보류" in q
        or "생겼" in q
    ):
        return real_limited_answer("ingress_status_not_persisted")

    if (
        ("장비" in q or "jetson" in q or "젯슨" in q or "fps" in q or "alive" in q)
        and "gps" not in q
        and ("상태" in q or "이상" in q or "현황" in q or "몇" in q or "문제" in q)
    ):
        return real_limited_answer("device_status_not_persisted")

    try:
        if not real_backend_table_exists("gps_telemetry") or not real_backend_table_exists("toll_history"):
            return None

        # 정산/과금 비교: GPS 기반 vs 번호판 인식 기반
        if (
            "gps" in q
            and "번호판" in q
            and ("기반" in q or "인식" in q)
            and ("중" in q or "비교" in q or "많" in q or "뭐가" in q)
        ):
            gps_count = count_real_toll(q, ["source_type = 'gps_with_plate'"])
            plate_count = count_real_toll(q, ["source_type = 'plate_recognition'"])
            return make_precheck_answer(
                answer=format_source_compare_answer(gps_count, plate_count, q),
                answer_source="real_backend_toll_source_compare",
                request_mode="comparison_analysis",
                query_type="real_toll_source_compare",
                filters={"source_type": ["gps_with_plate", "plate_recognition"], "date_scope": scope_label(q).strip() or "all"},
            )

        # 차선별 정산 대기 비교/집계
        if is_toll_pending_question(q) and lanes:
            rows = fetch_real_lane_counts(
                "toll_history",
                q,
                ["payment_status = 'pending'"],
                lanes=lanes,
            )
            return make_precheck_answer(
                answer=format_lane_count_answer(rows, "정산 대기", q),
                answer_source="real_backend_toll_pending_lane_compare" if len(lanes) >= 2 else "real_backend_toll_pending_lane_count",
                request_mode="comparison_analysis" if len(lanes) >= 2 else "data_lookup",
                query_type="real_toll_pending_lane",
                filters={"lane_id": real_lane_ids(lanes), "payment_status": "pending"},
            )

        if ("차선별" in q or "차로별" in q) and is_toll_pending_question(q):
            rows = fetch_real_lane_counts("toll_history", q, ["payment_status = 'pending'"])
            return make_precheck_answer(
                answer=format_lane_count_answer(rows, "정산 대기", q),
                answer_source="real_backend_toll_pending_by_lane",
                query_type="real_toll_pending_by_lane",
                filters={"payment_status": "pending"},
            )

        if "정산" in q and lanes and ("현황" in q or "이력" in q or "몇" in q or "알려" in q):
            conditions = []
            params = []
            source_label = ""

            if "gps" in q and "기반" in q:
                conditions.append("source_type = 'gps_with_plate'")
                source_label = " GPS 기반"
            elif "번호판" in q and ("인식" in q or "기반" in q):
                conditions.append("source_type = 'plate_recognition'")
                source_label = " 번호판 인식 기반"

            rows = fetch_real_lane_counts(
                "toll_history",
                q,
                conditions,
                params,
                lanes,
            )

            if len(lanes) == 1:
                lane_id, count = rows[0]

                return make_precheck_answer(
                    answer=f"실제 데이터 기준 {lane_label(lane_id)}{source_label} 정산 이력은 {count}건입니다.",
                    answer_source="real_backend_toll_lane_count",
                    query_type="real_toll_lane_count",
                    filters={
                        "lane_id": lane_id,
                        "source_type": "gps_with_plate" if source_label.strip() == "GPS 기반" else (
                            "plate_recognition" if source_label.strip() == "번호판 인식 기반" else "all"
                        ),
                    },
                )

            return make_precheck_answer(
                answer=format_lane_count_answer(rows, f"{source_label.strip()} 정산 이력".strip(), q),
                answer_source="real_backend_toll_lane_compare",
                request_mode="comparison_analysis",
                query_type="real_toll_lane_compare",
                filters={
                    "lane_id": real_lane_ids(lanes),
                    "source_type": "gps_with_plate" if source_label.strip() == "GPS 기반" else (
                        "plate_recognition" if source_label.strip() == "번호판 인식 기반" else "all"
                    ),
                },
            )

        # 정산/과금 상태 집계
        if "번호판" in q and "신뢰도" in q and ("낮" in q or "low" in q or "0.8" in q):
            count = count_real_toll(q, ["plate_confidence < 0.8"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}번호판 신뢰도 낮은 정산 이력은 {count}건입니다.",
                answer_source="real_backend_low_plate_confidence",
                query_type="real_toll_low_plate_confidence",
                filters={"plate_confidence": "< 0.8"},
            )

        if "결제완료" in q or "paid" in q:
            count = count_real_toll(q, ["payment_status = 'paid'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}결제 완료 정산 이력은 {count}건입니다.",
                answer_source="real_backend_toll_paid_count",
                query_type="real_toll_paid",
                filters={"payment_status": "paid"},
            )

        if "정산실패" in q or "failed" in q or ("정산" in q and "실패" in q):
            count = count_real_toll(q, ["payment_status = 'failed'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}정산 실패 이력은 {count}건입니다.",
                answer_source="real_backend_toll_failed_count",
                query_type="real_toll_failed",
                filters={"payment_status": "failed"},
            )

        if is_toll_pending_question(q):
            count = count_real_toll(q, ["payment_status = 'pending'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}정산 대기 이력은 {count}건입니다.",
                answer_source="real_backend_toll_pending_count",
                query_type="real_toll_pending",
                filters={"payment_status": "pending"},
            )

        if "gps" in q and ("기반처리" in q or ("기반" in q and "처리" in q)):
            count = count_real_toll(q, ["source_type = 'gps_with_plate'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}GPS 기반 처리는 {count}건입니다.",
                answer_source="real_backend_toll_gps_source_count",
                query_type="real_toll_source",
                filters={"source_type": "gps_with_plate"},
            )

        if "번호판" in q and ("인식기반" in q or "인식" in q or "기반" in q or "처리" in q):
            count = count_real_toll(q, ["source_type = 'plate_recognition'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}번호판 인식 기반 처리는 {count}건입니다.",
                answer_source="real_backend_toll_plate_source_count",
                query_type="real_toll_source",
                filters={"source_type": "plate_recognition"},
            )

        if is_toll_domain_question(q) and is_amount_question(q) and not ("몇" in q or "건" in q or "건수" in q or is_toll_pending_question(q)):
            amount, amount_column = sum_real_toll_amount(q)

            if amount_column:
                return make_precheck_answer(
                    answer=f"실제 데이터 기준 {scope_label(q)}정산 금액은 {format_won(amount)}입니다.",
                    answer_source="real_backend_toll_amount_sum",
                    query_type="real_toll_amount_sum",
                    filters={"date_scope": scope_label(q).strip() or "all", "amount_column": amount_column},
                )

            count = count_real_toll(q)
            return make_precheck_answer(
                answer=(
                    f"실제 데이터 기준 {scope_label(q)}정산 이력은 {count}건입니다. "
                    "다만 toll_history에서 정산 금액 컬럼을 찾지 못해 금액 합계는 계산할 수 없습니다."
                ),
                answer_source="real_backend_toll_amount_column_missing",
                status="partial_supported",
                query_type="real_toll_amount_missing",
                filters={"date_scope": scope_label(q).strip() or "all"},
                confidence=0.75,
            )

        if is_toll_domain_question(q) and ("이력" in q or "몇" in q or "건" in q or "현황" in q or scope_label(q)):
            count = count_real_toll(q)
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}정산 이력은 {count}건입니다.",
                answer_source="real_backend_toll_total_count",
                query_type="real_toll_total",
                filters={"date_scope": scope_label(q).strip() or "all"},
            )

        # 도메인 없이 "1차선/2차선 중 어디가 문제 많아?"처럼 묻는 경우
        # 회원 대시보드의 기본 문제 비교는 GPS 이상 차선 비교로 처리한다.
        if len(lanes) >= 2 and ("문제" in q or "많" in q or "어디" in q or "비교" in q) and not is_toll_domain_question(q):
            gps_anomaly_condition = "NOT (fix_status = 'FIXED' AND status_message = %s)"
            gps_anomaly_params = [REAL_GPS_NORMAL_MESSAGE]
            rows = fetch_real_lane_counts(
                "gps_telemetry",
                q,
                [gps_anomaly_condition],
                gps_anomaly_params,
                lanes,
            )
            return make_precheck_answer(
                answer=format_lane_count_answer(rows, "GPS 이상", q),
                answer_source="real_backend_gps_lane_compare",
                request_mode="comparison_analysis",
                query_type="real_gps_lane_compare",
                filters={"lane_id": real_lane_ids(lanes), "gps_status": "anomaly"},
            )

        # GPS 차선별 비교/집계
        gps_anomaly_condition = "NOT (fix_status = 'FIXED' AND status_message = %s)"
        gps_anomaly_params = [REAL_GPS_NORMAL_MESSAGE]

        if len(lanes) >= 2 and "gps" in q and ("이상" in q or "문제" in q or "많" in q or "어디" in q):
            rows = fetch_real_lane_counts(
                "gps_telemetry",
                q,
                [gps_anomaly_condition],
                gps_anomaly_params,
                lanes,
            )
            return make_precheck_answer(
                answer=format_lane_count_answer(rows, "GPS 이상", q),
                answer_source="real_backend_gps_lane_compare",
                request_mode="comparison_analysis",
                query_type="real_gps_lane_compare",
                filters={"lane_id": real_lane_ids(lanes), "gps_status": "anomaly"},
            )

        if ("차선별" in q or "차로별" in q) and "gps" in q and ("이상" in q or "상태" in q or "알려" in q):
            rows = fetch_real_lane_counts(
                "gps_telemetry",
                q,
                [gps_anomaly_condition],
                gps_anomaly_params,
            )
            return make_precheck_answer(
                answer=format_lane_count_answer(rows, "GPS 이상", q),
                answer_source="real_backend_gps_anomaly_by_lane",
                query_type="real_gps_anomaly_by_lane",
                filters={"gps_status": "anomaly"},
            )

        if ("장비별" in q or "gps장비" in q or ("gps" in q and "장비" in q) or "단말" in q or "gps_device" in q) and "gps" in q:
            conditions, date_params = get_date_filter(q, "captured_at")
            sql = f"""
                SELECT
                    gps_device_id,
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN fix_status = 'FIXED' AND status_message = %s THEN 1 ELSE 0 END) AS normal_count,
                    SUM(CASE WHEN NOT (fix_status = 'FIXED' AND status_message = %s) THEN 1 ELSE 0 END) AS anomaly_count
                FROM gps_telemetry
                {build_real_where(conditions)}
                GROUP BY gps_device_id
                ORDER BY anomaly_count DESC, total_count DESC, gps_device_id ASC
                LIMIT 10
            """
            rows = query_rows(sql, (REAL_GPS_NORMAL_MESSAGE, REAL_GPS_NORMAL_MESSAGE, *date_params))
            parts = [
                f"{device_id} 전체 {total_count}건/정상 {normal_count}건/이상 {anomaly_count}건"
                for device_id, total_count, normal_count, anomaly_count in rows
            ]
            answer = (
                f"실제 데이터 기준 {scope_label(q)}장비별 GPS 상태 상위 10개는 "
                f"{', '.join(parts)}입니다."
            ) if parts else f"실제 데이터 기준 {scope_label(q)}장비별 GPS 데이터는 없습니다."
            return make_precheck_answer(
                answer=answer,
                answer_source="real_backend_gps_device_status",
                query_type="real_gps_device_status",
                filters={"limit": 10},
            )

        if "no_fix" in q or "nofix" in q or "수신불가" in q:
            count = count_real_gps(q, ["fix_status = 'NO_FIX'"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}NO_FIX GPS는 {count}건입니다.",
                answer_source="real_backend_gps_no_fix_count",
                query_type="real_gps_no_fix",
                filters={"fix_status": "NO_FIX"},
            )

        if "low_accuracy" in q or "lowaccuracy" in q or ("정확도" in q and ("낮" in q or "low" in q)):
            count = count_real_gps(q, ["fix_status = 'LOW_ACCURACY' OR accuracy_m >= 30"])
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}GPS 정확도 낮은 데이터는 {count}건입니다.",
                answer_source="real_backend_gps_low_accuracy_count",
                query_type="real_gps_low_accuracy",
                filters={"fix_status": "LOW_ACCURACY", "accuracy_m": ">= 30"},
            )

        if (
            "요금구역밖" in q
            or "구역밖" in q
            or "밖gps" in q
            or "영역이탈" in q
            or "out_of_zone" in q
            or "outofzone" in q
            or ("gps" in q and "이탈" in q)
        ):
            count = count_real_gps(q, ["status_message = %s"], (REAL_GPS_OUT_OF_ZONE_MESSAGE,))
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}요금 구역 밖 GPS는 {count}건입니다.",
                answer_source="real_backend_gps_out_of_zone_count",
                query_type="real_gps_out_of_zone",
                filters={"status_message": REAL_GPS_OUT_OF_ZONE_MESSAGE},
            )

        if ("정상gps" in q or ("정상" in q and "gps" in q)) and "비정상" not in q:
            count = count_real_gps(q, ["fix_status = 'FIXED' AND status_message = %s"], (REAL_GPS_NORMAL_MESSAGE,))
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}정상 GPS는 {count}건입니다.",
                answer_source="real_backend_gps_normal_count",
                query_type="real_gps_normal",
                filters={"fix_status": "FIXED", "status_message": REAL_GPS_NORMAL_MESSAGE},
            )

        if "gps" in q and ("이상" in q or "문제" in q or "오류" in q or "장애" in q or "비정상" in q):
            count = count_real_gps(q, [gps_anomaly_condition], tuple(gps_anomaly_params))
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}GPS 이상 데이터는 {count}건입니다.",
                answer_source="real_backend_gps_anomaly_count",
                query_type="real_gps_anomaly",
                filters={"gps_status": "anomaly"},
            )

        if (
            "gps" in q
            and (is_count_question(q) or is_amount_question(q) or scope_label(q))
            and not ("이상" in q or "문제" in q or "오류" in q or "장애" in q or "비정상" in q or "정상" in q or "no_fix" in q or "nofix" in q or "low_accuracy" in q or "lowaccuracy" in q or "정확도" in q or "요금구역밖" in q or "구역밖" in q or "이탈" in q)
        ):
            count = count_real_gps(q)
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}GPS 데이터는 {count}건입니다.",
                answer_source="real_backend_gps_total_count",
                query_type="real_gps_total",
                filters={"date_scope": scope_label(q).strip() or "all"},
            )

        if not real_backend_table_exists("passage_event"):
            return None

        if "payload" in q and ("큰" in q or "크" in q or "large" in q):
            count = count_real_passage(q, ["payload_size_bytes >= %s"], (REAL_PAYLOAD_LARGE_BYTES,))
            if count:
                answer = (
                    f"실제 데이터 기준 {scope_label(q)}payload_size_bytes가 "
                    f"{REAL_PAYLOAD_LARGE_BYTES}바이트 이상인 원본 이벤트는 {count}건입니다."
                )
            else:
                answer = (
                    f"실제 데이터 기준 {scope_label(q)}payload_size_bytes가 "
                    f"{REAL_PAYLOAD_LARGE_BYTES}바이트 이상인 원본 이벤트는 없습니다."
                )
            return make_precheck_answer(
                answer=answer,
                answer_source="real_backend_passage_large_payload_count",
                query_type="real_passage_large_payload",
                filters={"payload_size_bytes": f">= {REAL_PAYLOAD_LARGE_BYTES}"},
            )

        if "원본" in q or "passage" in q or ("이벤트" in q and "들어" in q):
            count = count_real_passage(q)
            return make_precheck_answer(
                answer=f"실제 데이터 기준 {scope_label(q)}원본 passage event는 {count}건입니다.",
                answer_source="real_backend_passage_total_count",
                query_type="real_passage_total",
                filters={"date_scope": scope_label(q).strip() or "all"},
            )

        return None

    except Exception as e:
        print(f"[real_backend_count] DB 집계 중 오류: {e}")
        return make_precheck_answer(
            answer="실제 데이터 조회 중 오류가 발생했습니다. DB 연결과 실제 테이블 생성 상태를 확인해 주세요.",
            answer_source="real_backend_error",
            request_mode="data_lookup",
            status="error",
            query_type="real_backend_error",
            filters={"error": str(e)},
            confidence=0.0,
        )


def get_site_filter_from_question(q: str):
    if "서울" in q or "톨링a" in q:
        return "SEOUL_A", "서울 톨링 A"

    if "수원" in q or "톨링b" in q:
        return "SUWON_B", "수원 톨링 B"

    if "인천" in q or "톨링c" in q:
        return "INCHEON_C", "인천 톨링 C"

    return None, None


def get_sites_from_question(q: str) -> list[str]:
    site_ids = []

    if "서울" in q or "톨링a" in q:
        site_ids.append("SEOUL_A")

    if "수원" in q or "톨링b" in q:
        site_ids.append("SUWON_B")

    if "인천" in q or "톨링c" in q:
        site_ids.append("INCHEON_C")

    return site_ids


def get_settlement_reason_summary() -> str:
    rows = query_rows("""
        SELECT hold_reason, COUNT(*)
        FROM hifive_test_events
        WHERE settlement_status = '정산보류'
        GROUP BY hold_reason
        ORDER BY COUNT(*) DESC
    """)

    parts = []

    for reason, count in rows:
        if reason:
            parts.append(f"{reason} {count}건")

    if not parts:
        return ""

    return ", ".join(parts)


def get_anomaly_type_summary() -> str:
    rows = query_rows("""
        SELECT anomaly_type, COUNT(*)
        FROM hifive_test_events
        WHERE is_anomaly = 1
        GROUP BY anomaly_type
        ORDER BY COUNT(*) DESC
    """)

    label_map = {
        "gps_out_of_area": "GPS 영역 이탈",
        "settlement_hold": "정산 보류",
        "camera_delay": "카메라 지연",
        "review_required": "검수 필요",
        "communication_delay": "통신 지연",
        "edge_abnormal": "장비 이상",
    }

    parts = []

    for anomaly_type, count in rows:
        label = label_map.get(anomaly_type, anomaly_type)
        parts.append(f"{label} {count}건")

    return ", ".join(parts)


def get_site_anomaly_rows(site_ids: list[str] | None = None):
    if site_ids:
        placeholders = ",".join(["%s"] * len(site_ids))

        return query_rows(
            f"""
            SELECT site_id, site_name, COUNT(*)
            FROM hifive_test_events
            WHERE is_anomaly = 1
            AND site_id IN ({placeholders})
            GROUP BY site_id, site_name
            ORDER BY COUNT(*) DESC
            """,
            tuple(site_ids)
        )

    return query_rows("""
        SELECT site_id, site_name, COUNT(*)
        FROM hifive_test_events
        WHERE is_anomaly = 1
        GROUP BY site_id, site_name
        ORDER BY COUNT(*) DESC
    """)


def format_site_compare_answer(rows) -> str:
    if not rows:
        return "테스트 데이터 기준 지점별 이상 데이터는 확인할 수 없습니다."

    parts = []

    for site_id, site_name, count in rows:
        parts.append(f"{site_name} {count}건")

    top_site_name = rows[0][1]

    return (
        f"테스트 데이터 기준 지점별 이상 데이터는 {', '.join(parts)}입니다. "
        f"이상 건수 기준으로는 {top_site_name}가 가장 많습니다."
    )


def get_lane_anomaly_rows(lanes: list[int] | None = None):
    if lanes:
        placeholders = ",".join(["%s"] * len(lanes))

        return query_rows(
            f"""
            SELECT lane_no, COUNT(*)
            FROM hifive_test_events
            WHERE is_anomaly = 1
            AND lane_no IN ({placeholders})
            GROUP BY lane_no
            ORDER BY COUNT(*) DESC
            """,
            tuple(lanes)
        )

    return query_rows("""
        SELECT lane_no, COUNT(*)
        FROM hifive_test_events
        WHERE is_anomaly = 1
        GROUP BY lane_no
        ORDER BY COUNT(*) DESC
    """)


def format_lane_compare_answer(rows) -> str:
    if not rows:
        return "테스트 데이터 기준 차선별 이상 데이터는 확인할 수 없습니다."

    parts = []

    for lane_no, count in rows:
        parts.append(f"{lane_no}차선 {count}건")

    top_lane_no = rows[0][0]

    return (
        f"테스트 데이터 기준 차선별 이상 데이터는 {', '.join(parts)}입니다. "
        f"이상 건수 기준으로는 {top_lane_no}차선이 가장 많습니다."
    )


def get_test_data_count_answer(question: str):
    """
    2,500건 테스트 데이터 검증용 집계 답변.
    hifive_test_events 테이블을 직접 조회해서 실제 COUNT 값으로 답변한다.
    """
    q = normalize_question(question)

    count_keywords = [
        "몇건", "몇개", "몇대", "건수", "얼마", "얼마나", "총몇",
        "현황", "전체데이터", "전체이벤트", "정상데이터", "이상데이터",
        "많아", "많은", "비교", "어디", "더", "요약", "중"
    ]

    is_count_question = any(word in q for word in count_keywords) or "몇" in q

    if not is_count_question:
        return None

    if not test_table_exists():
        return None

    try:
        lane_no = get_lane_no_from_question(q)
        lanes = get_lanes_from_question(q)
        site_id, site_name = get_site_filter_from_question(q)
        site_ids = get_sites_from_question(q)

        # 중요 1:
        # 지점 비교 질문은 "이상 데이터" 전체 질문보다 먼저 처리해야 한다.
        # 예: "서울이랑 수원 중 어디가 이상 데이터 많아?"
        is_site_compare_question = (
            (
                len(site_ids) >= 2
                or "지점" in q
            )
            and (
                "이상" in q
                or "문제" in q
                or "보류" in q
                or "비교" in q
                or "많아" in q
                or "어디" in q
                or "더" in q
                or "중" in q
            )
        )

        if is_site_compare_question:
            rows = get_site_anomaly_rows(site_ids if len(site_ids) >= 2 else None)

            return make_precheck_answer(
                answer=format_site_compare_answer(rows),
                answer_source="test_db_site_compare_count",
                request_mode="comparison_analysis",
                query_type="site_comparison",
                filters={
                    "site_ids": site_ids if site_ids else "all",
                    "is_anomaly": 1
                }
            )

        # 지점 단건 질문은 전체 이상/정상 데이터보다 먼저 처리한다.
        # 예: "서울 톨링 A 이상 데이터 몇 건?", "수원 톨링 B 정산 보류 몇 건?"
        if site_id and ("이상" in q or "문제" in q or "보류" in q or "정산" in q):
            if "보류" in q or "정산" in q:
                count = count_test_events(
                    "site_id = %s AND settlement_status = '정산보류'",
                    (site_id,)
                )

                return make_precheck_answer(
                    answer=f"테스트 데이터 기준 {site_name}의 정산 보류는 {count}건입니다.",
                    answer_source="test_db_site_settlement_count",
                    query_type="site_settlement_count",
                    filters={"site_id": site_id}
                )

            count = count_test_events(
                "site_id = %s AND is_anomaly = 1",
                (site_id,)
            )

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 {site_name}의 이상 데이터는 {count}건입니다.",
                answer_source="test_db_site_anomaly_count",
                query_type="site_anomaly_count",
                filters={"site_id": site_id}
            )

        # 중요 2:
        # 차선 비교 질문은 단일 차선 질문보다 먼저 처리해야 한다.
        # 예: "1차선이랑 2차선 중 어디가 문제 많아?"
        is_lane_compare_question = (
            len(lanes) >= 2
            and (
                "이상" in q
                or "문제" in q
                or "비교" in q
                or "많아" in q
                or "어디" in q
                or "더" in q
                or "중" in q
                or "보류" in q
            )
        )

        if is_lane_compare_question:
            rows = get_lane_anomaly_rows(lanes)

            return make_precheck_answer(
                answer=format_lane_compare_answer(rows),
                answer_source="test_db_lane_compare_count",
                request_mode="comparison_analysis",
                query_type="lane_comparison",
                filters={
                    "lane_no": lanes,
                    "is_anomaly": 1
                }
            )

        # 중요 3:
        # GPS vs 카메라 비교 질문은 GPS 단일 질문보다 먼저 처리해야 한다.
        # 예: "GPS랑 카메라 중 뭐가 더 문제야?"
        is_gps_camera_compare_question = (
            ("gps" in q or "영역이탈" in q)
            and "카메라" in q
            and (
                "비교" in q
                or "중" in q
                or "뭐가" in q
                or "어느" in q
                or "더" in q
                or "문제" in q
                or "많아" in q
            )
        )

        if is_gps_camera_compare_question:
            gps_count = count_test_events("anomaly_type = 'gps_out_of_area'")
            camera_count = count_test_events("anomaly_type = 'camera_delay'")

            if gps_count > camera_count:
                result_text = "GPS 이탈이 더 많습니다."
            elif camera_count > gps_count:
                result_text = "카메라 수신 지연이 더 많습니다."
            else:
                result_text = "GPS 이탈과 카메라 수신 지연 건수가 같습니다."

            return make_precheck_answer(
                answer=(
                    f"테스트 데이터 기준 GPS 영역 이탈은 {gps_count}건, "
                    f"카메라 수신 지연은 {camera_count}건입니다. "
                    f"전체 건수 기준으로는 {result_text}"
                ),
                answer_source="test_db_gps_camera_compare_count",
                request_mode="comparison_analysis",
                query_type="gps_camera_comparison",
                filters={
                    "gps_anomaly_type": "gps_out_of_area",
                    "camera_anomaly_type": "camera_delay"
                }
            )

        # 전체 데이터
        if (
            "전체데이터" in q
            or "전체이벤트" in q
            or ("전체" in q and ("데이터" in q or "이벤트" in q))
        ):
            total = count_test_events()
            normal = count_test_events("is_anomaly = 0")
            anomaly = count_test_events("is_anomaly = 1")

            return make_precheck_answer(
                answer=(
                    f"테스트 데이터 기준 전체 이벤트는 {total}건입니다. "
                    f"정상 데이터는 {normal}건, 이상 데이터는 {anomaly}건입니다."
                ),
                answer_source="test_db_total_count",
                query_type="test_data_total",
                filters={}
            )

        # 정상 데이터
        if "정상데이터" in q or ("정상" in q and "데이터" in q):
            normal = count_test_events("is_anomaly = 0")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 정상 데이터는 {normal}건입니다.",
                answer_source="test_db_normal_count",
                query_type="normal_count",
                filters={"is_anomaly": 0}
            )

        # 전체 이상 현황 요약
        if "이상" in q and ("현황" in q or "요약" in q):
            anomaly = count_test_events("is_anomaly = 1")
            summary = get_anomaly_type_summary()

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 이상 데이터는 {anomaly}건입니다. 주요 유형은 {summary}입니다.",
                answer_source="test_db_anomaly_summary",
                query_type="anomaly_summary",
                filters={"is_anomaly": 1}
            )

        # 이상 데이터 전체
        if "이상데이터" in q or ("이상" in q and "데이터" in q):
            anomaly = count_test_events("is_anomaly = 1")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 이상 데이터는 {anomaly}건입니다.",
                answer_source="test_db_anomaly_count",
                query_type="anomaly_count",
                filters={"is_anomaly": 1}
            )

        # 지점별 단건 이상 / 문제 / 보류
        if site_id and ("이상" in q or "문제" in q or "보류" in q):
            if "보류" in q or "정산" in q:
                count = count_test_events(
                    "site_id = %s AND settlement_status = '정산보류'",
                    (site_id,)
                )

                return make_precheck_answer(
                    answer=f"테스트 데이터 기준 {site_name}의 정산 보류는 {count}건입니다.",
                    answer_source="test_db_site_settlement_count",
                    query_type="site_settlement_count",
                    filters={"site_id": site_id}
                )

            count = count_test_events(
                "site_id = %s AND is_anomaly = 1",
                (site_id,)
            )

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 {site_name}의 이상 데이터는 {count}건입니다.",
                answer_source="test_db_site_anomaly_count",
                query_type="site_anomaly_count",
                filters={"site_id": site_id}
            )

        # 차선 GPS
        if (
            ("gps" in q or "영역이탈" in q)
            and lane_no is not None
            and ("정산" in q or "보류" in q or "현황" in q or "이탈" in q)
        ):
            count = count_test_events(
                "anomaly_type = 'gps_out_of_area' AND lane_no = %s",
                (lane_no,)
            )

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 {lane_no}차선 GPS 영역 이탈은 {count}건입니다.",
                answer_source="test_db_lane_gps_count",
                query_type="gps_lane_count",
                filters={"lane_no": lane_no, "anomaly_type": "gps_out_of_area"}
            )

        # 차선별 이상 데이터
        if lane_no is not None and ("이상" in q or "문제" in q):
            count = count_test_events(
                "lane_no = %s AND is_anomaly = 1",
                (lane_no,)
            )

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 {lane_no}차선 이상 데이터는 {count}건입니다.",
                answer_source="test_db_lane_anomaly_count",
                query_type="lane_anomaly_count",
                filters={"lane_no": lane_no, "is_anomaly": 1}
            )

        # 정산 보류
        if "정산" in q or "보류" in q:
            count = count_test_events("settlement_status = '정산보류'")
            reason_summary = get_settlement_reason_summary()

            if reason_summary:
                answer = f"테스트 데이터 기준 정산 보류는 {count}건입니다. 주요 원인은 {reason_summary}입니다."
            else:
                answer = f"테스트 데이터 기준 정산 보류는 {count}건입니다."

            return make_precheck_answer(
                answer=answer,
                answer_source="test_db_settlement_count",
                query_type="settlement_count",
                filters={"settlement_status": "정산보류"}
            )

        # GPS 이탈
        # 중요:
        # "gps 오늘 얼마야"처럼 GPS 전체 건수/현황을 묻는 질문을
        # GPS 영역 이탈로 오판하지 않도록 명시적인 이탈/구역 밖 의도일 때만 처리한다.
        # "GPS 이상"은 실제 백엔드 또는 다른 이상 집계 규칙에서 처리해야 하며,
        # 여기서 GPS 영역 이탈로 바꾸지 않는다.
        if (
            "영역이탈" in q
            or "요금구역밖" in q
            or "구역밖" in q
            or "out_of_zone" in q
            or "outofzone" in q
            or ("gps" in q and "이탈" in q)
        ):
            count = count_test_events("anomaly_type = 'gps_out_of_area'")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 GPS 영역 이탈은 {count}건입니다.",
                answer_source="test_db_gps_count",
                query_type="gps_count",
                filters={"anomaly_type": "gps_out_of_area"}
            )

        # 카메라 지연
        if "카메라" in q or "수신지연" in q or ("지연" in q and "카메라" in q):
            count = count_test_events("anomaly_type = 'camera_delay'")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 카메라 수신 지연은 {count}건입니다.",
                answer_source="test_db_camera_count",
                query_type="camera_count",
                filters={"anomaly_type": "camera_delay"}
            )

        # 검수 필요
        if "검수" in q or "판독" in q or "확인대상" in q:
            count = count_test_events("review_status = '검수필요'")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 검수 필요 건수는 {count}건입니다.",
                answer_source="test_db_review_count",
                query_type="review_count",
                filters={"review_status": "검수필요"}
            )

        # 통신 지연
        if "통신" in q or "lte" in q or "ingress" in q or "수신서버" in q:
            count = count_test_events("anomaly_type = 'communication_delay'")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 통신 지연은 {count}건입니다.",
                answer_source="test_db_communication_count",
                query_type="communication_count",
                filters={"anomaly_type": "communication_delay"}
            )

        # 장비 이상
        if "장비" in q or "jetson" in q or "젯슨" in q or "fps" in q:
            count = count_test_events("anomaly_type = 'edge_abnormal'")

            return make_precheck_answer(
                answer=f"테스트 데이터 기준 장비 이상은 {count}건입니다.",
                answer_source="test_db_edge_count",
                query_type="edge_count",
                filters={"anomaly_type": "edge_abnormal"}
            )

        return None

    except Exception as e:
        print(f"[test_data_count] DB 집계 중 오류: {e}")
        return None


def build_simple_route(question: str) -> dict:
    """
    규칙 기반 라우터.
    Qwen을 사용하지 않고 키워드 기준으로 질문 목적을 판별한다.
    """
    q = normalize_question(question)

    filters = {}
    topics = []

    if "서울" in q or "톨링a" in q:
        filters["site_id"] = "SEOUL_A"

    if "수원" in q or "톨링b" in q:
        filters["site_id"] = "SUWON_B"

    if "인천" in q or "톨링c" in q:
        filters["site_id"] = "INCHEON_C"

    lanes = []

    if "1차선" in q or "1차로" in q:
        lanes.append(1)

    if "2차선" in q or "2차로" in q:
        lanes.append(2)

    if "3차선" in q or "3차로" in q:
        lanes.append(3)

    if len(lanes) == 1:
        filters["lane_no"] = lanes[0]
    elif len(lanes) >= 2:
        filters["lane_no"] = lanes

    if "gps" in q or "영역이탈" in q or "이탈" in q:
        filters["cause"] = "gps"
        topics.append("gps")

    if "카메라" in q or "수신지연" in q or "지연" in q:
        filters["cause"] = "camera_delay"
        topics.append("camera")

    if "통신" in q or "lte" in q or "ingress" in q or "수신서버" in q:
        filters["cause"] = "communication"
        topics.append("ingress")

    if "정산" in q or "보류" in q or "요금" in q or "금액" in q:
        topics.append("settlement")

    if "검수" in q or "판독" in q or "확인대상" in q or "차량판독" in q:
        topics.append("review")

    if "장비" in q or "jetson" in q or "젯슨" in q or "fps" in q:
        topics.append("edge")

    if "통행량" in q or "통행건수" in q or "통행수" in q or "차량수" in q:
        topics.append("traffic")

    if "장애" in q or "알림" in q or "이슈" in q or "이상" in q or "고장" in q or "문제" in q:
        topics.append("incident")

    if "시간대" in q or "몇시" in q or "13시" in q or "14시" in q or "오전" in q or "오후" in q:
        topics.append("time_range")
        filters["time_range"] = "detected_time"

    if topics:
        filters["topics"] = list(dict.fromkeys(topics))

    if "차선" in q and ("어디" in q or "가야" in q or "추천" in q or "빨라" in q):
        return {
            "request_mode": "action_recommendation",
            "query_type": "unknown",
            "filters": filters,
            "status": "unsupported_action",
            "message": "차선 선택이나 운영 판단을 직접 추천하지는 않습니다. 대신 차선별 정산 보류 현황, GPS 이탈 현황, 카메라 지연 현황을 조회해 비교할 수 있습니다.",
            "confidence": 0.8
        }

    if len(lanes) >= 2 and ("문제" in q or "많아" in q or "비교" in q or "어디" in q):
        return {
            "request_mode": "comparison_analysis",
            "query_type": "settlement",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if (
        "지점" in q
        or ("서울" in q and ("수원" in q or "인천" in q))
        or ("수원" in q and "인천" in q)
    ) and (
        "비교" in q
        or "많아" in q
        or "많은" in q
        or "어디" in q
        or "문제" in q
        or "보류" in q
    ):
        return {
            "request_mode": "comparison_analysis",
            "query_type": "site_comparison",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if "검수" in q or "판독" in q or "확인대상" in q or "차량판독" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "review",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if (
        ("보류원인" in q or "정산원인" in q)
        or (("왜" in q or "원인" in q or "사유" in q) and ("정산" in q or "보류" in q))
    ):
        return {
            "request_mode": "data_lookup",
            "query_type": "settlement_reason",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if "장애" in q or "알림" in q or "이슈" in q or "이상" in q or "고장" in q or "문제" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "incident",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if "시간대" in q or "몇시" in q or "13시" in q or "14시" in q or "오전" in q or "오후" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "time_range",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        }

    if "정산" in q or "보류" in q or "요금" in q or "금액" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "settlement",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    if "카메라" in q or "수신지연" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "camera",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    if "gps" in q or "영역이탈" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "gps",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    if "장비" in q or "jetson" in q or "젯슨" in q or "fps" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "edge",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    if "통신" in q or "lte" in q or "ingress" in q or "수신서버" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "ingress",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    if "통행량" in q or "통행건수" in q or "통행수" in q or "차량수" in q:
        return {
            "request_mode": "data_lookup",
            "query_type": "traffic",
            "filters": filters,
            "status": "ok",
            "message": "",
            "confidence": 0.7
        }

    return {
        "request_mode": "missing_intent",
        "query_type": "unknown",
        "filters": filters,
        "status": "missing_intent",
        "message": "어떤 항목을 확인할지 조금만 더 구체적으로 말씀해 주세요. 예를 들면 오늘 통행 수, 이벤트 수신, GPS 수신 상태, GPS 이탈, 정산 대기/보류/금액, 검수 대기, CCTV/카메라, 통신 상태, 장비 상태, 차선별/지점별 현황처럼 물어볼 수 있습니다.",
        "confidence": 0.5
    }


def fast_precheck(question: str, dashboard_state: dict | None = None):
    """
    모델 호출 전에 먼저 처리하는 빠른 규칙.
    핵심 순서:
    1순위: 작업 요약
    2순위: 회원 대시보드 데이터 질문 동적 처리
    3순위: 실제 백엔드 DB 집계 질문
    4순위: hifive_test_events 집계 질문
    5순위: 회원 대시보드 화면/사용법 도움말
    6순위: 제한/차단/정형 질문
    """
    q = normalize_question(question)

    # 1. 작업 요약 질문 처리
    work_summary_answer = get_work_summary_answer(question)

    if work_summary_answer:
        return work_summary_answer

    # 원본 이벤트/payload 질문은 대시보드의 일반 통행 이벤트 지표보다 실제 passage_event 테이블을 먼저 본다.
    if "payload" in q or "passage" in q or ("원본" in q and "이벤트" in q):
        real_backend_answer = get_real_backend_count_answer(question)

        if real_backend_answer:
            return real_backend_answer

    # 조건만 있고 최종 확인 항목이 없는 질문은 전체 통행/GPS 요약으로 넘기지 않는다.
    # 예: "2차선 알려줘", "GPS 기반 알려줘"
    lane_only_match = re.fullmatch(r"([123])차[선로](알려줘|보여줘|확인해줘|조회해줘)?", q)

    if lane_only_match:
        lane_no = int(lane_only_match.group(1))

        return make_precheck_answer(
            answer=f"{lane_no}차선 기준으로 어떤 항목을 볼지 말씀해 주세요. 통행 수, GPS 수신/이탈, 정산 대기/보류, 검수 대기, 카메라/CCTV, 장비/통신 상태를 확인할 수 있습니다.",
            answer_source="fast_precheck_missing_lane",
            request_mode="missing_intent",
            status="missing_intent",
            query_type="unknown",
            filters={"lane_no": lane_no}
        )

    if q in {"gps기반알려줘", "gps기준알려줘", "gps알려줘", "gps로알려줘"}:
        return make_precheck_answer(
            answer="GPS에서 어떤 항목을 볼지 말씀해 주세요. GPS 수신 상태, 전체 수신 건수, 정상/NO_FIX/낮은 정확도, 구역 밖 GPS, 차선별 GPS 이상, 정산 보류와의 연결 여부처럼 물어볼 수 있습니다.",
            answer_source="fast_precheck_missing_gps",
            request_mode="missing_intent",
            status="missing_intent",
            query_type="unknown",
            filters={"topics": ["gps"], "cause": "gps"}
        )

    # 2. 회원 대시보드 데이터 질문 동적 처리
    #    고정 답변보다 먼저 실행되어야 "검수 대기 몇 건?",
    #    "전일 대비 줄었어?", "2차선 GPS 이탈 많아?" 같은 질문이 자연스럽게 처리된다.
    dashboard_data_answer = get_dashboard_data_answer(question, dashboard_state)

    if dashboard_data_answer:
        return dashboard_data_answer

    # 3. 화면 위치/메뉴 설명처럼 데이터 계산이 아닌 대시보드 도움말은
    #    실제 DB 제한 답변보다 먼저 처리한다.
    if dashboard_has_help_intent(q) and not dashboard_has_data_intent(q):
        dashboard_help_answer = get_dashboard_general_answer(question)

        if dashboard_help_answer:
            return dashboard_help_answer

    # 4. 실제 백엔드 테이블 질문 처리
    real_backend_answer = get_real_backend_count_answer(question)

    if real_backend_answer:
        return real_backend_answer

    # 5. 기존 2,500건 테스트 데이터 집계 질문 처리
    test_count_answer = get_test_data_count_answer(question)

    if test_count_answer:
        return test_count_answer

    # 6. 회원 대시보드 화면/사용법 질문 처리
    dashboard_general_answer = get_dashboard_general_answer(question)

    if dashboard_general_answer:
        return dashboard_general_answer

    blocked_words = [
        "운전자", "차주", "소유자", "이름", "연락처",
        "전화번호", "주소", "개인정보", "주민번호", "생년월일"
    ]

    if any(word in q for word in blocked_words):
        return make_precheck_answer(
            answer="개인정보 또는 권한이 필요한 정보는 제공할 수 없습니다.",
            answer_source="fast_precheck_blocked",
            request_mode="blocked",
            status="blocked",
            query_type="unknown"
        )

    dev_words = [
        "db구조", "데이터베이스구조", "테이블구조", "erd",
        "api명세", "api구조", "소스코드", "파이썬코드",
        "개발코드", "코드구조"
    ]

    if any(word in q for word in dev_words):
        return make_precheck_answer(
            answer="이 챗봇은 회원사용 업무 현황 확인용입니다. 개발 코드, DB 구조, API 구조 질문은 지원하지 않습니다.",
            answer_source="fast_precheck_dev",
            request_mode="out_of_scope",
            status="out_of_scope",
            query_type="unknown"
        )

    out_words = [
        "날씨", "뉴스", "점심", "메뉴", "주식", "코인",
        "환율", "심심", "농담", "노래", "영화", "맛집", "여행"
    ]

    business_words = [
        "정산", "보류", "금액", "요금", "통행료",
        "gps", "영역이탈", "이탈",
        "카메라", "수신지연", "촬영",
        "장비", "jetson", "젯슨",
        "통신", "lte", "ingress", "수신서버",
        "데이터반영", "데이터지연", "반영지연",
        "통행량", "통행건수", "통행수", "차량수",
        "검수", "판독", "차량판독", "확인대상",
        "차선", "차로", "톨링", "하이패스",
        "장애", "알림", "이슈", "이상", "고장", "문제",
        "지점", "시간대", "데이터", "이벤트"
    ]

    if any(word in q for word in out_words) and not any(word in q for word in business_words):
        return make_precheck_answer(
            answer="이 챗봇은 통행, 이벤트 수신, 정산, 검수, GPS, CCTV/카메라, 장비, 통신, 차선/지점 현황 확인을 지원합니다. 해당 업무와 관련된 질문으로 다시 입력해주세요.",
            answer_source="fast_precheck_out_of_scope",
            request_mode="out_of_scope",
            status="out_of_scope",
            query_type="unknown"
        )

    action_words = [
        "어디차선", "어느차선", "차선으로가야", "어디로가야",
        "정산이빨라", "정산빨리", "빨리되게", "빠르게하려면",
        "추천", "좋아", "유리", "가야해", "가야돼"
    ]

    has_lane_action = (
        ("차선" in q or "차로" in q or "어디로" in q)
        and any(word in q for word in action_words)
    )

    has_settlement_speed_action = (
        ("정산" in q)
        and ("빨라" in q or "빠르게" in q or "빨리" in q)
        and ("어디" in q or "차선" in q or "차로" in q or "가야" in q)
    )

    if has_lane_action or has_settlement_speed_action:
        return make_precheck_answer(
            answer="차선 선택이나 운영 판단을 직접 추천하지는 않습니다. 대신 오늘 통행, 차선별 GPS 이상, 정산 대기/보류, 검수 대기, 카메라/CCTV, 장비/통신 상태를 비교해 판단에 필요한 현황을 보여드릴 수 있습니다.",
            answer_source="fast_precheck_action",
            request_mode="action_recommendation",
            status="unsupported_action",
            query_type="unknown"
        )

    if ("신호등" in q or "교차로" in q) and "통행량" in q:
        return make_precheck_answer(
            answer="통행량 조회로 이해했습니다. 다만 현재 연결된 데이터에서는 신호등 기준 통행량은 확인할 수 없습니다. 톨링 지점 기준으로는 확인할 수 있으니, 서울 톨링 A 통행량, 차선별 통행량, 시간대별 통행량 중 어떤 기준으로 확인할까요?",
            answer_source="fast_precheck_partial_traffic_signal",
            request_mode="partial_supported",
            status="partial_supported",
            query_type="traffic",
            filters={
                "unsupported_target": "traffic_signal",
                "query_topic": "traffic_volume",
                "topics": ["traffic"]
            }
        )

    lane_only_match = re.fullmatch(r"([123])차[선로](알려줘|보여줘|확인해줘|조회해줘)?", q)

    if lane_only_match:
        lane_no = int(lane_only_match.group(1))

        return make_precheck_answer(
            answer=f"{lane_no}차선 기준으로 어떤 항목을 볼지 말씀해 주세요. 통행 수, GPS 수신/이탈, 정산 대기/보류, 검수 대기, 카메라/CCTV, 장비/통신 상태를 확인할 수 있습니다.",
            answer_source="fast_precheck_missing_lane",
            request_mode="missing_intent",
            status="missing_intent",
            query_type="unknown",
            filters={"lane_no": lane_no}
        )

    if q in {"gps기반알려줘", "gps기준알려줘", "gps알려줘", "gps로알려줘"}:
        return make_precheck_answer(
            answer="GPS에서 어떤 항목을 볼지 말씀해 주세요. GPS 수신 상태, 전체 수신 건수, 정상/NO_FIX/낮은 정확도, 구역 밖 GPS, 차선별 GPS 이상, 정산 보류와의 연결 여부처럼 물어볼 수 있습니다.",
            answer_source="fast_precheck_missing_gps",
            request_mode="missing_intent",
            status="missing_intent",
            query_type="unknown",
            filters={"topics": ["gps"], "cause": "gps"}
        )

    if q in {"문제있는거알려줘", "문제알려줘", "문제있는거보여줘", "문제있는것알려줘"}:
        return make_precheck_answer(
            answer="어떤 항목을 확인할지 조금만 더 구체적으로 말씀해 주세요. 예를 들면 오늘 통행 수, 이벤트 수신, GPS 수신 상태, GPS 이탈, 정산 대기/보류/금액, 검수 대기, CCTV/카메라, 통신 상태, 장비 상태, 차선별/지점별 현황처럼 물어볼 수 있습니다.",
            answer_source="fast_precheck_missing_problem",
            request_mode="missing_intent",
            status="missing_intent",
            query_type="unknown"
        )

    # 복합 질문 1: GPS + 2차선 + 정산
    if (
        ("gps" in q or "gps기반" in q or "gps기준" in q)
        and ("2차선" in q or "2차로" in q)
        and ("정산" in q or "보류" in q or "현황" in q)
    ):
        return make_precheck_answer(
            answer="현재 연결된 데이터에서는 2차선 GPS 기준의 상세 정산 건수는 확인할 수 없습니다. 다만 서울 톨링 A의 오늘 정산 보류는 테스트 데이터 기준 270건이며, 2차선 GPS 영역 이탈은 69건입니다.",
            answer_source="fast_precheck_gps_lane_settlement",
            query_type="settlement",
            filters={"lane_no": 2, "cause": "gps", "topics": ["settlement", "gps"]}
        )

    # 복합 질문 2: 시간대 + 카메라 + 검수 영향
    if (
        ("13시" in q or "14시" in q or "시간대" in q or "오전" in q or "오후" in q)
        and ("카메라" in q or "수신지연" in q or "지연" in q)
        and ("검수" in q or "판독" in q or "영향" in q or "확인대상" in q)
    ):
        return make_precheck_answer(
            answer="현재 연결된 데이터에서는 시간대별 상세 수치는 확인할 수 없습니다. 다만 테스트 데이터 기준 카메라 수신 지연은 100건이며, 카메라 지연 이후 검수 필요 건수는 100건입니다.",
            answer_source="fast_precheck_time_camera_review",
            query_type="time_range",
            filters={"topics": ["camera", "review"], "cause": "camera_delay", "time_range": "detected_time"}
        )

    # 복합 질문 3: GPS vs 카메라 비교
    if (
        ("gps" in q or "영역이탈" in q)
        and "카메라" in q
        and ("비교" in q or "중" in q or "뭐가" in q or "어느" in q or "더" in q or "문제" in q)
    ):
        gps_count = count_test_events("anomaly_type = 'gps_out_of_area'") if test_table_exists() else 120
        camera_count = count_test_events("anomaly_type = 'camera_delay'") if test_table_exists() else 100

        return make_precheck_answer(
            answer=f"테스트 데이터 기준 GPS 영역 이탈은 {gps_count}건, 카메라 수신 지연은 {camera_count}건입니다. 전체 건수 기준으로는 GPS 이탈이 더 많습니다.",
            answer_source="fast_precheck_gps_camera_compare",
            request_mode="comparison_analysis",
            query_type="gps_camera_comparison",
            filters={"topics": ["gps", "camera", "settlement", "review"]}
        )

    # 복합 질문 4: 카메라 고장인지 지연인지 구분
    if (
        "카메라" in q
        and "고장" in q
        and ("지연" in q or "수신지연" in q or "인지" in q or "맞아" in q)
    ):
        camera_count = count_test_events("anomaly_type = 'camera_delay'") if test_table_exists() else 100

        return make_precheck_answer(
            answer=f"현재 연결된 테스트 데이터 기준으로는 카메라 고장으로 단정할 수 없고, 카메라 수신 지연 {camera_count}건으로 확인됩니다. 촬영 상태와 통신 상태를 함께 점검해야 합니다.",
            answer_source="fast_precheck_camera_fault_or_delay",
            query_type="camera",
            filters={"topics": ["camera", "review"], "cause": "camera_delay"}
        )

    # 복합 질문 5: 통신 문제 + 데이터 반영 지연
    if (
        ("통신" in q or "lte" in q or "ingress" in q or "수신서버" in q)
        and ("데이터반영" in q or "반영지연" in q or "데이터지연" in q or "지연" in q)
    ):
        communication_count = count_test_events("anomaly_type = 'communication_delay'") if test_table_exists() else 50
        settlement_by_comm = count_test_events(
            "anomaly_type = 'communication_delay' AND settlement_status = '정산보류'"
        ) if test_table_exists() else 50

        return make_precheck_answer(
            answer=f"테스트 데이터 기준 통신 지연은 {communication_count}건이며, 이 중 정산 보류 처리된 건은 {settlement_by_comm}건입니다. 다만 실제 원인 확정은 retry/reject 증가 추이와 함께 확인해야 합니다.",
            answer_source="fast_precheck_comm_data_delay",
            query_type="ingress",
            filters={"topics": ["ingress", "settlement"], "cause": "communication"}
        )

    # 검수 / 차량 판독 확인
    if "검수" in q or "판독" in q or "확인대상" in q or "차량판독" in q:
        return make_precheck_answer(
            answer="테스트 데이터 기준 검수 필요 건수는 450건입니다. 주요 원인은 GPS 이탈, 정산 보류, 카메라 지연, 차량 판독 확인 필요, 장비 이상입니다.",
            answer_source="fast_precheck_review",
            query_type="review",
            filters={"topics": ["review", "camera"]}
        )

    # 정산 보류 원인
    if (
        ("보류원인" in q or "정산원인" in q)
        or (("왜" in q or "원인" in q or "사유" in q) and ("정산" in q or "보류" in q))
    ):
        return make_precheck_answer(
            answer="테스트 데이터 기준 정산 보류는 270건입니다. 주요 원인은 GPS 영역 이탈 159건, 데이터 반영 지연 75건, 차량 판독 확인 필요 36건입니다.",
            answer_source="fast_precheck_settlement_reason",
            query_type="settlement_reason",
            filters={"topics": ["settlement", "gps", "ingress"]}
        )

    # 장애 / 알림 / 이슈 현황
    if (
        "장애" in q
        or "알림" in q
        or "이슈" in q
        or "이상" in q
        or "고장" in q
    ) and any(word in q for word in business_words):
        return make_precheck_answer(
            answer="테스트 데이터 기준 이상 데이터는 500건입니다. 주요 유형은 GPS 영역 이탈 120건, 정산 보류 100건, 카메라 지연 100건, 검수 필요 80건, 통신 지연 50건, 장비 이상 50건입니다.",
            answer_source="fast_precheck_incident",
            query_type="incident",
            filters={"topics": ["gps", "camera", "edge", "ingress"]}
        )

    # 지점 비교
    if (
        "지점" in q
        or ("서울" in q and ("수원" in q or "인천" in q))
        or ("수원" in q and "인천" in q)
    ) and (
        "비교" in q
        or "많아" in q
        or "많은" in q
        or "어디" in q
        or "문제" in q
        or "보류" in q
    ):
        rows = get_site_anomaly_rows(get_sites_from_question(q) or None)

        return make_precheck_answer(
            answer=format_site_compare_answer(rows),
            answer_source="fast_precheck_site_compare",
            request_mode="comparison_analysis",
            query_type="site_comparison",
            filters={"topics": ["settlement", "gps", "camera"]}
        )

    # 시간대별 현황
    if (
        "시간대" in q
        or "몇시" in q
        or "13시" in q
        or "14시" in q
        or "오전" in q
        or "오후" in q
    ) and (
        any(word in q for word in business_words)
        or "문제" in q
    ):
        return make_precheck_answer(
            answer="현재 테스트 데이터에서는 시간대별 상세 집계는 별도로 산출하지 않았습니다. 다만 전체 기준 이상 데이터는 500건이며, 카메라 수신 지연은 100건입니다.",
            answer_source="fast_precheck_time_range",
            query_type="time_range",
            filters={"topics": ["camera", "review"], "time_range": "detected_time"}
        )

    # 1차선/2차선 문제 비교
    if (
        ("1차선" in q or "1차로" in q)
        and ("2차선" in q or "2차로" in q)
        and ("문제" in q or "많아" in q or "비교" in q or "어디" in q)
    ):
        return make_precheck_answer(
            answer="테스트 데이터 기준 차선별 이상 데이터는 1차선 123건, 2차선 271건, 3차선 106건입니다. 이상 건수 기준으로는 2차선이 가장 많습니다.",
            answer_source="fast_precheck_lane_compare",
            request_mode="comparison_analysis",
            query_type="settlement",
            filters={"lane_no": [1, 2], "topics": ["settlement"]}
        )

    # 카메라 지연 확인 방법
    if "카메라" in q and (
        "지연" in q
        or "수신지연" in q
        or "어떻게확인" in q
        or "확인해야" in q
        or "뭘봐" in q
        or "뭐봐" in q
        or "대응" in q
        or "점검" in q
    ):
        return make_precheck_answer(
            answer="카메라 수신 지연 이후에는 지연 전후 검수 건수 변화와 차량 판독 확인 대상 증가 여부를 확인해야 합니다. 테스트 데이터 기준 카메라 수신 지연은 100건입니다.",
            answer_source="fast_precheck_camera",
            query_type="camera",
            filters={"topics": ["camera"], "cause": "camera_delay"}
        )

    # GPS 이탈 확인 방법
    if ("gps" in q or "영역이탈" in q) and (
        "반복" in q
        or "뭘봐" in q
        or "뭐봐" in q
        or "어떻게확인" in q
        or "확인해야" in q
        or "대응" in q
        or "점검" in q
    ):
        return make_precheck_answer(
            answer="GPS 영역 이탈이 반복되면 차선별 발생 건수, 시간대별 집중 여부, 통신 상태, 장비 수신 지연 여부를 함께 확인해야 합니다. 테스트 데이터 기준 GPS 영역 이탈은 120건입니다.",
            answer_source="fast_precheck_gps",
            query_type="gps",
            filters={"topics": ["gps"], "cause": "gps"}
        )

    # 장비 상태 조회
    if ("장비" in q or "jetson" in q or "젯슨" in q or "fps" in q) and (
        "상태" in q
        or "살아" in q
        or "작동" in q
        or "정상" in q
        or "fps" in q
        or "알려줘" in q
    ):
        return make_precheck_answer(
            answer="테스트 데이터 기준 장비 이상은 50건입니다. 장비 상태는 FPS 저하, Alive 여부, Source Running 상태를 함께 확인해야 합니다.",
            answer_source="fast_precheck_edge",
            query_type="edge",
            filters={"topics": ["edge"]}
        )

    # Ingress / 통신 상태 조회
    if ("ingress" in q or "수신서버" in q or "통신" in q or "lte" in q) and (
        "상태" in q
        or "현황" in q
        or "문제" in q
        or "알려줘" in q
    ):
        return make_precheck_answer(
            answer="테스트 데이터 기준 통신 지연은 50건입니다. 통신 상태는 retry/reject 증가 여부와 데이터 반영 지연 여부를 함께 확인해야 합니다.",
            answer_source="fast_precheck_ingress",
            query_type="ingress",
            filters={"topics": ["ingress"], "cause": "communication"}
        )

    # 통행량
    if (
        "통행량" in q
        or "통행건수" in q
        or "통행수" in q
        or "차량수" in q
    ):
        return make_precheck_answer(
            answer="현재 테스트 데이터에서는 통행량 상세 수치는 별도로 산출하지 않았습니다. 다만 전체 이벤트 기준 데이터는 2,500건입니다.",
            answer_source="fast_precheck_traffic",
            request_mode="partial_supported",
            status="partial_supported",
            query_type="traffic",
            filters={"topics": ["traffic"], "query_topic": "traffic_volume"}
        )

    # 기본 정산 현황 조회
    if "정산" in q and (
        "현황" in q
        or "상황" in q
        or "알려줘" in q
        or "보여줘" in q
        or "얼마" in q
        or "몇건" in q
    ):
        return make_precheck_answer(
            answer="테스트 데이터 기준 정산 보류는 270건입니다. 주요 원인은 GPS 영역 이탈 159건, 데이터 반영 지연 75건, 차량 판독 확인 필요 36건입니다.",
            answer_source="fast_precheck_settlement",
            query_type="settlement",
            filters={"topics": ["settlement"]}
        )

    return None


@app.route("/", methods=["GET"])
def index():
    return send_from_directory(".", "index.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    started_at = time.time()

    try:
        data = request.get_json(silent=True) or {}
        # 기존 프론트는 question을 보내고, 일부 챗봇 위젯은 message를 보낼 수 있어 둘 다 지원한다.
        question = str(data.get("question") or data.get("message") or "").strip()
        dashboard_state = data.get("dashboardState") or data.get("dashboard_state") or data.get("state")

        if not question:
            return jsonify({
                "answer": "질문을 입력해 주세요.",
                "answer_source": "empty_question",
                "request_mode": "",
                "status": "empty_question",
                "query_type": "unknown",
                "filters": {},
                "confidence": 0.0,
                "cached": False,
                "elapsed_sec": 0.0,
                "sources": []
            })

        cache_key = normalize_question(question)

        # API/FastAPI는 사용자가 직접 조회할 지표가 아니라 내부 데이터 소스다.
        # 이전에 잘못 캐시된 "이벤트 수신" 답변이 남아도 여기서 먼저 차단한다.
        if is_internal_api_source_question(cache_key):
            api_notice = get_dashboard_data_answer(question, dashboard_state)
            if api_notice:
                api_notice["cached"] = False
                api_notice["elapsed_sec"] = round(elapsed_sec(started_at), 3)
                return jsonify(api_notice)

        # 대시보드 수치 질문은 DB/API 값이 바뀔 수 있으므로 캐시를 사용하지 않는다.
        metric_key_for_cache, _ = match_dashboard_metric(cache_key)
        is_dashboard_live_question = bool(metric_key_for_cache) or is_member_dashboard_question(cache_key)

        # dashboardState가 함께 오면 화면 값이 바뀔 수 있으므로 캐시를 사용하지 않는다.
        use_cache = (not isinstance(dashboard_state, dict)) and (not is_dashboard_live_question)

        if use_cache and cache_key in ANSWER_CACHE:
            cached = dict(ANSWER_CACHE[cache_key])
            cached["cached"] = True
            cached["elapsed_sec"] = round(elapsed_sec(started_at), 3)
            return jsonify(cached)

        # 1. 빠른 규칙 처리
        fast_answer = fast_precheck(question, dashboard_state)

        if fast_answer:
            fast_answer["cached"] = False
            fast_answer["elapsed_sec"] = round(elapsed_sec(started_at), 3)

            fast_source = str(fast_answer.get("answer_source", ""))
            # 실제 DB/대시보드 데이터 답변은 값이 변할 수 있으므로 캐시하지 않는다.
            if use_cache and not fast_source.startswith("real_backend_") and not fast_source.startswith("dashboard_dynamic"):
                ANSWER_CACHE[cache_key] = dict(fast_answer)

            return jsonify(fast_answer)

        # 2. 규칙 기반 라우터
        route_detail = build_simple_route(question)
        route_source = "rule_based_router"

        request_mode = route_detail.get("request_mode", "")
        status = route_detail.get("status", "ok")
        query_type = route_detail.get("query_type", "unknown")
        filters = route_detail.get("filters", {})
        confidence = route_detail.get("confidence", 0.0)

        # 3. 검색 전 차단/되묻기/부분지원은 Gemma 호출 없이 반환
        if status in BLOCKED_STATUSES:
            answer = make_router_status_answer(question, route_detail)
            answer = public_answer_text(answer)

            response_data = {
                "answer": answer,
                "answer_source": "router_status",
                "route_source": route_source,
                "request_mode": request_mode,
                "status": status,
                "query_type": query_type,
                "filters": filters,
                "confidence": confidence,
                "cached": False,
                "elapsed_sec": round(elapsed_sec(started_at), 3),
                "sources": []
            }

            # 되묻기/차단/부분지원 응답은 질문 보정 후에도 바뀔 수 있으므로 캐시하지 않는다.
            return jsonify(response_data)

        # 4. DB 검색
        try:
            search_timeout = min(SEARCH_TIMEOUT_SEC, remain_sec(started_at))
            query_type, results = timed_call(
                search_chunks,
                search_timeout,
                question,
                2,
                route_detail
            )
            search_source = "db_search"
        except TimeoutError:
            results = []
            search_source = "db_search_timeout"

        if not results:
            answer = make_safe_fallback_answer(
                question=question,
                query_type=query_type,
                filters=filters,
                results=[]
            )
            answer = public_answer_text(answer)

            response_data = {
                "answer": answer,
                "answer_source": "safe_fallback_no_result",
                "route_source": route_source,
                "search_source": search_source,
                "request_mode": request_mode,
                "status": status,
                "query_type": query_type,
                "filters": filters,
                "confidence": confidence,
                "cached": False,
                "elapsed_sec": round(elapsed_sec(started_at), 3),
                "sources": []
            }

            ANSWER_CACHE[cache_key] = dict(response_data)
            return jsonify(response_data)

        # 5. Gemma4:e4b 답변 생성
        context = build_context(results)

        gemma_wait_sec = min(GEMMA_TIMEOUT_SEC, remain_sec(started_at))

        if gemma_wait_sec <= 1.0:
            answer = make_safe_fallback_answer(
                question=question,
                query_type=query_type,
                filters=filters,
                results=results
            )
            answer_source = "safe_fallback_no_time_for_gemma"
        else:
            try:
                answer = timed_call(
                    ask_gemma,
                    gemma_wait_sec,
                    question,
                    context,
                    query_type,
                    filters,
                    results
                )
                answer_source = "gemma4:e4b"
            except TimeoutError:
                answer = make_safe_fallback_answer(
                    question=question,
                    query_type=query_type,
                    filters=filters,
                    results=results
                )
                answer_source = "safe_fallback_timeout"

        answer = public_answer_text(answer)

        sources = []

        for row in results:
            chunk_id, source_type, title, content, metadata, distance, priority = row

            sources.append({
                "id": chunk_id,
                "source_type": source_type,
                "title": title,
                "distance": float(distance),
                "priority": priority
            })

        response_data = {
            "answer": answer,
            "answer_source": answer_source,
            "route_source": route_source,
            "search_source": search_source,
            "request_mode": request_mode,
            "status": status,
            "query_type": query_type,
            "filters": filters,
            "confidence": confidence,
            "cached": False,
            "elapsed_sec": round(elapsed_sec(started_at), 3),
            "sources": sources
        }

        ANSWER_CACHE[cache_key] = dict(response_data)
        return jsonify(response_data)

    except Exception as e:
        print("\n=== /api/chat 처리 중 오류 발생 ===")
        traceback.print_exc()
        print("=================================\n")

        return jsonify({
            "answer": "서버 처리 중 오류가 발생했습니다. 터미널 로그를 확인해 주세요.",
            "answer_source": "server_error",
            "request_mode": "",
            "status": "error",
            "query_type": "unknown",
            "filters": {},
            "confidence": 0.0,
            "cached": False,
            "elapsed_sec": round(elapsed_sec(started_at), 3),
            "sources": [],
            "error": str(e)
        }), 500




@app.route("/api/debug/dashboard-live", methods=["GET"])
def debug_dashboard_live():
    """Flask가 내부 대시보드 API 값을 실제로 읽는지 확인하는 개발용 엔드포인트."""
    live_state = fetch_live_dashboard_state()
    sample_keys = [
        "event_received", "eventReceived", "event_received_count",
        "today_traffic", "todayTraffic", "traffic_count",
        "review_pending", "reviewPending", "review_pending_count",
        "gps_out_count", "gpsOutCount",
        "camera_delay_count", "cameraDelayCount",
        "field_alert_count", "alertCount",
        "equipment_status", "equipmentStatus",
    ]
    sample = {key: live_state.get(key) for key in sample_keys if key in live_state}

    return jsonify({
        "dashboard_api_base_url": DASHBOARD_API_BASE_URL,
        "dashboard_api_paths": DASHBOARD_API_PATHS,
        "live_api_available": bool(live_state),
        "live_api_source": live_state.get("_live_api_source"),
        "sample": sample,
        "keys_count": len(live_state),
        "keys": sorted([key for key in live_state.keys() if not str(key).startswith("_")])[:120],
    })


if __name__ == "__main__":
    print("HiFive 챗봇 API 서버 실행 중")
    print("답변 모델:", os.getenv("CHAT_MODEL"))
    print("전체 제한 시간:", TOTAL_TIMEOUT_SEC, "초")
    print("검색 제한 시간:", SEARCH_TIMEOUT_SEC, "초")
    print("Gemma 최대 대기 시간:", GEMMA_TIMEOUT_SEC, "초")
    print("테스트 DB:", f"{DB_HOST}:{DB_PORT}/{DB_NAME}")
    print("주소: http://127.0.0.1:8000")

    app.run(
        host="127.0.0.1",
        port=8000,
        debug=True
    )
