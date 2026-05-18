import csv
import re
import sys
from pathlib import Path
from difflib import SequenceMatcher

from search_chunks import search_chunks, analyze_question_detail
from rag_answer_test import build_context, ask_qwen


BLOCKED_STATUSES = {
    "blocked",
    "out_of_scope",
    "unsupported_action",
    "missing_intent",
    "ambiguous",
    "partial_supported",
}


KEYWORD_GLOSSARY = [
    "18건",
    "GPS",
    "영역 이탈",
    "데이터 반영",
    "2차선",
    "정산 보류",
    "보류 금액",
    "카메라",
    "수신 지연",
    "검수",
    "차량 판독",
    "장비",
    "Jetson",
    "JETSON-27",
    "Alive",
    "Source Running",
    "LAN",
    "FPS",
    "29.8",
    "Python Ingress",
    "received",
    "8,742,318",
    "ack",
    "8,698,214",
    "retry",
    "31,245",
    "reject",
    "8,214",
    "Spring forward",
    "통행량",
    "신호등",
    "톨링 지점",
    "차선별",
    "시간대별",
    "개인정보",
    "제공할 수 없습니다",
    "업무 범위",
    "차선 선택",
    "운영 판단",
    "직접 추천하지는 않습니다",
    "확인할 업무 목적",
]


def normalize_text(text: str) -> str:
    if not text:
        return ""

    text = text.lower()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[,.!?~`'\"()\[\]{}:;|/\\\-]", "", text)
    return text


def similarity_score(expected: str, actual: str) -> float:
    return SequenceMatcher(
        None,
        normalize_text(expected),
        normalize_text(actual)
    ).ratio()


def extract_expected_keywords(expected: str) -> list[str]:
    keywords = []

    for keyword in KEYWORD_GLOSSARY:
        if keyword.lower() in expected.lower():
            keywords.append(keyword)

    return keywords


def keyword_score(expected: str, actual: str) -> float:
    keywords = extract_expected_keywords(expected)

    if not keywords:
        return 0.0

    actual_norm = normalize_text(actual)

    hit_count = 0

    for keyword in keywords:
        if normalize_text(keyword) in actual_norm:
            hit_count += 1

    return hit_count / len(keywords)


def parse_expected_qa(md_path: str) -> list[dict]:
    path = Path(md_path)

    if not path.exists():
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {md_path}")

    cases = []
    current_category = ""

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if line.startswith("## "):
            current_category = line.replace("##", "").strip()
            continue

        if not line.startswith("|"):
            continue

        if "---" in line:
            continue

        columns = [col.strip() for col in line.strip("|").split("|")]

        if len(columns) < 2:
            continue

        question = columns[0]
        expected_answer = columns[1]

        if question in ("예상 질문", ""):
            continue

        if expected_answer in ("예상 답변", ""):
            continue

        cases.append({
            "category": current_category,
            "question": question,
            "expected_answer": expected_answer,
        })

    return cases


def get_actual_answer(question: str) -> dict:
    route_detail = analyze_question_detail(question)

    status = route_detail.get("status", "ok")
    request_mode = route_detail.get("request_mode", "")
    query_type = route_detail.get("query_type", "unknown")
    filters = route_detail.get("filters", {})

    if status in BLOCKED_STATUSES:
        return {
            "status": status,
            "request_mode": request_mode,
            "query_type": query_type,
            "filters": filters,
            "source_count": 0,
            "actual_answer": route_detail.get("message", ""),
        }

    query_type, results = search_chunks(
        question,
        limit=3,
        route_detail=route_detail
    )

    if not results:
        return {
            "status": status,
            "request_mode": request_mode,
            "query_type": query_type,
            "filters": filters,
            "source_count": 0,
            "actual_answer": "현재 연결된 데이터가 없어 확인할 수 없습니다.",
        }

    context = build_context(results)

    actual_answer = ask_qwen(
        question=question,
        context=context,
        query_type=query_type,
        filters=filters,
        results=results,
    )

    return {
        "status": status,
        "request_mode": request_mode,
        "query_type": query_type,
        "filters": filters,
        "source_count": len(results),
        "actual_answer": actual_answer,
    }


def judge_result(expected_answer: str, actual_answer: str) -> dict:
    sim = similarity_score(expected_answer, actual_answer)
    key_score = keyword_score(expected_answer, actual_answer)

    passed = sim >= 0.55 or key_score >= 0.65

    return {
        "similarity": round(sim, 3),
        "keyword_score": round(key_score, 3),
        "passed": passed,
    }


def main():
    md_path = sys.argv[1] if len(sys.argv) >= 2 else "expected_qa.md"

    cases = parse_expected_qa(md_path)

    if not cases:
        print("예상 질문/답변을 찾지 못했습니다.")
        return

    output_path = "expected_qa_eval_result.csv"

    passed_count = 0
    failed_cases = []

    rows = []

    print("\n=== 예상 질문/답변 기반 RAG 평가 시작 ===\n")

    for index, case in enumerate(cases, start=1):
        question = case["question"]
        expected_answer = case["expected_answer"]

        actual = get_actual_answer(question)
        judge = judge_result(expected_answer, actual["actual_answer"])

        if judge["passed"]:
            passed_count += 1
            mark = "PASS"
        else:
            failed_cases.append((case, actual, judge))
            mark = "FAIL"

        print("=" * 90)
        print(f"[{index}/{len(cases)}] {mark}")
        print(f"카테고리: {case['category']}")
        print(f"질문: {question}")
        print(f"상태: {actual['status']}")
        print(f"분류: {actual['query_type']}")
        print(f"근거 수: {actual['source_count']}")
        print(f"유사도: {judge['similarity']}")
        print(f"키워드 점수: {judge['keyword_score']}")
        print("\n기대 답변:")
        print(expected_answer)
        print("\n실제 답변:")
        print(actual["actual_answer"])

        rows.append({
            "index": index,
            "category": case["category"],
            "question": question,
            "expected_answer": expected_answer,
            "actual_answer": actual["actual_answer"],
            "status": actual["status"],
            "request_mode": actual["request_mode"],
            "query_type": actual["query_type"],
            "filters": actual["filters"],
            "source_count": actual["source_count"],
            "similarity": judge["similarity"],
            "keyword_score": judge["keyword_score"],
            "passed": judge["passed"],
        })

    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "index",
                "category",
                "question",
                "expected_answer",
                "actual_answer",
                "status",
                "request_mode",
                "query_type",
                "filters",
                "source_count",
                "similarity",
                "keyword_score",
                "passed",
            ]
        )
        writer.writeheader()
        writer.writerows(rows)

    total = len(cases)
    failed_count = total - passed_count

    print("\n=== 평가 완료 ===")
    print(f"총 테스트: {total}")
    print(f"통과: {passed_count}")
    print(f"실패: {failed_count}")
    print(f"결과 파일: {output_path}")

    if failed_cases:
        print("\n=== 실패 케이스 요약 ===")
        for case, actual, judge in failed_cases:
            print("-" * 80)
            print(f"카테고리: {case['category']}")
            print(f"질문: {case['question']}")
            print(f"분류: {actual['query_type']} / 상태: {actual['status']}")
            print(f"유사도: {judge['similarity']} / 키워드 점수: {judge['keyword_score']}")
            print(f"실제 답변: {actual['actual_answer']}")


if __name__ == "__main__":
    main()