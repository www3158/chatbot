import os
import sys

import psycopg2
from dotenv import load_dotenv


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")
REAL_PAYLOAD_LARGE_BYTES = int(os.getenv("REAL_PAYLOAD_LARGE_BYTES", "1024"))

GPS_TEST_CONDITION = "(plate_number LIKE 'TEST-%%' OR gps_device_id LIKE 'TEST-GPS-%%')"
TOLL_TEST_CONDITION = "(plate_number LIKE 'TEST-%%' OR gps_device_id LIKE 'TEST-GPS-%%')"

GPS_NORMAL_MESSAGE = "정상 GPS 데이터"
GPS_OUT_OF_ZONE_MESSAGE = "요금 구역 밖 GPS"


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
    )


def fetch_one(cur, sql, params=None):
    if params is None:
        cur.execute(sql)
    else:
        cur.execute(sql, params)

    return cur.fetchone()[0]


def fetch_rows(cur, sql, params=None):
    if params is None:
        cur.execute(sql)
    else:
        cur.execute(sql, params)

    return cur.fetchall()


def check_value(label: str, actual: int, expected: int, failures: list[str]) -> None:
    status = "OK" if actual == expected else "FAIL"
    print(f"[{status}] {label}: {actual}건 / 기대 {expected}건")

    if actual != expected:
        failures.append(f"{label}: actual={actual}, expected={expected}")


def print_rows(title: str, rows) -> None:
    print()
    print(title)

    if not rows:
        print("  - 데이터 없음")
        return

    for name, count in rows:
        print(f"  - {name}: {count}건")


def main():
    print("실제 백엔드 테이블 검증 시작")
    print(f"DB: {DB_HOST}:{DB_PORT}/{DB_NAME}")
    print("=" * 80)

    failures = []
    conn = connect_db()

    try:
        with conn.cursor() as cur:
            gps_total = fetch_one(
                cur,
                f"SELECT COUNT(*) FROM gps_telemetry WHERE {GPS_TEST_CONDITION}",
            )
            gps_normal = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND fix_status = 'FIXED'
                AND status_message = %s
                """,
                (GPS_NORMAL_MESSAGE,),
            )
            gps_anomaly = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND NOT (fix_status = 'FIXED' AND status_message = %s)
                """,
                (GPS_NORMAL_MESSAGE,),
            )
            no_fix = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND fix_status = 'NO_FIX'
                """,
            )
            low_accuracy = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND (fix_status = 'LOW_ACCURACY' OR accuracy_m >= 30)
                """,
            )
            out_of_zone = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND status_message = %s
                """,
                (GPS_OUT_OF_ZONE_MESSAGE,),
            )

            toll_total = fetch_one(
                cur,
                f"SELECT COUNT(*) FROM toll_history WHERE {TOLL_TEST_CONDITION}",
            )
            pending = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                AND payment_status = 'pending'
                """,
            )
            paid = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                AND payment_status = 'paid'
                """,
            )
            failed = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                AND payment_status = 'failed'
                """,
            )

            check_value("GPS 전체 테스트 데이터", gps_total, 2500, failures)
            check_value("GPS 정상 데이터", gps_normal, 2000, failures)
            check_value("GPS 이상 데이터", gps_anomaly, 500, failures)
            check_value("NO_FIX", no_fix, 200, failures)
            check_value("LOW_ACCURACY", low_accuracy, 150, failures)
            check_value("OUT_OF_ZONE", out_of_zone, 150, failures)

            print()
            check_value("toll_history 전체 테스트 데이터", toll_total, 500, failures)
            check_value("pending", pending, 350, failures)
            check_value("paid", paid, 100, failures)
            check_value("failed", failed, 50, failures)

            gps_lane_rows = fetch_rows(
                cur,
                f"""
                SELECT lane_id, COUNT(*)
                FROM gps_telemetry
                WHERE {GPS_TEST_CONDITION}
                AND NOT (fix_status = 'FIXED' AND status_message = %s)
                GROUP BY lane_id
                ORDER BY COUNT(*) DESC, lane_id ASC
                """,
                (GPS_NORMAL_MESSAGE,),
            )
            print_rows("차선별 GPS 이상 데이터", gps_lane_rows)

            pending_lane_rows = fetch_rows(
                cur,
                f"""
                SELECT lane_id, COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                AND payment_status = 'pending'
                GROUP BY lane_id
                ORDER BY COUNT(*) DESC, lane_id ASC
                """,
            )
            print_rows("차선별 pending 정산 데이터", pending_lane_rows)

            source_type_rows = fetch_rows(
                cur,
                f"""
                SELECT source_type, COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                GROUP BY source_type
                ORDER BY source_type ASC
                """,
            )
            print_rows("source_type별 정산 데이터", source_type_rows)

            low_plate_confidence = fetch_one(
                cur,
                f"""
                SELECT COUNT(*)
                FROM toll_history
                WHERE {TOLL_TEST_CONDITION}
                AND plate_confidence < 0.8
                """,
            )
            print()
            print(f"번호판 신뢰도 낮은 데이터: {low_plate_confidence}건")

            passage_total = fetch_one(cur, "SELECT COUNT(*) FROM passage_event")
            large_payload = fetch_one(
                cur,
                """
                SELECT COUNT(*)
                FROM passage_event
                WHERE payload_size_bytes >= %s
                """,
                (REAL_PAYLOAD_LARGE_BYTES,),
            )
            print()
            print(f"passage_event 전체 건수: {passage_total}건")
            print(f"payload_size_bytes >= {REAL_PAYLOAD_LARGE_BYTES} 이벤트: {large_payload}건")

    finally:
        conn.close()

    print()

    if failures:
        print("검증 실패")

        for failure in failures:
            print(f"  - {failure}")

        sys.exit(1)

    print("검증 성공")


if __name__ == "__main__":
    main()
