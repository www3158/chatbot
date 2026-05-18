import os
import sys
import requests
import psycopg2
from psycopg2 import OperationalError
from dotenv import load_dotenv

from question_router import route_question

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/api/embed")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")

# 기본값 False
# 10초 이내 응답을 위해 기본 검색은 임베딩 검색이 아니라 DB 키워드/우선순위 검색으로 처리한다.
# 벡터 검색을 다시 쓰고 싶으면 CMD에서 set USE_VECTOR_SEARCH=true 설정
USE_VECTOR_SEARCH = os.getenv("USE_VECTOR_SEARCH", "false").lower() == "true"

# 외부 요청/DB 연결이 오래 끌리지 않도록 제한
EMBEDDING_TIMEOUT_SEC = int(os.getenv("EMBEDDING_TIMEOUT_SEC", "3"))
DB_CONNECT_TIMEOUT_SEC = int(os.getenv("DB_CONNECT_TIMEOUT_SEC", "3"))


def get_embedding(text: str) -> list[float]:
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": EMBEDDING_MODEL,
            "input": text
        },
        timeout=EMBEDDING_TIMEOUT_SEC
    )
    response.raise_for_status()

    data = response.json()

    if "embeddings" not in data or not data["embeddings"]:
        raise RuntimeError(f"임베딩 응답이 올바르지 않습니다: {data}")

    return data["embeddings"][0]


def to_pgvector(embedding: list[float]) -> str:
    return "[" + ",".join(str(x) for x in embedding) + "]"


def analyze_question_detail(question: str) -> dict:
    """
    question_router.py를 사용해서 질문을 먼저 라우팅한다.

    반환 예시:
    {
      "request_mode": "data_lookup",
      "query_type": "settlement",
      "filters": {"lane_no": 2, "cause": "gps"},
      "status": "ok",
      "message": "",
      "confidence": 0.95
    }
    """
    return route_question(question)


def analyze_question(question: str) -> tuple[str, dict]:
    """
    rag_answer_test.py 호환용 함수.
    기존 코드에서 analyze_question(question)을 쓰고 있으므로 유지한다.
    """
    detail = analyze_question_detail(question)
    status = detail.get("status", "ok")

    if status != "ok":
        return status, detail.get("filters", {})

    return detail.get("query_type", "unknown"), detail.get("filters", {})


def is_search_blocked_status(status: str) -> bool:
    """
    아래 상태는 DB 검색과 embedding 호출을 하지 않는다.
    """
    return status in {
        "blocked",
        "out_of_scope",
        "unsupported_action",
        "missing_intent",
        "ambiguous",
        "partial_supported"
    }


def build_filter_sql(query_type: str, filters: dict) -> str:
    topics = filters.get("topics", [])

    if query_type == "overview":
        topic_conditions = []

        if "settlement" in topics:
            topic_conditions.append("""
                (
                    source_type = 'settlement'
                    OR title ILIKE '%%정산%%'
                    OR title ILIKE '%%보류%%'
                    OR content ILIKE '%%정산%%'
                    OR content ILIKE '%%보류%%'
                )
            """)

        if "traffic" in topics:
            topic_conditions.append("""
                (
                    source_type IN ('passage_event', 'traffic', 'traffic_volume')
                    OR title ILIKE '%%통행%%'
                    OR content ILIKE '%%통행%%'
                    OR content ILIKE '%%통행량%%'
                    OR content ILIKE '%%통행 건수%%'
                    OR content ILIKE '%%차량 통행%%'
                )
            """)

        if "gps" in topics:
            topic_conditions.append("""
                (
                    title ILIKE '%%GPS%%'
                    OR content ILIKE '%%GPS%%'
                    OR content ILIKE '%%영역 이탈%%'
                    OR metadata->>'topic' = 'gps_out_of_area'
                    OR source_type = 'settlement'
                )
            """)

        if "camera" in topics:
            topic_conditions.append("""
                (
                    title ILIKE '%%카메라%%'
                    OR content ILIKE '%%카메라%%'
                    OR content ILIKE '%%수신 지연%%'
                    OR metadata->>'alert_type' = 'CAMERA_DELAY'
                    OR metadata->>'topic' = 'camera_delay'
                )
            """)

        if "edge" in topics:
            topic_conditions.append("""
                (
                    source_type = 'edge_status'
                    OR title ILIKE '%%장비%%'
                    OR title ILIKE '%%레일 장비%%'
                    OR content ILIKE '%%Jetson%%'
                    OR content ILIKE '%%JETSON%%'
                )
            """)

        if "ingress" in topics:
            topic_conditions.append("""
                (
                    source_type = 'ingress_status'
                    OR title ILIKE '%%Ingress%%'
                    OR content ILIKE '%%Ingress%%'
                    OR content ILIKE '%%수신 서버%%'
                    OR content ILIKE '%%통신%%'
                    OR content ILIKE '%%LTE%%'
                )
            """)

        if "review" in topics:
            topic_conditions.append("""
                (
                    title ILIKE '%%검수%%'
                    OR content ILIKE '%%검수%%'
                    OR content ILIKE '%%차량 판독%%'
                    OR content ILIKE '%%확인 대상%%'
                )
            """)

        if not topic_conditions:
            return """
              AND (
                  source_type IN ('settlement', 'alert', 'guide', 'edge_status', 'ingress_status')
              )
            """

        return " AND (" + " OR ".join(topic_conditions) + ") "

    if query_type == "settlement":
        return """
          AND (
              source_type = 'settlement'
              OR title ILIKE '%%정산%%'
              OR title ILIKE '%%보류%%'
              OR content ILIKE '%%정산%%'
              OR content ILIKE '%%보류%%'
              OR content ILIKE '%%GPS%%'
              OR content ILIKE '%%영역 이탈%%'
              OR content ILIKE '%%데이터 반영%%'
          )
        """

    if query_type == "traffic":
        return """
          AND (
              source_type IN ('passage_event', 'traffic', 'traffic_volume')
              OR title ILIKE '%%통행%%'
              OR content ILIKE '%%통행%%'
              OR content ILIKE '%%통행량%%'
              OR content ILIKE '%%통행 건수%%'
              OR content ILIKE '%%차량 통행%%'
          )
        """

    if query_type == "gps":
        return """
          AND (
              title ILIKE '%%GPS%%'
              OR content ILIKE '%%GPS%%'
              OR content ILIKE '%%영역 이탈%%'
              OR metadata->>'topic' = 'gps_out_of_area'
          )
        """

    if query_type == "camera":
        return """
          AND (
              title ILIKE '%%카메라%%'
              OR content ILIKE '%%카메라%%'
              OR content ILIKE '%%수신 지연%%'
              OR metadata->>'alert_type' = 'CAMERA_DELAY'
              OR metadata->>'topic' = 'camera_delay'
          )
        """

    if query_type == "edge":
        return """
          AND (
              source_type = 'edge_status'
              OR title ILIKE '%%장비 상태%%'
              OR title ILIKE '%%레일 장비%%'
              OR content ILIKE '%%Jetson%%'
              OR content ILIKE '%%JETSON%%'
          )
        """

    if query_type == "ingress":
        return """
          AND (
              source_type = 'ingress_status'
              OR title ILIKE '%%Ingress%%'
              OR content ILIKE '%%Ingress%%'
              OR content ILIKE '%%수신 서버%%'
              OR content ILIKE '%%통신%%'
              OR content ILIKE '%%LTE%%'
          )
        """

    return ""


def build_lane_penalty_sql(lane_filter) -> str:
    """
    lane_no가 2처럼 단일 값일 수도 있고,
    [1, 2]처럼 비교 대상 배열일 수도 있으므로 둘 다 처리한다.
    """
    if lane_filter is None:
        return ""

    if isinstance(lane_filter, list):
        lanes = []

        for lane in lane_filter:
            try:
                lanes.append(int(lane))
            except (TypeError, ValueError):
                pass
    else:
        try:
            lanes = [int(lane_filter)]
        except (TypeError, ValueError):
            lanes = []

    if not lanes:
        return ""

    conditions = []

    for lane in lanes:
        lane_text = f"{lane}차선"
        lane_road_text = f"{lane}차로"

        conditions.extend([
            f"metadata->>'lane_no' = '{lane}'",
            f"title ILIKE '%%{lane_text}%%'",
            f"content ILIKE '%%{lane_text}%%'",
            f"title ILIKE '%%{lane_road_text}%%'",
            f"content ILIKE '%%{lane_road_text}%%'"
        ])

    return f"""
        CASE
            WHEN {" OR ".join(conditions)}
            THEN 0 ELSE 3
        END
    """


def build_condition_penalty_sql(filters: dict) -> str:
    """
    질문 조건과 chunk가 얼마나 맞는지 penalty로 계산한다.
    낮을수록 조건이 잘 맞는 chunk다.
    """
    penalties = []

    site_id = filters.get("site_id")
    lane_no = filters.get("lane_no")
    cause = filters.get("cause")
    time_range = filters.get("time_range")

    if site_id == "SEOUL_A":
        penalties.append("""
            CASE
                WHEN metadata->>'site_id' = 'SEOUL_A'
                     OR title ILIKE '%%서울%%'
                     OR content ILIKE '%%서울%%'
                THEN 0 ELSE 3
            END
        """)

    if site_id == "SUWON_B":
        penalties.append("""
            CASE
                WHEN metadata->>'site_id' = 'SUWON_B'
                     OR title ILIKE '%%수원%%'
                     OR content ILIKE '%%수원%%'
                THEN 0 ELSE 3
            END
        """)

    if site_id == "INCHEON_C":
        penalties.append("""
            CASE
                WHEN metadata->>'site_id' = 'INCHEON_C'
                     OR title ILIKE '%%인천%%'
                     OR content ILIKE '%%인천%%'
                THEN 0 ELSE 3
            END
        """)

    lane_penalty = build_lane_penalty_sql(lane_no)

    if lane_penalty:
        penalties.append(lane_penalty)

    if cause == "gps":
        penalties.append("""
            CASE
                WHEN metadata->>'cause' = 'gps'
                     OR metadata->>'topic' = 'gps_out_of_area'
                     OR title ILIKE '%%GPS%%'
                     OR content ILIKE '%%GPS%%'
                     OR content ILIKE '%%영역 이탈%%'
                THEN 0 ELSE 3
            END
        """)

    if cause == "camera_delay":
        penalties.append("""
            CASE
                WHEN metadata->>'cause' = 'camera_delay'
                     OR metadata->>'alert_type' = 'CAMERA_DELAY'
                     OR metadata->>'topic' = 'camera_delay'
                     OR title ILIKE '%%카메라%%'
                     OR content ILIKE '%%카메라%%'
                     OR content ILIKE '%%수신 지연%%'
                THEN 0 ELSE 3
            END
        """)

    if cause == "communication":
        penalties.append("""
            CASE
                WHEN metadata->>'cause' = 'communication'
                     OR title ILIKE '%%통신%%'
                     OR content ILIKE '%%통신%%'
                     OR content ILIKE '%%LTE%%'
                     OR content ILIKE '%%데이터 반영%%'
                THEN 0 ELSE 3
            END
        """)

    if time_range:
        penalties.append("""
            CASE
                WHEN title ILIKE '%%13시%%'
                     OR content ILIKE '%%13시%%'
                     OR content ILIKE '%%13시~14시%%'
                THEN 0 ELSE 2
            END
        """)

    if not penalties:
        return "0"

    return " + ".join(penalties)


def build_base_priority_sql(query_type: str, filters: dict) -> str:
    topics = filters.get("topics", [])

    if query_type == "overview":
        case_lines = []

        if "camera" in topics:
            case_lines.append("WHEN metadata->>'alert_type' = 'CAMERA_DELAY' THEN 0")
            case_lines.append("WHEN metadata->>'topic' = 'camera_delay' THEN 2")

        if "edge" in topics:
            case_lines.append("WHEN source_type = 'edge_status' THEN 0")

        if "ingress" in topics:
            case_lines.append("WHEN source_type = 'ingress_status' THEN 0")

        if "settlement" in topics:
            case_lines.append("WHEN source_type = 'settlement' THEN 0")

        if "traffic" in topics:
            case_lines.append("WHEN source_type IN ('passage_event', 'traffic', 'traffic_volume') THEN 0")
            case_lines.append("WHEN content ILIKE '%%통행%%' THEN 1")

        if "gps" in topics:
            case_lines.append("WHEN source_type = 'settlement' THEN 1")
            case_lines.append("WHEN metadata->>'topic' = 'gps_out_of_area' THEN 2")

        if "review" in topics:
            case_lines.append("WHEN content ILIKE '%%검수%%' THEN 2")
            case_lines.append("WHEN content ILIKE '%%차량 판독%%' THEN 2")

        if not case_lines:
            return """
                CASE
                    WHEN source_type = 'alert' THEN 0
                    WHEN source_type = 'settlement' THEN 1
                    WHEN metadata->>'topic' IN ('gps_out_of_area', 'camera_delay') THEN 2
                    WHEN source_type IN ('edge_status', 'ingress_status') THEN 3
                    ELSE 4
                END
            """

        return """
            CASE
                """ + "\n                ".join(case_lines) + """
                ELSE 5
            END
        """

    if query_type == "settlement":
        return """
            CASE
                WHEN source_type = 'settlement' THEN 0
                WHEN metadata->>'topic' = 'gps_out_of_area' THEN 2
                WHEN title ILIKE '%%GPS%%' THEN 2
                WHEN source_type = 'guide' THEN 3
                ELSE 4
            END
        """

    if query_type == "traffic":
        return """
            CASE
                WHEN source_type IN ('passage_event', 'traffic', 'traffic_volume') THEN 0
                WHEN title ILIKE '%%통행%%' THEN 1
                WHEN content ILIKE '%%통행%%' THEN 1
                ELSE 4
            END
        """

    if query_type == "camera":
        return """
            CASE
                WHEN metadata->>'alert_type' = 'CAMERA_DELAY' THEN 0
                WHEN metadata->>'topic' = 'camera_delay' THEN 0
                WHEN source_type = 'guide' THEN 1
                ELSE 2
            END
        """

    if query_type == "gps":
        return """
            CASE
                WHEN metadata->>'topic' = 'gps_out_of_area' THEN 0
                WHEN source_type = 'settlement' THEN 1
                WHEN source_type = 'guide' THEN 2
                ELSE 3
            END
        """

    if query_type == "edge":
        return """
            CASE
                WHEN source_type = 'edge_status' THEN 0
                ELSE 1
            END
        """

    if query_type == "ingress":
        return """
            CASE
                WHEN source_type = 'ingress_status' THEN 0
                ELSE 1
            END
        """

    return "1"


def build_priority_sql(query_type: str, filters: dict) -> str:
    base_priority_sql = build_base_priority_sql(query_type, filters)
    condition_penalty_sql = build_condition_penalty_sql(filters)

    return f"""
        (
            ({base_priority_sql}) * 10
            + ({condition_penalty_sql})
        ) AS priority
    """


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        connect_timeout=DB_CONNECT_TIMEOUT_SEC
    )


def keyword_search_chunks(query_type: str, filters: dict, limit: int = 5):
    """
    빠른 검색용 함수.
    Ollama embedding을 호출하지 않고 DB 조건/우선순위만으로 검색한다.
    """
    filter_sql = build_filter_sql(query_type, filters)
    priority_sql = build_priority_sql(query_type, filters)

    conn = connect_db()

    try:
        with conn.cursor() as cur:
            sql = f"""
                SELECT
                    id,
                    source_type,
                    title,
                    content,
                    metadata,
                    0.0::float AS distance,
                    {priority_sql}
                FROM ai_knowledge_chunk
                WHERE 1 = 1
                {filter_sql}
                ORDER BY priority ASC, id ASC
                LIMIT %s
            """

            cur.execute(sql, (limit,))
            rows = cur.fetchall()

            if rows:
                return rows

            fallback_sql = """
                SELECT
                    id,
                    source_type,
                    title,
                    content,
                    metadata,
                    999.0::float AS distance,
                    999 AS priority
                FROM ai_knowledge_chunk
                WHERE source_type IN ('settlement', 'alert', 'guide', 'edge_status', 'ingress_status')
                ORDER BY id ASC
                LIMIT %s
            """

            cur.execute(fallback_sql, (limit,))
            return cur.fetchall()

    finally:
        conn.close()


def vector_search_chunks(question: str, query_type: str, filters: dict, limit: int = 5):
    """
    기존 벡터 검색 함수.
    USE_VECTOR_SEARCH=true일 때만 사용한다.
    """
    question_embedding = get_embedding(question)
    vector_text = to_pgvector(question_embedding)

    filter_sql = build_filter_sql(query_type, filters)
    priority_sql = build_priority_sql(query_type, filters)

    conn = connect_db()

    try:
        with conn.cursor() as cur:
            sql = f"""
                SELECT
                    id,
                    source_type,
                    title,
                    content,
                    metadata,
                    embedding <=> %s::vector AS distance,
                    {priority_sql}
                FROM ai_knowledge_chunk
                WHERE embedding IS NOT NULL
                {filter_sql}
                ORDER BY priority ASC, embedding <=> %s::vector
                LIMIT %s
            """

            cur.execute(
                sql,
                (
                    vector_text,
                    vector_text,
                    limit
                )
            )

            rows = cur.fetchall()

            if rows:
                return rows

            fallback_sql = """
                SELECT
                    id,
                    source_type,
                    title,
                    content,
                    metadata,
                    embedding <=> %s::vector AS distance,
                    999 AS priority
                FROM ai_knowledge_chunk
                WHERE embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
            """

            cur.execute(
                fallback_sql,
                (
                    vector_text,
                    vector_text,
                    limit
                )
            )

            return cur.fetchall()

    finally:
        conn.close()


def search_chunks(question: str, limit: int = 5, route_detail: dict | None = None):
    detail = route_detail or analyze_question_detail(question)

    status = detail.get("status", "ok")
    query_type = detail.get("query_type", "unknown")
    filters = detail.get("filters", {})

    # 라우터에서 막은 질문은 embedding / DB 검색을 하지 않는다.
    if is_search_blocked_status(status):
        return status, []

    if query_type == "unknown":
        return "missing_intent", []

    try:
        if USE_VECTOR_SEARCH:
            rows = vector_search_chunks(
                question=question,
                query_type=query_type,
                filters=filters,
                limit=limit
            )
        else:
            rows = keyword_search_chunks(
                query_type=query_type,
                filters=filters,
                limit=limit
            )

        return query_type, rows

    except (OperationalError, requests.exceptions.RequestException, RuntimeError) as e:
        print(f"[search_chunks] 검색 오류: {e}")
        return query_type, []

    except Exception as e:
        print(f"[search_chunks] 예상하지 못한 오류: {e}")
        return query_type, []


def print_results(question: str, query_type: str, results, route_detail: dict | None = None):
    detail = route_detail or analyze_question_detail(question)

    request_mode = detail.get("request_mode", "")
    status = detail.get("status", "ok")
    filters = detail.get("filters", {})
    message = detail.get("message", "")
    confidence = detail.get("confidence", 0.0)

    print(f"\n질문: {question}")
    print(f"요청모드: {request_mode}")
    print(f"분류: {query_type}")
    print(f"상태: {status}")
    print(f"조건: {filters}")
    print(f"신뢰도: {confidence}")
    print(f"검색 방식: {'vector' if USE_VECTOR_SEARCH else 'keyword'}")
    print("\n검색 결과:")

    if is_search_blocked_status(status):
        print(message)
        return

    if not results:
        print("검색 결과가 없습니다.")
        return

    for row in results:
        chunk_id, source_type, title, content, metadata, distance, priority = row

        print("-" * 80)
        print(f"id: {chunk_id}")
        print(f"source_type: {source_type}")
        print(f"title: {title}")
        print(f"priority: {priority}")
        print(f"distance: {distance}")
        print(f"content: {content}")
        print(f"metadata: {metadata}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('사용법: python search_chunks.py "질문 내용"')
        sys.exit(1)

    question = sys.argv[1]

    route_detail = analyze_question_detail(question)
    query_type, results = search_chunks(question, route_detail=route_detail)
    print_results(question, query_type, results, route_detail)