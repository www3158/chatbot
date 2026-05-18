import os
import csv
from pathlib import Path

import psycopg2
from dotenv import load_dotenv


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")

CSV_FILE = Path("test-data") / "hifive_test_data_2500.csv"


CREATE_TABLE_SQL = """
DROP TABLE IF EXISTS hifive_test_events;

CREATE TABLE hifive_test_events (
    id SERIAL PRIMARY KEY,
    event_id VARCHAR(50) NOT NULL,
    site_id VARCHAR(50) NOT NULL,
    site_name VARCHAR(100) NOT NULL,
    lane_no INTEGER NOT NULL,
    detected_at TIMESTAMP NOT NULL,
    vehicle_type VARCHAR(50),
    gps_status VARCHAR(100),
    camera_status VARCHAR(100),
    edge_status VARCHAR(100),
    ingress_status VARCHAR(100),
    settlement_status VARCHAR(100),
    review_status VARCHAR(100),
    hold_reason VARCHAR(200),
    confidence NUMERIC(5, 3),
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
        password=DB_PASSWORD
    )


def create_table(conn):
    with conn.cursor() as cur:
        cur.execute(CREATE_TABLE_SQL)
    conn.commit()


def insert_csv(conn):
    if not CSV_FILE.exists():
        raise FileNotFoundError(f"CSV 파일을 찾을 수 없습니다: {CSV_FILE}")

    insert_sql = """
        INSERT INTO hifive_test_events (
            event_id,
            site_id,
            site_name,
            lane_no,
            detected_at,
            vehicle_type,
            gps_status,
            camera_status,
            edge_status,
            ingress_status,
            settlement_status,
            review_status,
            hold_reason,
            confidence,
            is_anomaly,
            anomaly_type
        )
        VALUES (
            %(event_id)s,
            %(site_id)s,
            %(site_name)s,
            %(lane_no)s,
            %(detected_at)s,
            %(vehicle_type)s,
            %(gps_status)s,
            %(camera_status)s,
            %(edge_status)s,
            %(ingress_status)s,
            %(settlement_status)s,
            %(review_status)s,
            %(hold_reason)s,
            %(confidence)s,
            %(is_anomaly)s,
            %(anomaly_type)s
        )
    """

    with CSV_FILE.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        rows = []

        for row in reader:
            rows.append(row)

    with conn.cursor() as cur:
        cur.executemany(insert_sql, rows)

    conn.commit()

    return len(rows)


def print_summary(conn):
    queries = [
        ("전체 데이터", "SELECT COUNT(*) FROM hifive_test_events"),
        ("정상 데이터", "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 0"),
        ("이상 데이터", "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 1"),
    ]

    with conn.cursor() as cur:
        print("\n데이터 적재 결과")
        print("-" * 60)

        for label, sql in queries:
            cur.execute(sql)
            count = cur.fetchone()[0]
            print(f"{label}: {count}건")

        print("\n이상 유형별 건수")
        print("-" * 60)

        cur.execute("""
            SELECT anomaly_type, COUNT(*)
            FROM hifive_test_events
            GROUP BY anomaly_type
            ORDER BY anomaly_type
        """)

        for anomaly_type, count in cur.fetchall():
            print(f"{anomaly_type}: {count}건")

        print("\n차선별 이상 데이터")
        print("-" * 60)

        cur.execute("""
            SELECT lane_no, COUNT(*)
            FROM hifive_test_events
            WHERE is_anomaly = 1
            GROUP BY lane_no
            ORDER BY lane_no
        """)

        for lane_no, count in cur.fetchall():
            print(f"{lane_no}차선: {count}건")


def main():
    print("PostgreSQL 테스트 데이터 적재 시작")
    print(f"CSV 파일: {CSV_FILE}")
    print(f"DB: {DB_HOST}:{DB_PORT}/{DB_NAME}")

    conn = connect_db()

    try:
        create_table(conn)
        inserted_count = insert_csv(conn)

        print(f"\nCSV 데이터 적재 완료: {inserted_count}건")

        print_summary(conn)

    finally:
        conn.close()


if __name__ == "__main__":
    main()