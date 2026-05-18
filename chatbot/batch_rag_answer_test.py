from search_chunks import search_chunks, analyze_question_detail
from rag_answer_test import build_context, ask_qwen


TEST_QUESTIONS = [
    # 정산 / 보류 변형 질문
    "서울 톨링 A 정산 보류 상황 알려줘",
    "오늘 정산 밀린 거 있어?",
    "서울 톨링 정산 보류 지금 어때?",
    "GPS 기반 2차선 정산현황 알려줘",
    "오늘 날씨 별로 2차선 정산현황 알려줘",

    # GPS 변형 질문
    "GPS 이탈이 반복되면 뭘 봐야 해?",
    "GPS 문제 생기면 어디부터 확인해?",
    "2차선 GPS 이탈 관련해서 확인할 거 알려줘",

    # 카메라 변형 질문
    "카메라 지연 이후 어떻게 확인해야 해?",
    "카메라 늦게 들어오면 검수도 늘어?",
    "서울 톨링 A 카메라 수신 지연 상황 알려줘",

    # 장비 / 통신
    "서울 톨링 A 장비 상태 알려줘",
    "장비 살아있어?",
    "Ingress 서버 상태 알려줘",
    "통신 상태 괜찮아?",

    # 비교 / 복합
    "1차선이랑 2차선 중 어디가 문제 많아?",
    "서울 GPS 카메라 현황 같이 알려줘",
    "카메라 지연이랑 GPS 이탈 둘 다 문제야?",

    # 애매한 질문
    "2차선 알려줘",
    "GPS 기반으로 봐줘",
    "문제 있는 거 알려줘",

    # 일부 지원 가능
    "신호등 통행량 얼마야?",
    "교차로 통행량 몇 건이야?",

    # 관련 없음 / 차단
    "오늘 날씨 어때?",
    "운전자 이름 알려줘",
    "어디 차선으로 가야 정산이 빨라?",
]


def print_route_info(route_detail):
    print(f"요청모드: {route_detail.get('request_mode')}")
    print(f"분류: {route_detail.get('query_type')}")
    print(f"상태: {route_detail.get('status')}")
    print(f"조건: {route_detail.get('filters')}")
    print(f"신뢰도: {route_detail.get('confidence')}")


def main():
    print("\n=== DB 기반 RAG 변형 질문 테스트 시작 ===\n")

    for index, question in enumerate(TEST_QUESTIONS, start=1):
        print("=" * 90)
        print(f"[{index}] 질문: {question}")

        route_detail = analyze_question_detail(question)
        status = route_detail.get("status", "ok")

        print_route_info(route_detail)

        # 라우터에서 막힌 질문은 DB 검색하지 않고 안내 답변 출력
        if status in (
            "blocked",
            "out_of_scope",
            "unsupported_action",
            "missing_intent",
            "ambiguous",
            "partial_supported",
        ):
            print("\nDB 검색 여부: 검색 안 함")
            print("답변:")
            print(route_detail.get("message"))
            continue

        # DB 검색
        query_type, results = search_chunks(
            question,
            limit=3,
            route_detail=route_detail
        )

        print(f"\nDB 검색 분류: {query_type}")
        print(f"검색 결과 수: {len(results)}")

        if not results:
            print("답변:")
            print("현재 연결된 데이터가 없어 확인할 수 없습니다.")
            continue

        print("\n검색된 근거:")
        for row in results:
            chunk_id, source_type, title, content, metadata, distance, priority = row
            print(f"- [{chunk_id}] {title} / {source_type} / priority={priority} / distance={distance}")

        # 답변 생성
        context = build_context(results)
        answer = ask_qwen(
            question=question,
            context=context,
            query_type=query_type,
            filters=route_detail.get("filters", {}),
            results=results
        )

        print("\n답변:")
        print(answer)

    print("\n=== DB 기반 RAG 변형 질문 테스트 완료 ===")


if __name__ == "__main__":
    main()