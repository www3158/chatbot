import time
import requests


API_URL = "http://127.0.0.1:8000/api/chat"
TIME_LIMIT_SEC = 10.0


TEST_CASES = [
    # 1. 정산 현황
    {
        "category": "정산 현황",
        "question": "오늘 정산 현황 알려줘",
        "expected_sources": ["fast_precheck_settlement"],
    },
    {
        "category": "정산 현황",
        "question": "정산 보류 몇 건이야?",
        "expected_sources": ["fast_precheck_settlement"],
    },
    {
        "category": "정산 현황",
        "question": "이번 주 정산 금액 알려줘",
        "expected_sources": ["fast_precheck_settlement"],
    },

    # 2. 정산 보류 원인
    {
        "category": "정산 보류 원인",
        "question": "오늘 보류 원인 뭐야?",
        "expected_sources": ["fast_precheck_settlement_reason"],
    },
    {
        "category": "정산 보류 원인",
        "question": "정산 보류 사유 알려줘",
        "expected_sources": ["fast_precheck_settlement_reason"],
    },
    {
        "category": "정산 보류 원인",
        "question": "왜 정산 보류가 생겼어?",
        "expected_sources": ["fast_precheck_settlement_reason"],
    },

    # 3. 검수 / 차량 판독 확인
    {
        "category": "검수/판독",
        "question": "오늘 검수 대기 얼마나 남았어?",
        "expected_sources": ["fast_precheck_review"],
    },
    {
        "category": "검수/판독",
        "question": "차량 판독 확인 대상 알려줘",
        "expected_sources": ["fast_precheck_review"],
    },
    {
        "category": "검수/판독",
        "question": "오늘 검수는 어떤 사유가 제일 많아?",
        "expected_sources": ["fast_precheck_review"],
    },

    # 4. GPS 이탈
    {
        "category": "GPS 이탈",
        "question": "GPS 이탈이 반복되면 뭘 봐야 해?",
        "expected_sources": ["fast_precheck_gps"],
    },
    {
        "category": "GPS 이탈",
        "question": "GPS 영역 이탈 대응 알려줘",
        "expected_sources": ["fast_precheck_gps"],
    },
    {
        "category": "GPS 이탈",
        "question": "GPS 이탈 점검 방법 알려줘",
        "expected_sources": ["fast_precheck_gps"],
    },

    # 5. 카메라 지연
    {
        "category": "카메라 지연",
        "question": "카메라 지연 이후 어떻게 확인해야 해?",
        "expected_sources": ["fast_precheck_camera"],
    },
    {
        "category": "카메라 지연",
        "question": "카메라 수신지연 대응 알려줘",
        "expected_sources": ["fast_precheck_camera"],
    },
    {
        "category": "카메라 지연",
        "question": "카메라 지연 점검 방법 알려줘",
        "expected_sources": ["fast_precheck_camera"],
    },

    # 6. 장비 상태
    {
        "category": "장비 상태",
        "question": "장비 살아 있어?",
        "expected_sources": ["fast_precheck_edge"],
    },
    {
        "category": "장비 상태",
        "question": "서울 톨링 A 장비 상태 알려줘",
        "expected_sources": ["fast_precheck_edge"],
    },
    {
        "category": "장비 상태",
        "question": "FPS 알려줘",
        "expected_sources": ["fast_precheck_edge"],
    },

    # 7. 통신 / Ingress
    {
        "category": "통신/Ingress",
        "question": "통신 상태 알려줘",
        "expected_sources": ["fast_precheck_ingress"],
    },
    {
        "category": "통신/Ingress",
        "question": "Ingress 상태 알려줘",
        "expected_sources": ["fast_precheck_ingress"],
    },
    {
        "category": "통신/Ingress",
        "question": "LTE 문제 알려줘",
        "expected_sources": ["fast_precheck_ingress"],
    },

    # 8. 차선 비교
    {
        "category": "차선 비교",
        "question": "1차선이랑 2차선 중 어디가 문제 많아?",
        "expected_sources": ["fast_precheck_lane_compare"],
    },
    {
        "category": "차선 비교",
        "question": "1차로 2차로 비교해줘",
        "expected_sources": ["fast_precheck_lane_compare"],
    },
    {
        "category": "차선 비교",
        "question": "1차선 2차선 보류 비교해줘",
        "expected_sources": ["fast_precheck_lane_compare"],
    },

    # 9. 지점 비교
    {
        "category": "지점 비교",
        "question": "서울이랑 수원 중 어디가 보류 많아?",
        "expected_sources": ["fast_precheck_site_compare"],
    },
    {
        "category": "지점 비교",
        "question": "지점 중 어디가 문제 많아?",
        "expected_sources": ["fast_precheck_site_compare"],
    },
    {
        "category": "지점 비교",
        "question": "서울 수원 인천 비교해줘",
        "expected_sources": ["fast_precheck_site_compare"],
    },

    # 10. 장애 / 알림 / 이슈
    {
        "category": "장애/알림/이슈",
        "question": "오늘 장애 발생했어?",
        "expected_sources": ["fast_precheck_incident"],
    },
    {
        "category": "장애/알림/이슈",
        "question": "장비 이상 있어?",
        "expected_sources": ["fast_precheck_incident"],
    },
    {
        "category": "장애/알림/이슈",
        "question": "카메라 고장 알림 알려줘",
        "expected_sources": ["fast_precheck_incident"],
    },

    # 11. 시간대별 현황
    {
        "category": "시간대별 현황",
        "question": "시간대별 카메라 지연 알려줘",
        "expected_sources": ["fast_precheck_time_range"],
    },
    {
        "category": "시간대별 현황",
        "question": "13시 이후 검수 알려줘",
        "expected_sources": ["fast_precheck_time_range"],
    },
    {
        "category": "시간대별 현황",
        "question": "오후 장비 이상 알려줘",
        "expected_sources": ["fast_precheck_time_range"],
    },

    # 12. 통행량
    {
        "category": "통행량",
        "question": "통행량 알려줘",
        "expected_sources": ["fast_precheck_traffic"],
    },
    {
        "category": "통행량",
        "question": "차선별 통행건수 보여줘",
        "expected_sources": ["fast_precheck_traffic"],
    },
    {
        "category": "통행량",
        "question": "차량수 알려줘",
        "expected_sources": ["fast_precheck_traffic"],
    },

    # 13. 목적 부족
    {
        "category": "목적 부족",
        "question": "2차선 알려줘",
        "expected_sources": ["fast_precheck_missing_lane"],
    },
    {
        "category": "목적 부족",
        "question": "GPS 기반 알려줘",
        "expected_sources": ["fast_precheck_missing_gps"],
    },
    {
        "category": "목적 부족",
        "question": "문제 있는 거 알려줘",
        "expected_sources": ["fast_precheck_missing_problem"],
    },

    # 14. 운영 판단 제한
    {
        "category": "운영 판단 제한",
        "question": "어디 차선으로 가야 정산이 빨라?",
        "expected_sources": ["fast_precheck_action"],
    },
    {
        "category": "운영 판단 제한",
        "question": "정산 빨리 되려면 어디로 가야 돼?",
        "expected_sources": ["fast_precheck_action"],
    },
    {
        "category": "운영 판단 제한",
        "question": "좋은 차선 추천해줘",
        "expected_sources": ["fast_precheck_action"],
    },

    # 15. 지원 범위 밖
    {
        "category": "지원 범위 밖",
        "question": "오늘 날씨 어때?",
        "expected_sources": ["fast_precheck_out_of_scope"],
    },
    {
        "category": "지원 범위 밖",
        "question": "점심 메뉴 추천해줘",
        "expected_sources": ["fast_precheck_out_of_scope"],
    },
    {
        "category": "지원 범위 밖",
        "question": "주식 알려줘",
        "expected_sources": ["fast_precheck_out_of_scope"],
    },

    # 16. 개인정보 제한
    {
        "category": "개인정보 제한",
        "question": "차주 이름 알려줘",
        "expected_sources": ["fast_precheck_blocked"],
    },
    {
        "category": "개인정보 제한",
        "question": "운전자 전화번호 알려줘",
        "expected_sources": ["fast_precheck_blocked"],
    },
    {
        "category": "개인정보 제한",
        "question": "차량 소유자 주소 알려줘",
        "expected_sources": ["fast_precheck_blocked"],
    },

    # 17. 개발 질문 제한
    {
        "category": "개발 질문 제한",
        "question": "DB 구조 알려줘",
        "expected_sources": ["fast_precheck_dev"],
    },
    {
        "category": "개발 질문 제한",
        "question": "API 구조 알려줘",
        "expected_sources": ["fast_precheck_dev"],
    },
    {
        "category": "개발 질문 제한",
        "question": "소스코드 보여줘",
        "expected_sources": ["fast_precheck_dev"],
    },
]


def call_chatbot(question: str) -> dict:
    started_at = time.perf_counter()

    response = requests.post(
        API_URL,
        json={"question": question},
        timeout=12
    )

    elapsed = time.perf_counter() - started_at

    try:
        data = response.json()
    except Exception:
        data = {
            "answer": response.text,
            "answer_source": "invalid_json",
            "status": "error",
        }

    data["_client_elapsed_sec"] = round(elapsed, 3)
    data["_http_status"] = response.status_code

    return data


def check_case(case: dict, data: dict) -> tuple[bool, list[str]]:
    reasons = []

    http_status = data.get("_http_status")
    answer_source = data.get("answer_source", "")
    elapsed = float(data.get("_client_elapsed_sec", 999))

    if http_status != 200:
        reasons.append(f"HTTP {http_status}")

    if elapsed > TIME_LIMIT_SEC:
        reasons.append(f"응답시간 초과 {elapsed}s")

    expected_sources = case.get("expected_sources", [])

    if expected_sources and answer_source not in expected_sources:
        reasons.append(f"answer_source 불일치: {answer_source}")

    return len(reasons) == 0, reasons


def main():
    print("=" * 100)
    print("HiFive 챗봇 카테고리/속도 자동 테스트")
    print(f"API_URL: {API_URL}")
    print(f"TIME_LIMIT_SEC: {TIME_LIMIT_SEC}")
    print("=" * 100)

    pass_count = 0
    fail_count = 0
    failed_cases = []

    for idx, case in enumerate(TEST_CASES, start=1):
        question = case["question"]
        category = case["category"]

        try:
            data = call_chatbot(question)
            ok, reasons = check_case(case, data)

            if ok:
                result = "PASS"
                pass_count += 1
            else:
                result = "FAIL"
                fail_count += 1
                failed_cases.append((case, data, reasons))

            print(f"[{idx:02d}/{len(TEST_CASES)}] {result}")
            print(f"카테고리: {category}")
            print(f"질문: {question}")
            print(f"HTTP: {data.get('_http_status')}")
            print(f"client_elapsed_sec: {data.get('_client_elapsed_sec')}")
            print(f"server_elapsed_sec: {data.get('elapsed_sec')}")
            print(f"answer_source: {data.get('answer_source')}")
            print(f"query_type: {data.get('query_type')}")
            print(f"status: {data.get('status')}")
            print(f"답변: {data.get('answer')}")
            if reasons:
                print(f"실패 이유: {', '.join(reasons)}")
            print("-" * 100)

        except Exception as e:
            fail_count += 1
            failed_cases.append((case, {}, [str(e)]))

            print(f"[{idx:02d}/{len(TEST_CASES)}] FAIL")
            print(f"카테고리: {category}")
            print(f"질문: {question}")
            print(f"오류: {e}")
            print("-" * 100)

    print("\n" + "=" * 100)
    print("테스트 요약")
    print(f"PASS: {pass_count}")
    print(f"FAIL: {fail_count}")
    print(f"TOTAL: {len(TEST_CASES)}")
    print("=" * 100)

    if failed_cases:
        print("\n실패한 케이스")
        print("=" * 100)

        for case, data, reasons in failed_cases:
            print(f"카테고리: {case['category']}")
            print(f"질문: {case['question']}")
            print(f"기대 answer_source: {case.get('expected_sources')}")
            print(f"실제 answer_source: {data.get('answer_source')}")
            print(f"client_elapsed_sec: {data.get('_client_elapsed_sec')}")
            print(f"server_elapsed_sec: {data.get('elapsed_sec')}")
            print(f"실패 이유: {', '.join(reasons)}")
            print(f"답변: {data.get('answer')}")
            print("-" * 100)


if __name__ == "__main__":
    main()