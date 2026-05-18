import os
import psycopg2
from dotenv import load_dotenv


load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")


TARGET_TABLES = [
    "gps_telemetry",
    "toll_history",
    "passage_event",
    "toll_zone",
    "members",
    "admin_company",
    "admin_map_marker",
]


def connect_db():
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
    )


def table_exists(cur, table_name):
    cur.execute("SELECT to_regclass(%s)", (f"public.{table_name}",))
    return cur.fetchone()[0] is not None


def table_count(cur, table_name):
    cur.execute(f"SELECT COUNT(*) FROM {table_name}")
    return cur.fetchone()[0]


def print_columns(cur, table_name):
    cur.execute("""
        SELECT column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
        AND table_name = %s
        ORDER BY ordinal_position
    """, (table_name,))

    rows = cur.fetchall()

    for column_name, data_type, is_nullable in rows:
        print(f"  - {column_name} / {data_type} / nullable={is_nullable}")


def main():
    print("실제 백엔드 테이블 확인 시작")
    print(f"DB: {DB_HOST}:{DB_PORT}/{DB_NAME}")
    print("=" * 80)

    conn = connect_db()

    try:
        with conn.cursor() as cur:
            for table in TARGET_TABLES:
                exists = table_exists(cur, table)

                if not exists:
                    print(f"\n[{table}] 없음")
                    continue

                count = table_count(cur, table)
                print(f"\n[{table}] 존재 / 현재 데이터 {count}건")
                print_columns(cur, table)

    finally:
        conn.close()


if __name__ == "__main__":
    main()