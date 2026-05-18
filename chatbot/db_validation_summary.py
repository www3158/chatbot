import os
import psycopg2
from dotenv import load_dotenv


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )


def fetch_one(cur, sql, params=None):
    cur.execute(sql, params or ())
    return cur.fetchone()[0]


def print_section(title):
    print("\n" + "=" * 80)
    print(title)
    print("=" * 80)


def main():
    conn = connect_db()

    try:
        with conn.cursor() as cur:
            print_section("1. 전체 데이터 검증")

            total = fetch_one(cur, "SELECT COUNT(*) FROM hifive_test_events")
            normal = fetch_one(cur, "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 0")
            anomaly = fetch_one(cur, "SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 1")

            print(f"전체 데이터: {total}건")
            print(f"정상 데이터: {normal}건")
            print(f"이상 데이터: {anomaly}건")

            print_section("2. 이상 유형별 건수")

            cur.execute("""
                SELECT anomaly_type, COUNT(*)
                FROM hifive_test_events
                WHERE is_anomaly = 1
                GROUP BY anomaly_type
                ORDER BY COUNT(*) DESC
            """)

            for anomaly_type, count in cur.fetchall():
                print(f"{anomaly_type}: {count}건")

            print_section("3. 차선별 이상 건수")

            cur.execute("""
                SELECT lane_no, COUNT(*)
                FROM hifive_test_events
                WHERE is_anomaly = 1
                GROUP BY lane_no
                ORDER BY lane_no
            """)

            for lane_no, count in cur.fetchall():
                print(f"{lane_no}차선: {count}건")

            print_section("4. 지점별 이상 건수")

            cur.execute("""
                SELECT site_name, COUNT(*)
                FROM hifive_test_events
                WHERE is_anomaly = 1
                GROUP BY site_name
                ORDER BY COUNT(*) DESC
            """)

            for site_name, count in cur.fetchall():
                print(f"{site_name}: {count}건")

            print_section("5. 정산 보류 건수")

            settlement_hold_count = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE settlement_status = '정산보류'
            """)

            print(f"전체 정산 보류: {settlement_hold_count}건")

            print("\n정산 보류 원인별 건수")

            cur.execute("""
                SELECT hold_reason, COUNT(*)
                FROM hifive_test_events
                WHERE settlement_status = '정산보류'
                GROUP BY hold_reason
                ORDER BY COUNT(*) DESC
            """)

            for reason, count in cur.fetchall():
                print(f"{reason}: {count}건")

            print_section("6. GPS 이탈 검증")

            gps_total = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'gps_out_of_area'
            """)

            gps_lane2 = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'gps_out_of_area'
                AND lane_no = 2
            """)

            print(f"GPS 영역 이탈 전체: {gps_total}건")
            print(f"2차선 GPS 영역 이탈: {gps_lane2}건")

            print_section("7. 카메라 지연 검증")

            camera_total = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'camera_delay'
            """)

            camera_review = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'camera_delay'
                AND review_status = '검수필요'
            """)

            print(f"카메라 수신 지연 전체: {camera_total}건")
            print(f"카메라 지연 이후 검수 필요: {camera_review}건")

            print_section("8. 검수 필요 검증")

            review_total = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE review_status = '검수필요'
            """)

            print(f"전체 검수 필요: {review_total}건")

            print("\n검수 필요 원인별 건수")

            cur.execute("""
                SELECT anomaly_type, COUNT(*)
                FROM hifive_test_events
                WHERE review_status = '검수필요'
                GROUP BY anomaly_type
                ORDER BY COUNT(*) DESC
            """)

            for anomaly_type, count in cur.fetchall():
                print(f"{anomaly_type}: {count}건")

            print_section("9. 통신 지연 검증")

            communication_total = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'communication_delay'
            """)

            communication_settlement_hold = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'communication_delay'
                AND settlement_status = '정산보류'
            """)

            print(f"통신 지연 전체: {communication_total}건")
            print(f"통신 지연으로 정산 보류 처리된 건: {communication_settlement_hold}건")

            print_section("10. 장비 이상 검증")

            edge_total = fetch_one(cur, """
                SELECT COUNT(*)
                FROM hifive_test_events
                WHERE anomaly_type = 'edge_abnormal'
            """)

            print(f"장비 이상 전체: {edge_total}건")

            print_section("11. 챗봇 검증용 기대 답변 값")

            print(f"오늘 전체 이벤트는 {total}건입니다.")
            print(f"정상 데이터는 {normal}건, 이상 데이터는 {anomaly}건입니다.")
            print(f"정산 보류는 {settlement_hold_count}건입니다.")
            print(f"GPS 영역 이탈은 {gps_total}건입니다.")
            print(f"2차선 GPS 영역 이탈은 {gps_lane2}건입니다.")
            print(f"카메라 수신 지연은 {camera_total}건입니다.")
            print(f"검수 필요 건수는 {review_total}건입니다.")
            print(f"통신 지연은 {communication_total}건입니다.")
            print(f"장비 이상은 {edge_total}건입니다.")

    finally:
        conn.close()


if __name__ == "__main__":
    main()