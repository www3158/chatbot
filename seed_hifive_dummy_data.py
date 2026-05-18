import json
import os
import random
from datetime import datetime, timedelta

import psycopg2
from dotenv import load_dotenv

import import_real_backend_test_data


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")

RANDOM_SEED = 20260519

DASHBOARD_BUCKETS = [
    ("normal_completed", 2150),
    ("settlement_waiting", 250),
    ("gps_out_of_area", 150),
    ("camera_delay", 120),
    ("settlement_hold", 120),
    ("review_required", 90),
    ("communication_delay", 60),
    ("edge_abnormal", 60),
]

PASSAGE_EVENT_TOTAL = 120
PASSAGE_EVENT_LARGE = 12


CREATE_DASHBOARD_TABLE_SQL = """
DROP TABLE IF EXISTS hifive_test_events;

CREATE TABLE hifive_test_events (
    id SERIAL PRIMARY KEY,
    event_id VARCHAR(50) NOT NULL,
    site_id VARCHAR(50) NOT NULL,
    site_name VARCHAR(100) NOT NULL,
    lane_no INTEGER NOT NULL,
    lane_id VARCHAR(30) NOT NULL,
    detected_at TIMESTAMP NOT NULL,
    detected_time TIMESTAMP NOT NULL,
    received_at TIMESTAMP NOT NULL,
    plate_number VARCHAR(30) NOT NULL,
    vehicle_type VARCHAR(50),
    gps_status VARCHAR(100),
    camera_status VARCHAR(100),
    edge_status VARCHAR(100),
    ingress_status VARCHAR(100),
    settlement_status VARCHAR(100),
    payment_status VARCHAR(100),
    review_status VARCHAR(100),
    hold_reason VARCHAR(200),
    confidence NUMERIC(5, 3),
    toll_amount INTEGER NOT NULL,
    is_anomaly INTEGER NOT NULL,
    anomaly_type VARCHAR(100)
);
"""


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
    )


def choose_weighted(rng, values):
    population = [item[0] for item in values]
    weights = [item[1] for item in values]
    return rng.choices(population=population, weights=weights, k=1)[0]


def site_for_bucket(rng, bucket_name):
    if bucket_name in {"gps_out_of_area", "settlement_hold"}:
        weights = [("SEOUL_A", 35), ("SUWON_B", 45), ("INCHEON_C", 20)]
    elif bucket_name in {"camera_delay", "communication_delay"}:
        weights = [("SEOUL_A", 45), ("SUWON_B", 30), ("INCHEON_C", 25)]
    else:
        weights = [("SEOUL_A", 40), ("SUWON_B", 35), ("INCHEON_C", 25)]

    site_id = choose_weighted(rng, weights)
    site_names = {
        "SEOUL_A": "서울 톨링 A",
        "SUWON_B": "수원 톨링 B",
        "INCHEON_C": "인천 톨링 C",
    }
    return site_id, site_names[site_id]


def lane_for_bucket(rng, bucket_name):
    if bucket_name in {"gps_out_of_area", "settlement_waiting", "settlement_hold"}:
        return choose_weighted(rng, [(1, 25), (2, 55), (3, 20)])
    if bucket_name in {"camera_delay", "communication_delay", "edge_abnormal"}:
        return choose_weighted(rng, [(1, 30), (2, 50), (3, 20)])
    return choose_weighted(rng, [(1, 34), (2, 36), (3, 30)])


def plate_for_index(index):
    return f"TEST-{index:06d}"


def base_dashboard_row(rng, index, bucket_name, detected_at):
    site_id, site_name = site_for_bucket(rng, bucket_name)
    lane_no = lane_for_bucket(rng, bucket_name)
    toll_amount = choose_weighted(rng, [(1200, 55), (1500, 30), (1800, 15)])

    return {
        "event_id": f"TEST-DASH-{index:06d}",
        "site_id": site_id,
        "site_name": site_name,
        "lane_no": lane_no,
        "lane_id": f"LANE-{lane_no}",
        "detected_at": detected_at,
        "detected_time": detected_at,
        "received_at": detected_at + timedelta(seconds=rng.randint(1, 5)),
        "plate_number": plate_for_index(index),
        "vehicle_type": choose_weighted(rng, [("승용", 68), ("화물", 22), ("버스", 10)]),
        "gps_status": "정상",
        "camera_status": "정상",
        "edge_status": "정상",
        "ingress_status": "정상",
        "settlement_status": "정산완료",
        "payment_status": "paid",
        "review_status": "검수불필요",
        "hold_reason": "",
        "confidence": round(rng.uniform(0.88, 0.99), 3),
        "toll_amount": toll_amount,
        "is_anomaly": 0,
        "anomaly_type": None,
    }


def apply_bucket_status(row, bucket_name, rng):
    if bucket_name == "normal_completed":
        return row

    if bucket_name == "settlement_waiting":
        row["settlement_status"] = "정산대기"
        row["payment_status"] = "pending"
        row["review_status"] = "검수불필요"
        row["hold_reason"] = "정산 처리 대기"
        row["anomaly_type"] = "settlement_waiting"
        return row

    row["is_anomaly"] = 1
    row["review_status"] = "검수필요"
    row["anomaly_type"] = bucket_name

    if bucket_name == "gps_out_of_area":
        row["gps_status"] = "요금 구역 밖"
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = "GPS 영역 이탈"
        row["confidence"] = round(rng.uniform(0.72, 0.88), 3)
    elif bucket_name == "camera_delay":
        row["camera_status"] = "지연"
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = "카메라 프레임 지연"
        row["confidence"] = round(rng.uniform(0.65, 0.82), 3)
    elif bucket_name == "settlement_hold":
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = choose_weighted(
            rng,
            [("번호판 신뢰도 낮음", 45), ("GPS/번호판 불일치", 35), ("중복 통행 후보", 20)],
        )
        row["confidence"] = round(rng.uniform(0.55, 0.79), 3)
    elif bucket_name == "review_required":
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = "현장 검수 필요"
        row["confidence"] = round(rng.uniform(0.50, 0.76), 3)
    elif bucket_name == "communication_delay":
        row["ingress_status"] = "통신 지연"
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = "수신 서버 지연"
        row["confidence"] = round(rng.uniform(0.70, 0.90), 3)
    elif bucket_name == "edge_abnormal":
        row["edge_status"] = "비정상"
        row["settlement_status"] = "정산보류"
        row["payment_status"] = "hold"
        row["hold_reason"] = "엣지 장비 상태 이상"
        row["confidence"] = round(rng.uniform(0.68, 0.86), 3)

    return row


def build_dashboard_rows():
    rng = random.Random(RANDOM_SEED)
    now = datetime.now().replace(microsecond=0)
    base_time = now.replace(hour=8, minute=0, second=0)
    rows = []
    index = 1

    for bucket_name, count in DASHBOARD_BUCKETS:
        for _ in range(count):
            detected_at = base_time + timedelta(seconds=index * 17)
            row = base_dashboard_row(rng, index, bucket_name, detected_at)
            rows.append(apply_bucket_status(row, bucket_name, rng))
            index += 1

    rng.shuffle(rows)
    return rows


def seed_dashboard_table(conn):
    rows = build_dashboard_rows()
    insert_sql = """
        INSERT INTO hifive_test_events (
            event_id,
            site_id,
            site_name,
            lane_no,
            lane_id,
            detected_at,
            detected_time,
            received_at,
            plate_number,
            vehicle_type,
            gps_status,
            camera_status,
            edge_status,
            ingress_status,
            settlement_status,
            payment_status,
            review_status,
            hold_reason,
            confidence,
            toll_amount,
            is_anomaly,
            anomaly_type
        )
        VALUES (
            %(event_id)s,
            %(site_id)s,
            %(site_name)s,
            %(lane_no)s,
            %(lane_id)s,
            %(detected_at)s,
            %(detected_time)s,
            %(received_at)s,
            %(plate_number)s,
            %(vehicle_type)s,
            %(gps_status)s,
            %(camera_status)s,
            %(edge_status)s,
            %(ingress_status)s,
            %(settlement_status)s,
            %(payment_status)s,
            %(review_status)s,
            %(hold_reason)s,
            %(confidence)s,
            %(toll_amount)s,
            %(is_anomaly)s,
            %(anomaly_type)s
        )
    """

    with conn.cursor() as cur:
        cur.execute(CREATE_DASHBOARD_TABLE_SQL)
        cur.executemany(insert_sql, rows)

    conn.commit()
    return len(rows)


def clear_previous_passage_events(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT payload_bytes
            FROM passage_event
            WHERE event_id LIKE 'TEST-PASSAGE-%'
            """
        )
        payload_oids = [row[0] for row in cur.fetchall()]

        for payload_oid in payload_oids:
            cur.execute(
                "SELECT 1 FROM pg_largeobject_metadata WHERE oid = %s",
                (payload_oid,),
            )
            if cur.fetchone():
                cur.execute("SELECT lo_unlink(%s)", (payload_oid,))

        cur.execute(
            """
            DELETE FROM passage_event
            WHERE event_id LIKE 'TEST-PASSAGE-%'
            """
        )

    conn.commit()


def build_passage_payload(index, large=False):
    payload = {
        "event_id": f"TEST-PASSAGE-{index:06d}",
        "edge_node_id": f"JETSON-{(index % 3) + 1:02d}",
        "lane_id": f"LANE-{(index % 3) + 1}",
        "plate_number": plate_for_index(index),
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "plate_confidence": round(0.70 + (index % 27) / 100, 2),
        "inspection_required": large or index % 11 == 0,
    }
    payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    target_size = 1600 + (index % 700) if large else 350 + (index % 300)
    if len(payload_bytes) < target_size:
        payload_bytes += b" " * (target_size - len(payload_bytes))

    return payload_bytes


def insert_passage_events(conn):
    clear_previous_passage_events(conn)

    now = datetime.now().replace(microsecond=0)

    with conn.cursor() as cur:
        for index in range(1, PASSAGE_EVENT_TOTAL + 1):
            large = index <= PASSAGE_EVENT_LARGE
            payload_bytes = build_passage_payload(index, large=large)
            large_object = conn.lobject(0, "wb")
            large_object.write(payload_bytes)
            payload_oid = large_object.oid
            large_object.close()

            cur.execute(
                """
                INSERT INTO passage_event (
                    event_id,
                    payload_format,
                    payload_bytes,
                    payload_size_bytes,
                    received_at
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    f"TEST-PASSAGE-{index:06d}",
                    "protobuf",
                    payload_oid,
                    len(payload_bytes),
                    now - timedelta(seconds=index * 9),
                ),
            )

    conn.commit()
    return PASSAGE_EVENT_TOTAL


def fetch_count(conn, sql, params=None):
    with conn.cursor() as cur:
        if params is None:
            cur.execute(sql)
        else:
            cur.execute(sql, params)
        return cur.fetchone()[0]


def print_dashboard_summary(conn):
    print("\n대시보드 더미 데이터")
    print("-" * 60)
    summary_queries = [
        ("전체 통행", "SELECT COUNT(*) FROM hifive_test_events"),
        ("정상 통행", "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 0"),
        ("이상 통행", "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 1"),
        ("정산 대기", "SELECT COUNT(*) FROM hifive_test_events WHERE settlement_status = '정산대기'"),
        ("정산 보류", "SELECT COUNT(*) FROM hifive_test_events WHERE settlement_status = '정산보류'"),
        ("검수 대기", "SELECT COUNT(*) FROM hifive_test_events WHERE review_status = '검수필요'"),
        ("GPS 이탈", "SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'gps_out_of_area'"),
        ("카메라 지연", "SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'camera_delay'"),
        ("통신 지연", "SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'communication_delay'"),
        ("장비 이상", "SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'edge_abnormal'"),
        ("정산 금액", "SELECT COALESCE(SUM(toll_amount), 0) FROM hifive_test_events"),
    ]

    for label, sql in summary_queries:
        print(f"{label}: {fetch_count(conn, sql):,}")


def print_backend_summary(conn):
    print("\n실제 백엔드 테이블 더미 데이터")
    print("-" * 60)
    summary_queries = [
        ("gps_telemetry TEST", "SELECT COUNT(*) FROM gps_telemetry WHERE plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%'"),
        ("toll_history TEST", "SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%'"),
        ("passage_event TEST", "SELECT COUNT(*) FROM passage_event WHERE event_id LIKE 'TEST-PASSAGE-%'"),
        ("큰 payload", "SELECT COUNT(*) FROM passage_event WHERE event_id LIKE 'TEST-PASSAGE-%' AND payload_size_bytes >= 1024"),
    ]

    for label, sql in summary_queries:
        print(f"{label}: {fetch_count(conn, sql):,}")


def main():
    print("HiFive 더미 데이터 적재 시작")
    print(f"DB: {DB_HOST}:{DB_PORT}/{DB_NAME}")

    conn = connect_db()
    try:
        dashboard_count = seed_dashboard_table(conn)
        passage_count = insert_passage_events(conn)
        print(f"\nhifive_test_events 적재 완료: {dashboard_count:,}건")
        print(f"passage_event 적재 완료: {passage_count:,}건")
        print_dashboard_summary(conn)
    finally:
        conn.close()

    print("\ngps_telemetry/toll_history 적재 시작")
    import_real_backend_test_data.main()

    conn = connect_db()
    try:
        print_backend_summary(conn)
    finally:
        conn.close()

    print("\n완료")


if __name__ == "__main__":
    main()
