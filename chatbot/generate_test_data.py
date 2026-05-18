import csv
import random
from datetime import datetime, timedelta
from pathlib import Path


random.seed(42)

OUTPUT_DIR = Path("test-data")
OUTPUT_DIR.mkdir(exist_ok=True)

OUTPUT_FILE = OUTPUT_DIR / "hifive_test_data_2500.csv"

TOTAL_NORMAL = 2000
TOTAL_ANOMALY = 500

SITES = [
    ("SEOUL_A", "서울 톨링 A"),
    ("SUWON_B", "수원 톨링 B"),
    ("INCHEON_C", "인천 톨링 C"),
]

LANES = [1, 2, 3]

VEHICLE_TYPES = ["승용차", "화물차", "버스"]

ANOMALY_TYPES = [
    ("gps_out_of_area", 120),
    ("camera_delay", 100),
    ("settlement_hold", 100),
    ("review_required", 80),
    ("communication_delay", 50),
    ("edge_abnormal", 50),
]


def random_detected_at(index: int) -> str:
    base = datetime(2026, 5, 17, 9, 0, 0)
    return (base + timedelta(seconds=index * 12)).strftime("%Y-%m-%d %H:%M:%S")


def make_normal_row(event_no: int) -> dict:
    site_id, site_name = random.choice(SITES)
    lane_no = random.choice(LANES)

    return {
        "event_id": f"EVT-N-{event_no:05d}",
        "site_id": site_id,
        "site_name": site_name,
        "lane_no": lane_no,
        "detected_at": random_detected_at(event_no),
        "vehicle_type": random.choice(VEHICLE_TYPES),
        "gps_status": "정상",
        "camera_status": "정상",
        "edge_status": "Alive",
        "ingress_status": "정상",
        "settlement_status": "정산완료",
        "review_status": "검수불필요",
        "hold_reason": "",
        "confidence": round(random.uniform(0.92, 0.99), 3),
        "is_anomaly": 0,
        "anomaly_type": "normal",
    }


def make_anomaly_row(event_no: int, anomaly_type: str) -> dict:
    site_id, site_name = random.choice(SITES)

    # 문제는 2차선에 조금 더 많이 나오도록 가중치 부여
    lane_no = random.choices(
        population=[1, 2, 3],
        weights=[25, 55, 20],
        k=1
    )[0]

    row = {
        "event_id": f"EVT-A-{event_no:05d}",
        "site_id": site_id,
        "site_name": site_name,
        "lane_no": lane_no,
        "detected_at": random_detected_at(2000 + event_no),
        "vehicle_type": random.choice(VEHICLE_TYPES),
        "gps_status": "정상",
        "camera_status": "정상",
        "edge_status": "Alive",
        "ingress_status": "정상",
        "settlement_status": "정산완료",
        "review_status": "검수불필요",
        "hold_reason": "",
        "confidence": round(random.uniform(0.65, 0.91), 3),
        "is_anomaly": 1,
        "anomaly_type": anomaly_type,
    }

    if anomaly_type == "gps_out_of_area":
        row["gps_status"] = "GPS 영역 이탈"
        row["settlement_status"] = "정산보류"
        row["review_status"] = "검수필요"
        row["hold_reason"] = "GPS 영역 이탈"

    elif anomaly_type == "camera_delay":
        row["camera_status"] = "카메라 수신 지연"
        row["review_status"] = "검수필요"
        row["hold_reason"] = "카메라 수신 지연"

    elif anomaly_type == "settlement_hold":
        row["settlement_status"] = "정산보류"
        row["review_status"] = "검수필요"
        row["hold_reason"] = random.choice([
            "GPS 영역 이탈",
            "데이터 반영 지연",
            "차량 판독 확인 필요",
        ])

    elif anomaly_type == "review_required":
        row["review_status"] = "검수필요"
        row["hold_reason"] = "차량 판독 확인 필요"

    elif anomaly_type == "communication_delay":
        row["ingress_status"] = "통신 지연"
        row["settlement_status"] = "정산보류"
        row["hold_reason"] = "데이터 반영 지연"

    elif anomaly_type == "edge_abnormal":
        row["edge_status"] = "비정상"
        row["review_status"] = "검수필요"
        row["hold_reason"] = "장비 상태 이상"

    return row


def main():
    rows = []

    for i in range(1, TOTAL_NORMAL + 1):
        rows.append(make_normal_row(i))

    anomaly_no = 1

    for anomaly_type, count in ANOMALY_TYPES:
        for _ in range(count):
            rows.append(make_anomaly_row(anomaly_no, anomaly_type))
            anomaly_no += 1

    random.shuffle(rows)

    fieldnames = [
        "event_id",
        "site_id",
        "site_name",
        "lane_no",
        "detected_at",
        "vehicle_type",
        "gps_status",
        "camera_status",
        "edge_status",
        "ingress_status",
        "settlement_status",
        "review_status",
        "hold_reason",
        "confidence",
        "is_anomaly",
        "anomaly_type",
    ]

    with OUTPUT_FILE.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print("테스트 데이터 생성 완료")
    print(f"파일 위치: {OUTPUT_FILE}")
    print(f"정상 데이터: {TOTAL_NORMAL}건")
    print(f"이상 데이터: {TOTAL_ANOMALY}건")
    print(f"총 데이터: {len(rows)}건")


if __name__ == "__main__":
    main()