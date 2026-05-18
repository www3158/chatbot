import os
import csv
import random
from pathlib import Path
from datetime import datetime, timedelta

import psycopg2
from dotenv import load_dotenv


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")

OUTPUT_DIR = Path("test-data")
OUTPUT_DIR.mkdir(exist_ok=True)

GPS_CSV_FILE = OUTPUT_DIR / "real_gps_telemetry_test_data.csv"
TOLL_CSV_FILE = OUTPUT_DIR / "real_toll_history_test_data.csv"

TOTAL_GPS_NORMAL = 2000
TOTAL_GPS_ANOMALY = 500
TOTAL_GPS = TOTAL_GPS_NORMAL + TOTAL_GPS_ANOMALY

TOTAL_TOLL_HISTORY = 500

random.seed(42)


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
    )


def random_plate(index: int) -> str:
    # 테스트 데이터 식별이 쉽도록 TEST- prefix 사용
    return f"TEST-{index:06d}"


def random_lane() -> str:
    # 2차선에 문제가 조금 더 많게 가중치 부여
    return random.choices(
        population=["LANE-1", "LANE-2", "LANE-3"],
        weights=[25, 55, 20],
        k=1
    )[0]


def random_edge_node(lane_id: str) -> str:
    if lane_id == "LANE-1":
        return "JETSON-01"
    if lane_id == "LANE-2":
        return "JETSON-02"
    return "JETSON-03"


def random_inside_zone_lat_lng():
    # 백엔드 기본 demo toll zone 근처 좌표
    lat = random.uniform(37.40105, 37.40155)
    lng = random.uniform(127.10435, 127.10505)
    return lat, lng


def random_outside_zone_lat_lng():
    # toll zone 밖 좌표
    lat = random.uniform(37.39800, 37.39900)
    lng = random.uniform(127.10100, 127.10200)
    return lat, lng


def captured_time(index: int) -> datetime:
    base = datetime(2026, 5, 18, 9, 0, 0)
    return base + timedelta(seconds=index * 10)


def clear_previous_test_data(conn):
    """
    기존 테스트 데이터만 삭제.
    실제 운영/데모 기본 데이터는 건드리지 않음.
    """
    with conn.cursor() as cur:
        cur.execute("""
            DELETE FROM toll_history
            WHERE plate_number LIKE 'TEST-%'
        """)

        cur.execute("""
            DELETE FROM gps_telemetry
            WHERE plate_number LIKE 'TEST-%'
            OR gps_device_id LIKE 'TEST-GPS-%'
        """)

    conn.commit()


def ensure_toll_zone(conn) -> int:
    """
    toll_zone이 없으면 테스트용 zone 생성.
    이미 있으면 첫 번째 active zone 사용.
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT toll_zone_id
            FROM toll_zone
            WHERE active = true
            ORDER BY toll_zone_id ASC
            LIMIT 1
        """)
        row = cur.fetchone()

        if row:
            return row[0]

        cur.execute("""
            INSERT INTO toll_zone (
                zone_name,
                min_latitude,
                max_latitude,
                min_longitude,
                max_longitude,
                base_fare,
                active,
                created_at
            )
            VALUES (
                'RC-DEMO-TOLL-ZONE',
                37.4010,
                37.4016,
                127.1043,
                127.1051,
                1200,
                true,
                NOW()
            )
            RETURNING toll_zone_id
        """)

        toll_zone_id = cur.fetchone()[0]

    conn.commit()
    return toll_zone_id


def build_gps_rows():
    rows = []

    # 정상 GPS 2,000건
    for i in range(1, TOTAL_GPS_NORMAL + 1):
        lane_id = random_lane()
        lat, lng = random_inside_zone_lat_lng()

        rows.append({
            "gps_device_id": f"TEST-GPS-{(i % 30) + 1:02d}",
            "plate_number": random_plate(i),
            "edge_node_id": random_edge_node(lane_id),
            "lane_id": lane_id,
            "track_id": i,
            "latitude": round(lat, 7),
            "longitude": round(lng, 7),
            "speed_kmh": round(random.uniform(20, 90), 2),
            "heading": round(random.uniform(0, 359), 2),
            "altitude_m": round(random.uniform(20, 80), 2),
            "accuracy_m": round(random.uniform(1, 5), 2),
            "provider": "TEST",
            "fix_status": "FIXED",
            "status_message": "정상 GPS 데이터",
            "raw_sentence": "",
            "captured_at": captured_time(i),
            "received_at": captured_time(i) + timedelta(seconds=1),
            "test_type": "normal",
        })

    anomaly_index = TOTAL_GPS_NORMAL + 1

    # 이상 GPS 1: NO_FIX 200건
    for _ in range(200):
        lane_id = random_lane()
        i = anomaly_index
        anomaly_index += 1

        rows.append({
            "gps_device_id": f"TEST-GPS-{(i % 30) + 1:02d}",
            "plate_number": random_plate(i),
            "edge_node_id": random_edge_node(lane_id),
            "lane_id": lane_id,
            "track_id": i,
            "latitude": None,
            "longitude": None,
            "speed_kmh": 0.0,
            "heading": 0.0,
            "altitude_m": None,
            "accuracy_m": None,
            "provider": "TEST",
            "fix_status": "NO_FIX",
            "status_message": "GPS 수신 불가",
            "raw_sentence": "",
            "captured_at": captured_time(i),
            "received_at": captured_time(i) + timedelta(seconds=1),
            "test_type": "gps_no_fix",
        })

    # 이상 GPS 2: LOW_ACCURACY 150건
    for _ in range(150):
        lane_id = random_lane()
        lat, lng = random_inside_zone_lat_lng()
        i = anomaly_index
        anomaly_index += 1

        rows.append({
            "gps_device_id": f"TEST-GPS-{(i % 30) + 1:02d}",
            "plate_number": random_plate(i),
            "edge_node_id": random_edge_node(lane_id),
            "lane_id": lane_id,
            "track_id": i,
            "latitude": round(lat, 7),
            "longitude": round(lng, 7),
            "speed_kmh": round(random.uniform(20, 90), 2),
            "heading": round(random.uniform(0, 359), 2),
            "altitude_m": round(random.uniform(20, 80), 2),
            "accuracy_m": round(random.uniform(30, 80), 2),
            "provider": "TEST",
            "fix_status": "LOW_ACCURACY",
            "status_message": "GPS 정확도 낮음",
            "raw_sentence": "",
            "captured_at": captured_time(i),
            "received_at": captured_time(i) + timedelta(seconds=1),
            "test_type": "gps_low_accuracy",
        })

    # 이상 GPS 3: OUT_OF_ZONE 150건
    for _ in range(150):
        lane_id = random_lane()
        lat, lng = random_outside_zone_lat_lng()
        i = anomaly_index
        anomaly_index += 1

        rows.append({
            "gps_device_id": f"TEST-GPS-{(i % 30) + 1:02d}",
            "plate_number": random_plate(i),
            "edge_node_id": random_edge_node(lane_id),
            "lane_id": lane_id,
            "track_id": i,
            "latitude": round(lat, 7),
            "longitude": round(lng, 7),
            "speed_kmh": round(random.uniform(20, 90), 2),
            "heading": round(random.uniform(0, 359), 2),
            "altitude_m": round(random.uniform(20, 80), 2),
            "accuracy_m": round(random.uniform(1, 5), 2),
            "provider": "TEST",
            "fix_status": "FIXED",
            "status_message": "요금 구역 밖 GPS",
            "raw_sentence": "",
            "captured_at": captured_time(i),
            "received_at": captured_time(i) + timedelta(seconds=1),
            "test_type": "gps_out_of_zone",
        })

    random.shuffle(rows)
    return rows


def save_gps_csv(rows):
    fieldnames = [
        "gps_device_id",
        "plate_number",
        "edge_node_id",
        "lane_id",
        "track_id",
        "latitude",
        "longitude",
        "speed_kmh",
        "heading",
        "altitude_m",
        "accuracy_m",
        "provider",
        "fix_status",
        "status_message",
        "raw_sentence",
        "captured_at",
        "received_at",
        "test_type",
    ]

    with GPS_CSV_FILE.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def insert_gps_rows(conn, rows):
    inserted = []

    insert_sql = """
        INSERT INTO gps_telemetry (
            gps_device_id,
            plate_number,
            edge_node_id,
            lane_id,
            track_id,
            latitude,
            longitude,
            speed_kmh,
            heading,
            altitude_m,
            accuracy_m,
            provider,
            fix_status,
            status_message,
            raw_sentence,
            captured_at,
            received_at
        )
        VALUES (
            %(gps_device_id)s,
            %(plate_number)s,
            %(edge_node_id)s,
            %(lane_id)s,
            %(track_id)s,
            %(latitude)s,
            %(longitude)s,
            %(speed_kmh)s,
            %(heading)s,
            %(altitude_m)s,
            %(accuracy_m)s,
            %(provider)s,
            %(fix_status)s,
            %(status_message)s,
            %(raw_sentence)s,
            %(captured_at)s,
            %(received_at)s
        )
        RETURNING gps_telemetry_id
    """

    with conn.cursor() as cur:
        for row in rows:
            cur.execute(insert_sql, row)
            gps_telemetry_id = cur.fetchone()[0]

            inserted.append({
                **row,
                "gps_telemetry_id": gps_telemetry_id,
            })

    conn.commit()
    return inserted


def build_toll_rows(inserted_gps_rows, toll_zone_id: int):
    """
    실제 toll_history 기준 정산/과금 데이터 500건 생성.
    payment_status 분포:
    - pending 350건
    - paid 100건
    - failed 50건
    """
    candidate_rows = [
        row for row in inserted_gps_rows
        if row["latitude"] is not None
        and row["longitude"] is not None
        and row["plate_number"]
    ]

    random.shuffle(candidate_rows)
    candidate_rows = candidate_rows[:TOTAL_TOLL_HISTORY]

    toll_rows = []

    for idx, gps_row in enumerate(candidate_rows, start=1):
        if idx <= 350:
            payment_status = "pending"
        elif idx <= 450:
            payment_status = "paid"
        else:
            payment_status = "failed"

        if idx <= 300:
            source_type = "gps_with_plate"
            plate_confidence = None
        else:
            source_type = "plate_recognition"
            plate_confidence = round(random.uniform(0.65, 0.99), 3)

        toll_rows.append({
            "plate_number": gps_row["plate_number"],
            "gps_device_id": gps_row["gps_device_id"],
            "lane_id": gps_row["lane_id"],
            "toll_zone_id": toll_zone_id,
            "gps_telemetry_id": gps_row["gps_telemetry_id"],
            "amount": random.choice([1200, 1500, 1800, 2200]),
            "payment_status": payment_status,
            "source_type": source_type,
            "plate_confidence": plate_confidence,
            "charged_at": gps_row["received_at"] + timedelta(seconds=2),
        })

    return toll_rows


def save_toll_csv(rows):
    fieldnames = [
        "plate_number",
        "gps_device_id",
        "lane_id",
        "toll_zone_id",
        "gps_telemetry_id",
        "amount",
        "payment_status",
        "source_type",
        "plate_confidence",
        "charged_at",
    ]

    with TOLL_CSV_FILE.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def insert_toll_rows(conn, rows):
    insert_sql = """
        INSERT INTO toll_history (
            plate_number,
            gps_device_id,
            lane_id,
            toll_zone_id,
            gps_telemetry_id,
            amount,
            payment_status,
            source_type,
            plate_confidence,
            charged_at
        )
        VALUES (
            %(plate_number)s,
            %(gps_device_id)s,
            %(lane_id)s,
            %(toll_zone_id)s,
            %(gps_telemetry_id)s,
            %(amount)s,
            %(payment_status)s,
            %(source_type)s,
            %(plate_confidence)s,
            %(charged_at)s
        )
    """

    with conn.cursor() as cur:
        for row in rows:
            cur.execute(insert_sql, row)

    conn.commit()


def fetch_count(conn, sql, params=None):
    with conn.cursor() as cur:
        if params:
            cur.execute(sql, params)
        else:
            cur.execute(sql)
        return cur.fetchone()[0]


def print_summary(conn):
    print("\n실제 백엔드 테이블 적재 결과")
    print("-" * 70)

    gps_total = fetch_count(conn, "SELECT COUNT(*) FROM gps_telemetry WHERE plate_number LIKE 'TEST-%'")
    gps_normal = fetch_count(conn, """
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE plate_number LIKE 'TEST-%'
        AND fix_status = 'FIXED'
        AND COALESCE(status_message, '') = '정상 GPS 데이터'
    """)
    gps_anomaly = gps_total - gps_normal

    toll_total = fetch_count(conn, "SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%'")
    pending = fetch_count(conn, "SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%' AND payment_status = 'pending'")
    paid = fetch_count(conn, "SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%' AND payment_status = 'paid'")
    failed = fetch_count(conn, "SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%' AND payment_status = 'failed'")

    no_fix = fetch_count(conn, "SELECT COUNT(*) FROM gps_telemetry WHERE plate_number LIKE 'TEST-%' AND fix_status = 'NO_FIX'")
    low_accuracy = fetch_count(conn, "SELECT COUNT(*) FROM gps_telemetry WHERE plate_number LIKE 'TEST-%' AND fix_status = 'LOW_ACCURACY'")
    out_of_zone = fetch_count(conn, """
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE plate_number LIKE 'TEST-%'
        AND status_message = '요금 구역 밖 GPS'
    """)

    print(f"GPS 전체 테스트 데이터: {gps_total}건")
    print(f"GPS 정상 데이터: {gps_normal}건")
    print(f"GPS 이상 데이터: {gps_anomaly}건")
    print(f"  - NO_FIX: {no_fix}건")
    print(f"  - LOW_ACCURACY: {low_accuracy}건")
    print(f"  - OUT_OF_ZONE: {out_of_zone}건")

    print()
    print(f"정산/과금 이력 전체: {toll_total}건")
    print(f"  - pending: {pending}건")
    print(f"  - paid: {paid}건")
    print(f"  - failed: {failed}건")

    print()
    print("차선별 GPS 이상 데이터")
    with conn.cursor() as cur:
        cur.execute("""
            SELECT lane_id, COUNT(*)
            FROM gps_telemetry
            WHERE plate_number LIKE 'TEST-%'
            AND NOT (
                fix_status = 'FIXED'
                AND COALESCE(status_message, '') = '정상 GPS 데이터'
            )
            GROUP BY lane_id
            ORDER BY COUNT(*) DESC
        """)

        for lane_id, count in cur.fetchall():
            print(f"  - {lane_id}: {count}건")

    print()
    print("차선별 pending 정산")
    with conn.cursor() as cur:
        cur.execute("""
            SELECT lane_id, COUNT(*)
            FROM toll_history
            WHERE plate_number LIKE 'TEST-%'
            AND payment_status = 'pending'
            GROUP BY lane_id
            ORDER BY COUNT(*) DESC
        """)

        for lane_id, count in cur.fetchall():
            print(f"  - {lane_id}: {count}건")

    print()
    print(f"GPS CSV 저장 위치: {GPS_CSV_FILE}")
    print(f"Toll CSV 저장 위치: {TOLL_CSV_FILE}")


def main():
    print("실제 백엔드 테이블 테스트 데이터 적재 시작")
    print(f"DB: {DB_HOST}:{DB_PORT}/{DB_NAME}")

    conn = connect_db()

    try:
        clear_previous_test_data(conn)

        toll_zone_id = ensure_toll_zone(conn)
        print(f"사용 toll_zone_id: {toll_zone_id}")

        gps_rows = build_gps_rows()
        save_gps_csv(gps_rows)

        inserted_gps_rows = insert_gps_rows(conn, gps_rows)

        toll_rows = build_toll_rows(inserted_gps_rows, toll_zone_id)
        save_toll_csv(toll_rows)
        insert_toll_rows(conn, toll_rows)

        print_summary(conn)

    finally:
        conn.close()


if __name__ == "__main__":
    main()
