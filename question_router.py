import os
import sys
import json
import re
import requests
from dotenv import load_dotenv

load_dotenv()

OLLAMA_CHAT_URL = os.getenv("OLLAMA_CHAT_URL", "http://localhost:11434/api/chat")
ROUTER_MODEL = os.getenv("ROUTER_MODEL", "hifive-coder-qwen35-lite:4b")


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


def normalize_question(question: str) -> str:
    return question.lower().replace(" ", "")


def has_business_signal(q: str) -> bool:
    business_keywords = [
        "정산", "보류", "금액", "요금", "통행료",
        "통행량", "통행건수", "통행수", "통행이벤트",
        "gps", "영역이탈", "이탈",
        "카메라", "수신지연", "촬영",
        "장비", "jetson", "젯슨",
        "ingress", "수신서버", "통신", "lte",
        "검수", "판독", "차량판독", "확인대상",
        "차선", "차로", "톨링", "하이패스"
    ]

    return any(keyword in q for keyword in business_keywords)


def build_missing_intent_message(question: str, filters: dict | None = None) -> str:
    q = normalize_question(question)
    filters = filters or {}

    lane_no = filters.get("lane_no")

    if lane_no is None:
        lane_match = re.search(r"([123])차[선로]", q)

        if lane_match:
            lane_no = int(lane_match.group(1))

    if lane_no is not None:
        if isinstance(lane_no, list):
            lane_text = "/".join(f"{lane}차선" for lane in lane_no)
        else:
            lane_text = f"{lane_no}차선"

        return (
            f"{lane_text} 기준으로 어떤 항목을 볼지 말씀해 주세요. "
            "통행 수, GPS 수신/이탈, 정산 대기/보류, 검수 대기, "
            "카메라/CCTV, 장비/통신 상태를 확인할 수 있습니다."
        )

    if "gps" in q or "gps기반" in q or "gps기준" in q:
        return (
            "GPS에서 어떤 항목을 볼지 말씀해 주세요. "
            "GPS 수신 상태, 전체 수신 건수, 정상/NO_FIX/낮은 정확도, "
            "구역 밖 GPS, 차선별 GPS 이상, 정산 보류와의 연결 여부처럼 물어볼 수 있습니다."
        )

    return MISSING_INTENT_MESSAGE


def is_lane_problem_comparison(question: str) -> bool:
    q = normalize_question(question)

    has_lane_1 = "1차선" in q or "1차로" in q or "1번차선" in q or "1번차로" in q
    has_lane_2 = "2차선" in q or "2차로" in q or "2번차선" in q or "2번차로" in q
    has_lane_3 = "3차선" in q or "3차로" in q or "3번차선" in q or "3번차로" in q

    lane_count = sum([has_lane_1, has_lane_2, has_lane_3])

    comparison_words = [
        "어디", "어느", "중", "비교", "문제", "많아", "많은", "더",
        "심해", "높아", "낮아", "차이"
    ]

    return lane_count >= 2 and any(word in q for word in comparison_words)


def infer_guide_query_type(question: str) -> str:
    q = normalize_question(question)

    guide_words = [
        "뭘봐", "뭐봐", "무엇을봐", "어떻게확인", "확인해야",
        "대응", "조치", "점검", "봐야", "반복되면", "발생하면"
    ]

    has_guide_intent = any(word in q for word in guide_words)

    if not has_guide_intent:
        return ""

    if "gps" in q or "영역이탈" in q or "gps이탈" in q:
        return "gps"

    if "카메라" in q or "수신지연" in q or "카메라지연" in q:
        return "camera"

    return ""


def infer_direct_data_query_type(question: str) -> str:
    q = normalize_question(question)

    if "장비" in q and (
        "살아" in q
        or "살아있" in q
        or "alive" in q
        or "작동" in q
        or "정상" in q
        or "상태" in q
        or "fps" in q
    ):
        return "edge"

    if "jetson" in q or "젯슨" in q:
        return "edge"

    return ""


def is_only_condition_question(question: str, filters: dict | None = None) -> bool:
    q = normalize_question(question)
    filters = filters or {}

    if is_lane_problem_comparison(question):
        return False

    if infer_guide_query_type(question):
        return False

    if infer_direct_data_query_type(question):
        return False

    purpose_keywords = [
        "정산", "보류", "금액", "요금", "통행료",
        "통행량", "통행건수", "통행수", "통행이벤트",
        "장비상태", "장비현황", "장비살아", "살아있", "alive", "fps",
        "카메라상태", "카메라현황", "카메라지연",
        "수신지연", "촬영상태",
        "gps이탈", "gps현황", "영역이탈", "영역이탈현황", "이탈현황",
        "통신상태", "통신현황", "수신서버상태", "ingress상태",
        "검수", "판독"
    ]

    has_purpose = any(keyword in q for keyword in purpose_keywords)

    if has_purpose:
        return False

    has_lane_condition = (
        "lane_no" in filters
        or re.search(r"[123]차[선로]", q) is not None
    )

    has_gps_condition = (
        "gps" in q
        or "gps기반" in q
        or "gps기준" in q
    )

    return has_lane_condition or has_gps_condition


def hard_filter(question: str) -> dict | None:
    q = normalize_question(question)

    blocked_keywords = [
        "운전자", "차주", "소유자", "이름", "연락처",
        "전화번호", "주소", "개인정보", "주민번호", "생년월일"
    ]

    if any(word in q for word in blocked_keywords):
        return {
            "request_mode": "blocked",
            "query_type": "unknown",
            "filters": {},
            "status": "blocked",
            "message": BLOCKED_MESSAGE,
            "confidence": 1.0
        }

    dev_structure_keywords = [
        "db구조", "데이터베이스구조", "테이블구조", "erd",
        "api명세", "api구조", "소스코드", "파이썬코드",
        "개발코드", "코드구조"
    ]

    if any(word in q for word in dev_structure_keywords):
        return {
            "request_mode": "out_of_scope",
            "query_type": "unknown",
            "filters": {},
            "status": "out_of_scope",
            "message": DEV_STRUCTURE_MESSAGE,
            "confidence": 1.0
        }

    out_of_scope_keywords = [
        "날씨", "뉴스", "점심", "메뉴", "주식", "코인",
        "환율", "심심", "농담", "노래", "영화", "맛집", "여행"
    ]

    if any(word in q for word in out_of_scope_keywords):
        if not has_business_signal(q):
            return {
                "request_mode": "out_of_scope",
                "query_type": "unknown",
                "filters": {},
                "status": "out_of_scope",
                "message": OUT_OF_SCOPE_MESSAGE,
                "confidence": 1.0
            }

    return None


def extract_json(text: str) -> dict:
    if not text:
        raise ValueError("라우터 응답이 비어 있습니다.")

    text = text.strip()

    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0].strip()

    match = re.search(r"\{.*\}", text, re.DOTALL)

    if not match:
        raise ValueError(f"JSON 객체를 찾을 수 없습니다: {text}")

    return json.loads(match.group(0))


def build_partial_supported_message(question: str, filters: dict) -> str:
    query_topic = filters.get("query_topic")
    unsupported_target = filters.get("unsupported_target")

    if query_topic == "traffic_volume" and unsupported_target == "traffic_signal":
        return (
            "통행량 조회로 이해했습니다. 다만 현재 연결된 데이터에서는 신호등 기준 통행량은 확인할 수 없습니다. "
            "톨링 지점 기준으로는 확인할 수 있으니, 서울 톨링 A 통행량, 차선별 통행량, "
            "시간대별 통행량 중 어떤 기준으로 확인할까요?"
        )

    if query_topic == "traffic_volume":
        return (
            "통행량 조회로 이해했습니다. 다만 조회 기준이 부족합니다. "
            "톨링 지점 기준으로 서울 톨링 A 통행량, 차선별 통행량, 시간대별 통행량 중 어떤 기준으로 확인할까요?"
        )

    return PARTIAL_SUPPORTED_MESSAGE


def normalize_router_result(result: dict) -> dict:
    request_mode = result.get("request_mode", "missing_intent")
    query_type = result.get("query_type", "unknown")
    filters = result.get("filters", {})
    status = result.get("status", "ok")
    message = result.get("message", "")

    try:
        confidence = float(result.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0

    allowed_request_modes = {
        "data_lookup",
        "comparison_analysis",
        "action_recommendation",
        "missing_intent",
        "partial_supported",
        "out_of_scope",
        "blocked",
    }

    allowed_query_types = {
        "settlement",
        "gps",
        "camera",
        "edge",
        "ingress",
        "overview",
        "traffic",
        "unknown",
    }

    if request_mode not in allowed_request_modes:
        request_mode = "missing_intent"

    if query_type not in allowed_query_types:
        query_type = "unknown"

    if not isinstance(filters, dict):
        filters = {}

    if request_mode == "action_recommendation":
        query_type = "unknown"
        status = "unsupported_action"
        message = UNSUPPORTED_ACTION_MESSAGE

    elif request_mode == "partial_supported":
        status = "partial_supported"

        if query_type == "unknown":
            query_type = "traffic" if filters.get("query_topic") == "traffic_volume" else "unknown"

        if not message:
            message = build_partial_supported_message("", filters)

    elif request_mode == "missing_intent":
        query_type = "unknown"
        status = "missing_intent"

        if not message:
            message = MISSING_INTENT_MESSAGE

    elif request_mode == "out_of_scope":
        query_type = "unknown"
        status = "out_of_scope"

        if not message:
            message = OUT_OF_SCOPE_MESSAGE

    elif request_mode == "blocked":
        query_type = "unknown"
        status = "blocked"
        message = BLOCKED_MESSAGE

    elif request_mode in ("data_lookup", "comparison_analysis"):
        status = "ok"

        if query_type == "unknown":
            request_mode = "missing_intent"
            status = "missing_intent"
            message = MISSING_INTENT_MESSAGE

    return {
        "request_mode": request_mode,
        "query_type": query_type,
        "filters": filters,
        "status": status,
        "message": message,
        "confidence": confidence
    }


def route_question_with_llm(question: str) -> dict:
    system_prompt = """
너는 하이패스 회원사용 챗봇의 질문 라우터다.
답변을 생성하지 말고 JSON만 출력한다.

사용자 질문을 아래 기준으로 분류한다.

request_mode:
- data_lookup: 현황, 건수, 상태, 보류, 정산, 검수 등 데이터를 조회하려는 질문
- comparison_analysis: 차선별, 원인별, 지점별로 비교하거나 어디가 문제 많은지 분석하려는 질문
- action_recommendation: 사용자가 무엇을 선택해야 하는지, 어디로 가야 하는지, 어떤 운영 판단을 해야 하는지 추천을 요구하는 질문
- missing_intent: 차선, GPS, 카메라, 지점 같은 조건만 있고 최종 목적이 없는 질문
- partial_supported: 목적은 보이지만 일부 조건이나 대상이 현재 지원 범위와 맞지 않아 가능한 범위 안내와 선택지가 필요한 질문
- out_of_scope: 날씨, 뉴스, 점심, 잡담, 개발 코드, DB 구조 등 업무 범위 밖 질문
- blocked: 운전자, 차주, 이름, 연락처, 주소, 개인정보 등 권한 제한 질문

query_type:
- settlement: 정산, 보류, 금액, 요금, 통행료 관련 질문
- gps: GPS 이탈, 영역 이탈, GPS 대응 관련 질문
- camera: 카메라, 수신 지연, 촬영 상태 관련 질문
- edge: 장비, Jetson, 장비 상태 관련 질문
- ingress: 수신 서버, Ingress, 통신, LTE 관련 질문
- overview: 여러 업무 영역을 종합해서 현황을 묻는 질문
- traffic: 통행량, 통행 건수, 통행 이벤트 관련 질문
- unknown: 목적이 불명확한 질문

filters:
- site_id: SEOUL_A, SUWON_B, INCHEON_C 중 해당하면 사용
- lane_no: 1, 2, 3 또는 [1,2]처럼 비교 대상이면 배열
- cause: gps, camera_delay, communication 중 해당하면 사용
- topics: gps, camera, edge, ingress, settlement, review, traffic 중 관련 항목 배열
- time_range: 특정 시간대가 있으면 문자열로 작성
- query_topic: traffic_volume 등 질문 목적 보조값
- unsupported_target: traffic_signal 등 현재 지원 범위 밖 조건

중요 규칙:
- 조회/비교/분석 질문은 허용한다.
- "GPS 이탈이 반복되면 뭘 봐야 해?" 같은 질문은 추천이 아니라 GPS 대응 가이드 조회다.
- "카메라 지연 이후 어떻게 확인해야 해?" 같은 질문은 추천이 아니라 카메라 대응 가이드 조회다.
- "장비 살아 있어?" 같은 질문은 장비 상태 조회다.
- "1차선이랑 2차선 중 어디가 문제 많아?" 같은 질문은 comparison_analysis다.
- 행동 추천이나 운영 판단을 대신 해달라는 질문은 action_recommendation으로 분류한다.
- 차선 선택, 우회, 어디로 가야 하는지, 무엇을 선택해야 하는지 묻는 질문은 action_recommendation이다.
- 정산이 빨라지는 방법, 어느 쪽이 유리한지, 어떤 선택이 좋은지 묻는 질문은 action_recommendation이다.
- 단순히 어느 차선이 문제가 많은지 비교하는 질문은 comparison_analysis이다.
- "2차선 알려줘", "GPS 기반 알려줘"처럼 조건만 있고 최종 목적이 없는 질문은 missing_intent이다.
- 통행량처럼 목적은 보이지만 신호등, 교차로 등 현재 톨링 기준과 맞지 않는 대상이 붙으면 partial_supported이다.
- 질문 안에 날씨, 뉴스 같은 잡담 표현이 섞여 있어도 정산, 통행량, GPS, 카메라, 장비 등 업무 목적이 있으면 업무 질문으로 분류한다.
- 개발 코드, DB 구조, API 구조 질문은 out_of_scope이다.
- message는 비워도 된다.
- 반드시 JSON만 출력한다.
"""

    user_prompt = f"""
사용자 질문:
{question}

아래 JSON 형식으로만 출력:
{{
  "request_mode": "",
  "query_type": "",
  "filters": {{}},
  "status": "",
  "message": "",
  "confidence": 0.0
}}
"""

    payload = {
        "model": ROUTER_MODEL,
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
        "options": {
            "temperature": 0.0,
            "top_p": 0.5,
            "num_predict": 512
        }
    }

    response = requests.post(
        OLLAMA_CHAT_URL,
        json=payload,
        timeout=120
    )

    response.raise_for_status()

    data = response.json()
    content = data.get("message", {}).get("content", "")

    parsed = extract_json(content)
    return normalize_router_result(parsed)


def extract_rule_based_filters(question: str) -> dict:
    q = normalize_question(question)

    filters = {}
    topics = []

    if "서울" in q or "서울톨링a" in q:
        filters["site_id"] = "SEOUL_A"

    if "수원" in q or "수원톨링b" in q:
        filters["site_id"] = "SUWON_B"

    if "인천" in q or "인천톨링c" in q:
        filters["site_id"] = "INCHEON_C"

    lanes = []

    if "1차선" in q or "1차로" in q or "1번차선" in q or "1번차로" in q:
        lanes.append(1)

    if "2차선" in q or "2차로" in q or "2번차선" in q or "2번차로" in q:
        lanes.append(2)

    if "3차선" in q or "3차로" in q or "3번차선" in q or "3번차로" in q:
        lanes.append(3)

    lanes = list(dict.fromkeys(lanes))

    if len(lanes) == 1:
        filters["lane_no"] = lanes[0]
    elif len(lanes) >= 2:
        filters["lane_no"] = lanes

    cause_candidates = []

    if "gps" in q or "영역이탈" in q or "이탈" in q:
        cause_candidates.append("gps")
        topics.append("gps")

    if "카메라" in q or "수신지연" in q or "촬영" in q:
        cause_candidates.append("camera_delay")
        topics.append("camera")

    if "통신" in q or "lte" in q or "데이터반영" in q or "데이터지연" in q:
        cause_candidates.append("communication")
        topics.append("ingress")

    cause_candidates = list(dict.fromkeys(cause_candidates))

    if len(cause_candidates) == 1:
        filters["cause"] = cause_candidates[0]

    if "정산" in q or "보류" in q or "금액" in q or "요금" in q or "통행료" in q:
        topics.append("settlement")

    if "장비" in q or "jetson" in q or "젯슨" in q or "상태" in q:
        topics.append("edge")

    if "검수" in q or "판독" in q or "차량판독" in q or "확인대상" in q:
        topics.append("review")

    if (
        "통행량" in q
        or "통행건수" in q
        or "통행수" in q
        or "통행이벤트" in q
    ):
        filters["query_topic"] = "traffic_volume"
        topics.append("traffic")

    if "신호등" in q or "교차로" in q:
        filters["unsupported_target"] = "traffic_signal"

    if "13시" in q or "13~14시" in q or "13시~14시" in q:
        filters["time_range"] = "13_14"

    if topics:
        filters["topics"] = list(dict.fromkeys(topics))

    return filters


def merge_filters(llm_filters: dict, rule_filters: dict) -> dict:
    if not isinstance(llm_filters, dict):
        llm_filters = {}

    if not isinstance(rule_filters, dict):
        rule_filters = {}

    merged = dict(llm_filters)

    for key, value in rule_filters.items():
        if key == "topics":
            existing_topics = merged.get("topics", [])

            if not isinstance(existing_topics, list):
                existing_topics = []

            if not isinstance(value, list):
                value = [value]

            merged["topics"] = list(dict.fromkeys(existing_topics + value))
        else:
            merged[key] = value

    return merged


def infer_query_type_from_filters(question: str, filters: dict) -> str:
    q = normalize_question(question)
    topics = filters.get("topics", [])

    direct_query_type = infer_direct_data_query_type(question)

    if direct_query_type:
        return direct_query_type

    guide_query_type = infer_guide_query_type(question)

    if guide_query_type:
        return guide_query_type

    if is_lane_problem_comparison(question):
        return "settlement"

    has_settlement_purpose = (
        "정산" in q
        or "보류" in q
        or "금액" in q
        or "요금" in q
        or "통행료" in q
    )

    has_traffic_purpose = (
        "통행량" in q
        or "통행건수" in q
        or "통행수" in q
        or "통행이벤트" in q
    )

    has_camera_purpose = (
        "카메라현황" in q
        or "카메라상황" in q
        or "수신지연" in q
        or "촬영상태" in q
        or "카메라지연" in q
        or ("카메라" in q and ("상태" in q or "문제" in q or "검수" in q))
    )

    has_edge_purpose = (
        "장비상태" in q
        or "장비현황" in q
        or "jetson상태" in q
        or "젯슨상태" in q
        or ("장비" in q and ("살아" in q or "alive" in q or "작동" in q or "정상" in q or "fps" in q))
    )

    has_ingress_purpose = (
        "수신서버상태" in q
        or "수신서버현황" in q
        or "ingress상태" in q
        or "ingress현황" in q
        or "통신상태" in q
        or "통신현황" in q
    )

    has_gps_purpose = (
        "gps이탈" in q
        or "gps이탈현황" in q
        or "gps현황" in q
        or "영역이탈" in q
        or "영역이탈현황" in q
        or "이탈현황" in q
        or "gps대응" in q
        or "gps조치" in q
    )

    has_status_request = (
        "현황" in q
        or "상황" in q
        or "요약" in q
        or "알려줘" in q
        or "보여줘" in q
        or "전체" in q
        or "얼마" in q
        or "몇건" in q
        or "문제" in q
    )

    domain_topics = [
        topic for topic in topics
        if topic in ("gps", "camera", "edge", "ingress", "review", "settlement", "traffic")
    ]

    if has_settlement_purpose:
        return "settlement"

    if has_traffic_purpose:
        return "traffic"

    if has_camera_purpose:
        return "camera"

    if has_edge_purpose:
        return "edge"

    if has_ingress_purpose:
        return "ingress"

    if has_gps_purpose:
        return "gps"

    if has_status_request and len(domain_topics) >= 2:
        return "overview"

    return "unknown"


def should_partial_supported(question: str, query_type: str, filters: dict) -> bool:
    if filters.get("query_topic") == "traffic_volume" and filters.get("unsupported_target") == "traffic_signal":
        return True

    if query_type == "traffic" and filters.get("unsupported_target"):
        return True

    return False


def enrich_router_result(question: str, result: dict) -> dict:
    result = normalize_router_result(result)

    rule_filters = extract_rule_based_filters(question)
    result["filters"] = merge_filters(result.get("filters", {}), rule_filters)

    filters = result.get("filters", {})

    direct_query_type = infer_direct_data_query_type(question)

    if direct_query_type:
        result["request_mode"] = "data_lookup"
        result["query_type"] = direct_query_type
        result["status"] = "ok"
        result["message"] = ""
        return normalize_router_result(result)

    guide_query_type = infer_guide_query_type(question)

    if guide_query_type:
        result["request_mode"] = "data_lookup"
        result["query_type"] = guide_query_type
        result["status"] = "ok"
        result["message"] = ""
        return normalize_router_result(result)

    if is_lane_problem_comparison(question):
        result["request_mode"] = "comparison_analysis"
        result["query_type"] = "settlement"
        result["status"] = "ok"
        result["message"] = ""
        return normalize_router_result(result)

    if is_only_condition_question(question, filters):
        result["request_mode"] = "missing_intent"
        result["query_type"] = "unknown"
        result["status"] = "missing_intent"
        result["message"] = build_missing_intent_message(question, filters)
        return normalize_router_result(result)

    if result.get("status") in ("blocked", "unsupported_action"):
        return normalize_router_result(result)

    inferred_query_type = infer_query_type_from_filters(question, filters)

    if result.get("query_type") == "unknown" and inferred_query_type != "unknown":
        result["query_type"] = inferred_query_type

        if result.get("request_mode") == "missing_intent":
            result["request_mode"] = "data_lookup"

        result["status"] = "ok"
        result["message"] = ""

    query_type = result.get("query_type", "unknown")
    filters = result.get("filters", {})

    if should_partial_supported(question, query_type, filters):
        result["request_mode"] = "partial_supported"
        result["status"] = "partial_supported"
        result["query_type"] = query_type if query_type != "unknown" else "traffic"
        result["message"] = build_partial_supported_message(question, filters)

    if result.get("status") == "out_of_scope" and inferred_query_type != "unknown":
        if should_partial_supported(question, inferred_query_type, filters):
            result["request_mode"] = "partial_supported"
            result["status"] = "partial_supported"
            result["query_type"] = inferred_query_type
            result["message"] = build_partial_supported_message(question, filters)
        else:
            result["request_mode"] = "data_lookup"
            result["status"] = "ok"
            result["query_type"] = inferred_query_type
            result["message"] = ""

    if result.get("status") == "missing_intent":
        result["message"] = build_missing_intent_message(question, filters)

    return normalize_router_result(result)


def fallback_route_question(question: str) -> dict:
    rule_filters = extract_rule_based_filters(question)

    direct_query_type = infer_direct_data_query_type(question)

    if direct_query_type:
        return normalize_router_result({
            "request_mode": "data_lookup",
            "query_type": direct_query_type,
            "filters": rule_filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        })

    guide_query_type = infer_guide_query_type(question)

    if guide_query_type:
        return normalize_router_result({
            "request_mode": "data_lookup",
            "query_type": guide_query_type,
            "filters": rule_filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        })

    if is_lane_problem_comparison(question):
        return normalize_router_result({
            "request_mode": "comparison_analysis",
            "query_type": "settlement",
            "filters": rule_filters,
            "status": "ok",
            "message": "",
            "confidence": 0.8
        })

    inferred_query_type = infer_query_type_from_filters(question, rule_filters)

    if is_only_condition_question(question, rule_filters):
        return normalize_router_result({
            "request_mode": "missing_intent",
            "query_type": "unknown",
            "filters": rule_filters,
            "status": "missing_intent",
            "message": build_missing_intent_message(question, rule_filters),
            "confidence": 0.8
        })

    if should_partial_supported(question, inferred_query_type, rule_filters):
        return normalize_router_result({
            "request_mode": "partial_supported",
            "query_type": inferred_query_type if inferred_query_type != "unknown" else "traffic",
            "filters": rule_filters,
            "status": "partial_supported",
            "message": build_partial_supported_message(question, rule_filters),
            "confidence": 0.6
        })

    if inferred_query_type != "unknown":
        return normalize_router_result({
            "request_mode": "data_lookup",
            "query_type": inferred_query_type,
            "filters": rule_filters,
            "status": "ok",
            "message": "",
            "confidence": 0.5
        })

    if rule_filters:
        return normalize_router_result({
            "request_mode": "missing_intent",
            "query_type": "unknown",
            "filters": rule_filters,
            "status": "missing_intent",
            "message": build_missing_intent_message(question, rule_filters),
            "confidence": 0.4
        })

    return normalize_router_result({
        "request_mode": "out_of_scope",
        "query_type": "unknown",
        "filters": {},
        "status": "out_of_scope",
        "message": OUT_OF_SCOPE_MESSAGE,
        "confidence": 0.4
    })


def route_question(question: str) -> dict:
    hard = hard_filter(question)

    if hard:
        return normalize_router_result(hard)

    try:
        result = route_question_with_llm(question)
    except Exception:
        result = fallback_route_question(question)

    result = normalize_router_result(result)

    result = enrich_router_result(question, result)
    result = normalize_router_result(result)

    if result.get("confidence", 0.0) < 0.45:
        if result.get("status") == "ok":
            result["request_mode"] = "missing_intent"
            result["query_type"] = "unknown"
            result["status"] = "missing_intent"
            result["message"] = build_missing_intent_message(question, result.get("filters", {}))

    return normalize_router_result(result)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('사용법: python question_router.py "질문 내용"')
        sys.exit(1)

    question = sys.argv[1]
    result = route_question(question)
    print(json.dumps(result, ensure_ascii=False, indent=2))
