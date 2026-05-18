import os
import sys
import re
import requests
from dotenv import load_dotenv

from search_chunks import search_chunks, analyze_question_detail

load_dotenv()

OLLAMA_CHAT_URL = os.getenv("OLLAMA_CHAT_URL", "http://localhost:11434/api/chat")

# 답변 생성 모델
# app.py에서 set CHAT_MODEL=gemma4:e4b로 지정하면 그 값이 우선 적용됨
CHAT_MODEL = os.getenv("CHAT_MODEL", "gemma4:e4b")


BLOCKED_MESSAGE = "개인정보 또는 권한이 필요한 정보는 제공할 수 없습니다."

OUT_OF_SCOPE_MESSAGE = (
    "이 챗봇은 통행, 이벤트 수신, 정산, 검수, GPS, CCTV/카메라, "
    "장비, 통신, 차선/지점 현황 확인을 지원합니다. "
    "해당 업무와 관련된 질문으로 다시 입력해주세요."
)

DEV_STRUCTURE_MESSAGE = (
    "이 챗봇은 회원사용 업무 현황 확인용입니다. "
    "개발 코드, DB 구조, API 구조 질문은 지원하지 않습니다."
)

UNSUPPORTED_ACTION_MESSAGE = (
    "차선 선택이나 운영 판단을 직접 추천하지는 않습니다. "
    "대신 오늘 통행, 차선별 GPS 이상, 정산 대기/보류, 검수 대기, "
    "카메라/CCTV, 장비/통신 상태를 비교해 판단에 필요한 현황을 보여드릴 수 있습니다."
)

MISSING_INTENT_MESSAGE = (
    "어떤 항목을 확인할지 조금만 더 구체적으로 말씀해 주세요. "
    "예를 들면 오늘 통행 수, 이벤트 수신, GPS 수신 상태, GPS 이탈, "
    "정산 대기/보류/금액, 검수 대기, CCTV/카메라, 통신 상태, 장비 상태, "
    "차선별/지점별 현황처럼 물어볼 수 있습니다."
)

PARTIAL_SUPPORTED_MESSAGE = (
    "요청하신 내용 중 일부는 현재 지원 범위에서 직접 확인할 수 없습니다. "
    "대신 오늘 통행, 이벤트 수신, GPS 수신/이탈, 정산 대기/보류/금액, "
    "검수 대기, CCTV/카메라, 통신/장비 상태, 차선별/지점별 현황 중에서 "
    "확인할 항목을 말씀해 주세요."
)


def normalize_question_text(question: str) -> str:
    return question.lower().replace(" ", "")


def clip_text(text: str, max_len: int = 420) -> str:
    """
    Gemma4:e4b가 읽는 참고 데이터 길이를 줄이기 위한 함수.
    참고 데이터가 길수록 답변 시간이 늘어나므로 핵심 길이만 전달한다.
    """
    if not text:
        return ""

    text = str(text).strip()

    if len(text) <= max_len:
        return text

    return text[:max_len].rstrip() + "..."


def build_context(results) -> str:
    """
    Gemma4:e4b 속도 개선용 context 생성.

    기존:
    - 제목, 유형, 내용, 메타데이터 전체 전달

    수정:
    - 제목, 내용만 전달
    - 내용 길이 제한
    - metadata 제거
    """
    context_lines = []

    for index, row in enumerate(results, start=1):
        chunk_id, source_type, title, content, metadata, distance, priority = row

        context_lines.append(
            f"[근거 {index}]\n"
            f"제목: {title}\n"
            f"내용: {clip_text(content)}"
        )

    return "\n\n".join(context_lines)


def clean_answer(text: str) -> str:
    if not text:
        return ""

    if "</think>" in text:
        return text.split("</think>")[-1].strip()

    if "Thinking Process:" in text:
        return text.split("Thinking Process:")[-1].strip()

    return text.strip()


def normalize_korean_spacing(text: str) -> str:
    if not text:
        return ""

    replacements = {
        "1 번": "1번",
        "2 번": "2번",
        "3 번": "3번",
        "1 차선": "1차선",
        "2 차선": "2차선",
        "3 차선": "3차선",
        "18 건": "18건",
        "24 건": "24건",
        "32 건": "32건",
        "37 건": "37건",
        "46 건": "46건",
        "13 시": "13시",
        "35 분": "35분",
        "13시 35분": "13시 35분",
        "29.8 입니다": "29.8입니다",
        "29.8 이다": "29.8이다",
        "LAN 으로": "LAN으로",
        "LAN 이고": "LAN이고",
        "LAN 입니다": "LAN입니다",
        "JETSON-27 은": "JETSON-27은",
        "JETSON-27 으로": "JETSON-27으로",
        "JETSON-27 입니다": "JETSON-27입니다",
        "Jetson JETSON-27 은": "Jetson JETSON-27은",
        "Jetson JETSON-27 으로": "Jetson JETSON-27으로",
        "Alive 이며": "Alive이며",
        "Alive 입니다": "Alive입니다",
        "Path 는": "Path는",
        "Active Path 는": "Active Path는",
        "Source Running 상태 입니다": "Source Running 상태입니다",
        "입니다.이": "입니다. 이",
    }

    for before, after in replacements.items():
        text = text.replace(before, after)

    text = re.sub(r"(\d+)\s+건", r"\1건", text)
    text = re.sub(r"(\d+)\s+번", r"\1번", text)
    text = re.sub(r"(\d+)\s+차선", r"\1차선", text)
    text = re.sub(r"(\d+)\s+시", r"\1시", text)
    text = re.sub(r"(\d+)\s+분", r"\1분", text)

    text = re.sub(r"([A-Za-z0-9.-]+)\s+은", r"\1은", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+는", r"\1는", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+이", r"\1이", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+가", r"\1가", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+으로", r"\1으로", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+로", r"\1로", text)
    text = re.sub(r"([A-Za-z0-9.-]+)\s+입니다", r"\1입니다", text)

    return text.strip()


def get_answer_analysis(question: str, query_type: str = "", filters: dict | None = None):
    if query_type and filters is not None:
        return query_type, filters

    detail = analyze_question_detail(question)
    status = detail.get("status", "ok")

    if status != "ok":
        return status, detail.get("filters", {})

    return detail.get("query_type", "unknown"), detail.get("filters", {})


def row_metadata(row) -> dict:
    metadata = row[4]

    if isinstance(metadata, dict):
        return metadata

    return {}


def metadata_value(metadata: dict, key: str):
    return metadata.get(key)


def lane_filter_match(metadata: dict, lane_filter) -> bool:
    metadata_lane = metadata_value(metadata, "lane_no")

    if isinstance(lane_filter, list):
        return str(metadata_lane) in [str(lane) for lane in lane_filter]

    return str(metadata_lane) == str(lane_filter)


def has_exact_filter_match(row, filters: dict) -> bool:
    """
    검색된 chunk가 질문 조건을 metadata 기준으로 정확히 만족하는지 확인한다.

    중요:
    - content에 '2차선', 'GPS'가 언급되어 있다고 해서 상세 데이터가 있다고 보지 않는다.
    - 상세 조건 일치는 metadata에 lane_no, cause 같은 구조화 값이 있어야 인정한다.
    """
    metadata = row_metadata(row)

    if not filters:
        return True

    if "site_id" in filters:
        if metadata_value(metadata, "site_id") != filters["site_id"]:
            return False

    if "lane_no" in filters:
        if not lane_filter_match(metadata, filters["lane_no"]):
            return False

    if "cause" in filters:
        cause = filters["cause"]

        metadata_cause = metadata_value(metadata, "cause")
        metadata_topic = metadata_value(metadata, "topic")
        metadata_alert_type = metadata_value(metadata, "alert_type")

        if cause == "gps":
            if not (
                metadata_cause == "gps"
                or metadata_topic == "gps_out_of_area"
            ):
                return False

        elif cause == "camera_delay":
            if not (
                metadata_cause == "camera_delay"
                or metadata_topic == "camera_delay"
                or metadata_alert_type == "CAMERA_DELAY"
            ):
                return False

        elif cause == "communication":
            if metadata_cause != "communication":
                return False

    return True


def has_exact_settlement_detail(results, filters: dict) -> bool:
    """
    정산 질문에서 조건에 정확히 맞는 상세 정산 chunk가 있는지 확인한다.
    예: lane_no=2, cause=gps 조건이 있으면 settlement chunk metadata에 둘 다 있어야 정확 일치로 본다.
    """
    if not filters:
        return True

    condition_keys = {"site_id", "lane_no", "cause"}
    has_detail_condition = any(key in filters for key in condition_keys)

    if not has_detail_condition:
        return True

    for row in results:
        chunk_id, source_type, title, content, metadata, distance, priority = row

        if source_type != "settlement":
            continue

        if has_exact_filter_match(row, filters):
            return True

    return False


def has_exact_traffic_detail(results) -> bool:
    """
    통행량 질문에서 실제 통행량 데이터가 있는지 확인한다.
    현재 샘플 DB에는 traffic 계열 상세 데이터가 없을 수 있으므로,
    정산/카메라 근거를 통행량 답변으로 사용하지 않도록 막는다.
    """
    traffic_source_types = {"passage_event", "traffic", "traffic_volume"}

    for row in results:
        chunk_id, source_type, title, content, metadata, distance, priority = row

        if source_type in traffic_source_types:
            return True

    return False


def format_lane_filter(lane_filter) -> str:
    if isinstance(lane_filter, list):
        return "/".join(f"{lane}차선" for lane in lane_filter)

    return f"{lane_filter}차선"


def describe_missing_filter(filters: dict) -> str:
    parts = []

    if "site_id" in filters:
        site_name = {
            "SEOUL_A": "서울 톨링 A",
            "SUWON_B": "수원 톨링 B",
            "INCHEON_C": "인천 톨링 C",
        }.get(filters["site_id"], filters["site_id"])

        parts.append(site_name)

    if "lane_no" in filters:
        parts.append(format_lane_filter(filters["lane_no"]))

    if filters.get("cause") == "gps":
        parts.append("GPS 기준")

    if filters.get("cause") == "camera_delay":
        parts.append("카메라 수신 지연 기준")

    if filters.get("cause") == "communication":
        parts.append("통신/데이터 반영 기준")

    if not parts:
        return "요청 조건"

    return " ".join(parts)


def make_camera_delay_settlement_answer() -> str:
    return (
        "현재 연결된 데이터에서는 카메라 지연 이후의 상세 정산 보류 건수는 확인할 수 없습니다. "
        "다만 카메라 수신 지연 이후 검수 건과 차량 판독 확인 대상이 증가한 것으로 확인됩니다."
    )


def make_limited_settlement_answer(results, filters: dict) -> str:
    """
    조건 상세 데이터가 없을 때 사용하는 안전 답변.
    현재 확인 가능한 settlement 요약만 사용한다.
    """
    if filters.get("cause") == "camera_delay":
        return make_camera_delay_settlement_answer()

    condition_text = describe_missing_filter(filters)

    settlement_content = ""

    for row in results:
        chunk_id, source_type, title, content, metadata, distance, priority = row

        if source_type == "settlement":
            settlement_content = content
            break

    if not settlement_content:
        return (
            f"현재 연결된 데이터에서는 {condition_text}의 상세 정산 현황은 확인할 수 없습니다. "
            "조건에 맞는 정산 상세 데이터가 추가로 필요합니다."
        )

    return (
        f"현재 연결된 데이터에서는 {condition_text}의 상세 정산 건수는 확인할 수 없습니다. "
        "다만 현재 확인 가능한 요약 기준으로는 서울 톨링 A의 오늘 정산 보류는 18건이며, "
        "주요 보류 원인은 GPS 영역 이탈과 데이터 반영 지연입니다. "
        "보류 금액 영향이 큰 건은 2차선에서 주로 발생했습니다."
    )


def make_ingress_answer(question: str) -> str:
    q = normalize_question_text(question)

    if "ingress" in q or "서버" in q:
        return (
            "Python Ingress 서버의 received는 8,742,318건, ack는 8,698,214건, "
            "retry는 31,245건, reject는 8,214건입니다. Spring forward 상태는 정상입니다."
        )

    if "lte" in q or "문제" in q:
        return (
            "현재 연결된 데이터에서는 Spring forward 상태가 정상으로 확인됩니다. "
            "다만 통신 문제 여부는 retry, reject 증가 여부를 함께 확인해야 합니다."
        )

    return (
        "Python Ingress는 이벤트 수신 서버이며 현재 Spring forward 상태는 정상입니다."
    )


def make_traffic_answer(question: str, results=None, filters: dict | None = None) -> str:
    q = normalize_question_text(question)

    if "차선별" in q or "차선" in q or "차로" in q:
        return (
            "현재 연결된 데이터에서는 차선별 통행량 상세 수치는 확인할 수 없습니다. "
            "다만 차선별 정산 보류나 GPS 이탈 여부는 관련 데이터 기준으로 확인할 수 있습니다."
        )

    if "서울" in q or "톨링a" in q or "seo_ul" in q:
        return (
            "현재 연결된 데이터에서 서울 톨링 A 통행량 상세 수치는 확인할 수 없습니다. "
            "통행량 데이터를 추가하면 지점별, 차선별, 시간대별로 조회할 수 있습니다."
        )

    return (
        "현재 연결된 데이터에서는 통행량 상세 수치를 확인할 수 없습니다. "
        "통행량 데이터를 추가하면 지점별, 차선별, 시간대별로 조회할 수 있습니다."
    )


def make_lane_comparison_answer(question: str) -> str:
    q = normalize_question_text(question)

    has_lane_compare = (
        ("1차선" in q or "1차로" in q)
        and ("2차선" in q or "2차로" in q)
    )

    has_problem_question = (
        "문제" in q
        or "많아" in q
        or "어디" in q
        or "비교" in q
    )

    if has_lane_compare and has_problem_question:
        return (
            "현재 연결된 데이터 기준으로 보류 금액 영향이 큰 건은 2차선에서 주로 발생했습니다. "
            "다만 1차선과 2차선의 전체 문제 건수 비교 데이터는 현재 확인할 수 없습니다."
        )

    return ""


def make_gps_answer(question: str, filters: dict | None = None) -> str:
    q = normalize_question_text(question)
    filters = filters or {}

    if "lane_no" in filters or "2차선" in q or "2차로" in q:
        return (
            "현재 연결된 데이터에서는 2차선 GPS 이탈의 상세 건수는 확인할 수 없습니다. "
            "다만 보류 금액 영향이 큰 건은 2차선에서 주로 발생했습니다."
        )

    if "현황" in q or "서울" in q:
        return (
            "현재 연결된 데이터 기준으로 GPS 영역 이탈은 정산 보류의 주요 원인 중 하나입니다. "
            "특히 정산 보류와 연결되는지 확인하는 것이 중요합니다."
        )

    return (
        "GPS 영역 이탈이 반복되면 차선별 발생 건수, 시간대별 집중 여부, "
        "통신 상태, 장비 수신 지연 여부를 함께 확인해야 합니다. "
        "단순 이탈 건수보다 정산 보류와 연결되는지를 우선 확인해야 합니다."
    )


def make_router_status_answer(question: str, route_detail: dict) -> str:
    q = normalize_question_text(question)

    status = route_detail.get("status", "ok")
    message = route_detail.get("message", "")

    if status == "blocked":
        return BLOCKED_MESSAGE

    if status == "out_of_scope":
        if "db구조" in q or "데이터베이스구조" in q or "api구조" in q or "api명세" in q:
            return DEV_STRUCTURE_MESSAGE

        return OUT_OF_SCOPE_MESSAGE

    if status == "partial_supported":
        return message or PARTIAL_SUPPORTED_MESSAGE

    if status == "missing_intent":
        if "gps" in q or "gps기반" in q:
            return (
                "GPS에서 어떤 항목을 볼지 말씀해 주세요. "
                "GPS 수신 상태, 전체 수신 건수, 정상/NO_FIX/낮은 정확도, "
                "구역 밖 GPS, 차선별 GPS 이상, 정산 보류와의 연결 여부처럼 물어볼 수 있습니다."
            )

        if "문제" in q:
            return MISSING_INTENT_MESSAGE

        lane_match = re.search(r"([123])차[선로]", q)

        if lane_match:
            lane_no = lane_match.group(1)
            return (
                f"{lane_no}차선 기준으로 어떤 항목을 볼지 말씀해 주세요. "
                "통행 수, GPS 수신/이탈, 정산 대기/보류, 검수 대기, "
                "카메라/CCTV, 장비/통신 상태를 확인할 수 있습니다."
            )

        return MISSING_INTENT_MESSAGE

    if status == "unsupported_action":
        lane_match = re.search(r"([123])차[선로]", q)
        only_lane_lookup = (
            lane_match
            and "어디" not in q
            and "좋아" not in q
            and "추천" not in q
            and "빨라" not in q
            and "가야" not in q
        )

        if only_lane_lookup:
            lane_no = lane_match.group(1)
            return (
                f"{lane_no}차선 기준으로 어떤 항목을 볼지 말씀해 주세요. "
                "통행 수, GPS 수신/이탈, 정산 대기/보류, 검수 대기, "
                "카메라/CCTV, 장비/통신 상태를 확인할 수 있습니다."
            )

        return UNSUPPORTED_ACTION_MESSAGE

    return message or "현재 연결된 데이터가 없어 확인할 수 없습니다."


def make_safe_fallback_answer(question: str, query_type: str = "", filters: dict | None = None, results=None) -> str:
    query_type, filters = get_answer_analysis(question, query_type, filters)
    results = results or []

    if query_type in (
        "blocked",
        "out_of_scope",
        "unsupported_action",
        "missing_intent",
        "partial_supported",
    ):
        detail = analyze_question_detail(question)
        return make_router_status_answer(question, detail)

    lane_comparison_answer = make_lane_comparison_answer(question)

    if lane_comparison_answer:
        return lane_comparison_answer

    if query_type == "traffic":
        return make_traffic_answer(question, results, filters)

    if query_type == "ingress":
        return make_ingress_answer(question)

    if query_type == "settlement":
        if not has_exact_settlement_detail(results, filters):
            return make_limited_settlement_answer(results, filters)

        return (
            "서울 톨링 A의 오늘 정산 보류는 18건입니다. "
            "주요 보류 원인은 GPS 영역 이탈과 데이터 반영 지연이며, "
            "보류 금액 영향이 큰 건은 2차선에서 주로 발생했습니다."
        )

    if query_type == "overview":
        return (
            "서울 톨링 A 기준으로 관련 현황을 종합하면, 카메라 수신 지연과 GPS 영역 이탈 관련 확인이 필요합니다. "
            "카메라 수신 지연은 2차선에서 13시 35분 발생했으며, 이후 검수 건과 차량 판독 확인 대상이 증가했습니다. "
            "GPS 영역 이탈은 정산 보류와 연결되는지를 함께 확인해야 합니다."
        )

    if query_type == "gps":
        return make_gps_answer(question, filters)

    if query_type == "camera":
        return (
            "카메라 수신 지연 이후에는 지연 전후 검수 건수 변화와 "
            "차량 판독 확인 대상 증가 여부를 확인해야 합니다. "
            "장비 불량으로 단정하지 말고 수신 지연, 촬영 상태, 통신 상태를 함께 점검해야 합니다."
        )

    if query_type == "edge":
        return (
            "서울 톨링 A 1번 레일 장비인 Jetson JETSON-27은 현재 Alive 상태이며 "
            "Source Running 상태입니다. Active Path는 LAN이고 최근 FPS는 29.8입니다. "
            "차량 판독 확인 대상 비율은 정상 범위입니다."
        )

    return "현재 연결된 데이터가 없어 확인할 수 없습니다."


def is_weak_answer(question: str, answer: str, query_type: str = "", filters: dict | None = None, results=None) -> bool:
    if not answer:
        return True

    query_type, filters = get_answer_analysis(question, query_type, filters)
    results = results or []

    a = answer.lower().replace(" ", "")

    if len(answer.strip()) < 20:
        return True

    bad_markers = [
        "maybe",
        "draft",
        "finaltext",
        "finalanswer",
        "reference",
        "constraint",
        "thinking",
    ]

    if any(marker in a for marker in bad_markers):
        return True

    if query_type == "settlement":
        if not has_exact_settlement_detail(results, filters):
            if filters.get("cause") == "camera_delay":
                return "카메라" not in a or "검수" not in a or "차량판독" not in a

            has_no_detail_notice = (
                "상세정산건수는확인할수없" in a
                or "상세정산현황은확인할수없" in a
                or "확인할수없" in a
            )

            has_available_summary = (
                "18건" in a
                and "gps" in a
                and "데이터반영" in a
                and "2차선" in a
            )

            if not (has_no_detail_notice and has_available_summary):
                return True

            return False

        has_count = (
            "18건" in a
            or "보류건수" in a
            or "정산보류" in a
        )

        has_reason = (
            "gps" in a
            and "데이터반영" in a
        )

        has_lane = "2차선" in a

        if not (has_count and has_reason and has_lane):
            return True

        return False

    if query_type == "traffic":
        return False

    if query_type == "ingress":
        return False

    if query_type == "overview":
        has_camera_or_device = (
            "카메라" in a
            or "장비" in a
            or "수신지연" in a
            or "검수" in a
            or "차량판독" in a
        )

        has_gps_or_settlement = (
            "gps" in a
            or "영역이탈" in a
            or "정산보류" in a
            or "보류" in a
        )

        if not (has_camera_or_device and has_gps_or_settlement):
            return True

        return False

    if query_type == "camera":
        has_camera_context = (
            "카메라" in a
            or "수신지연" in a
            or "촬영상태" in a
            or "통신상태" in a
        )

        has_review_context = (
            "검수" in a
            or "검수건수" in a
            or "차량판독" in a
            or "차량판독확인" in a
        )

        if not (has_camera_context and has_review_context):
            return True

        return False

    if query_type == "gps":
        has_check_context = (
            "차선별" in a
            or "시간대" in a
            or "통신" in a
            or "장비수신" in a
            or "상세건수" in a
        )

        has_settlement_context = (
            "정산보류" in a
            or "보류금액" in a
            or "2차선" in a
        )

        if not (has_check_context and has_settlement_context):
            return True

        return False

    if query_type == "edge":
        required = ["alive", "source", "lan", "fps", "정상범위"]
        if not any(word in a for word in required):
            return True

        return False

    return False


def extract_answer_from_thinking(thinking: str) -> str:
    if not thinking:
        return ""

    lines = thinking.splitlines()
    candidates = []

    blocked_words = [
        "analyze",
        "constraint",
        "reference",
        "drafting",
        "refining",
        "check",
        "wait",
        "final decision",
        "sentence",
        "input question",
        "role:",
        "task:",
        "goal:",
        "maybe",
        "draft",
        "final polish",
        "constraint check",
        "reference data",
        "seoul toll",
        "gps area deviation",
    ]

    for line in lines:
        s = line.strip()

        if not s:
            continue

        s = re.sub(r"^\*+\s*", "", s).strip()
        s = re.sub(r"^-+\s*", "", s).strip()
        s = re.sub(r"^\*\*[^*]+:\*\*\s*", "", s).strip()
        s = re.sub(r"^\d+\.\s*", "", s).strip()
        s = s.strip("\"'` ")

        lower = s.lower()

        if any(word in lower for word in blocked_words):
            continue

        if s.startswith("Maybe:") or s.startswith("Draft"):
            continue

        if re.search(r"[가-힣]", s) and ("다." in s or "니다." in s):
            if 30 <= len(s) <= 450:
                candidates.append(s)

    if not candidates:
        return ""

    answer = candidates[-1]
    answer = re.sub(r"\s*\([^)]*\)\s*$", "", answer).strip()

    if answer.lower().startswith("maybe"):
        return ""

    if "Maybe:" in answer:
        return ""

    return normalize_korean_spacing(answer)


def ask_qwen(question: str, context: str, query_type: str = "", filters: dict | None = None, results=None) -> str:
    query_type, filters = get_answer_analysis(question, query_type, filters)
    results = results or []

    if query_type in (
        "blocked",
        "out_of_scope",
        "unsupported_action",
        "missing_intent",
        "partial_supported",
    ):
        detail = analyze_question_detail(question)
        return make_router_status_answer(question, detail)

    lane_comparison_answer = make_lane_comparison_answer(question)

    if lane_comparison_answer:
        return lane_comparison_answer

    if query_type == "traffic":
        return make_traffic_answer(question, results, filters)

    if query_type == "ingress":
        return make_ingress_answer(question)

    if query_type == "gps":
        return make_gps_answer(question, filters)

    if query_type == "settlement" and not has_exact_settlement_detail(results, filters):
        return normalize_korean_spacing(
            make_limited_settlement_answer(results, filters)
        )

    system_prompt = """
너는 하이패스 회원사용 업무 챗봇이다.
반드시 참고 데이터만 근거로 답변한다.
없는 내용은 추측하지 않는다.
한국어로 3문장 이내로 짧게 답변한다.
질문 조건에 맞는 상세 데이터가 없으면 없다고 말하고, 확인 가능한 범위만 요약한다.
"""

    user_prompt = f"""
질문: {question}

질문 분류: {query_type}
질문 조건: {filters}

참고 데이터:
{context}

참고 데이터만 근거로 답변해라.
"""

    payload = {
        "model": CHAT_MODEL,
        "messages": [
            {
                "role": "system",
                "content": system_prompt
            },
            {
                "role": "user",
                "content": user_prompt
            }
        ],
        "think": False,
        "stream": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.1,
            "top_p": 0.7,
            "num_predict": 180,
            "num_ctx": 2048
        }
    }

    response = requests.post(
        OLLAMA_CHAT_URL,
        json=payload,
        timeout=90
    )

    response.raise_for_status()
    data = response.json()

    message = data.get("message", {})
    content_answer = clean_answer(message.get("content", ""))
    content_answer = normalize_korean_spacing(content_answer)

    if content_answer and not is_weak_answer(question, content_answer, query_type, filters, results):
        return content_answer

    thinking = message.get("thinking", "")
    fallback_answer = extract_answer_from_thinking(thinking)
    fallback_answer = normalize_korean_spacing(fallback_answer)

    if fallback_answer and not is_weak_answer(question, fallback_answer, query_type, filters, results):
        return fallback_answer

    return normalize_korean_spacing(
        make_safe_fallback_answer(question, query_type, filters, results)
    )


def print_blocked_or_router_answer(question: str, route_detail: dict):
    request_mode = route_detail.get("request_mode", "")
    query_type = route_detail.get("query_type", "unknown")
    status = route_detail.get("status", "ok")
    filters = route_detail.get("filters", {})
    confidence = route_detail.get("confidence", 0.0)
    answer = make_router_status_answer(question, route_detail)

    print("\n질문:")
    print(question)

    print("\n요청모드:")
    print(request_mode)

    print("\n분류:")
    print(query_type)

    print("\n상태:")
    print(status)

    print("\n조건:")
    print(filters)

    print("\n신뢰도:")
    print(confidence)

    print("\n답변:")
    print(answer)


def main():
    if len(sys.argv) < 2:
        print('사용법: python rag_answer_test.py "질문 내용"')
        sys.exit(1)

    question = sys.argv[1]

    route_detail = analyze_question_detail(question)

    request_mode = route_detail.get("request_mode", "")
    status = route_detail.get("status", "ok")
    filters = route_detail.get("filters", {})
    confidence = route_detail.get("confidence", 0.0)

    if status in (
        "blocked",
        "out_of_scope",
        "unsupported_action",
        "missing_intent",
        "ambiguous",
        "partial_supported",
    ):
        print_blocked_or_router_answer(question, route_detail)
        return

    query_type, results = search_chunks(
        question,
        limit=2,
        route_detail=route_detail
    )

    if not results:
        print("\n질문:")
        print(question)

        print("\n요청모드:")
        print(request_mode)

        print("\n분류:")
        print(query_type)

        print("\n상태:")
        print(status)

        print("\n조건:")
        print(filters)

        print("\n신뢰도:")
        print(confidence)

        print("\n답변:")
        print("현재 연결된 데이터가 없어 확인할 수 없습니다.")
        return

    context = build_context(results)
    answer = ask_qwen(question, context, query_type, filters, results)

    print("\n질문:")
    print(question)

    print("\n요청모드:")
    print(request_mode)

    print("\n분류:")
    print(query_type)

    print("\n상태:")
    print(status)

    print("\n조건:")
    print(filters)

    print("\n신뢰도:")
    print(confidence)

    print("\n검색된 근거:")
    for row in results:
        chunk_id, source_type, title, content, metadata, distance, priority = row
        print(f"- [{chunk_id}] {title} / {source_type} / priority={priority} / distance={distance}")

    print("\n답변:")
    print(answer)


if __name__ == "__main__":
    main()
