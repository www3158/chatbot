import os
import requests
import psycopg2
from dotenv import load_dotenv

load_dotenv()

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5433")
DB_NAME = os.getenv("DB_NAME", "hifive")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "1234")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/api/embed")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")


def get_embedding(text: str) -> list[float]:
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": EMBEDDING_MODEL,
            "input": text
        },
        timeout=60
    )
    response.raise_for_status()

    data = response.json()
    embeddings = data.get("embeddings")

    if not embeddings:
        raise RuntimeError(f"임베딩 응답이 올바르지 않습니다: {data}")

    return embeddings[0]


def to_pgvector(embedding: list[float]) -> str:
    return "[" + ",".join(str(x) for x in embedding) + "]"


def main():
    conn = psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )

    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT id, title, content
                    FROM ai_knowledge_chunk
                    WHERE embedding IS NULL
                    ORDER BY id
                """)

                rows = cur.fetchall()
                print(f"embedding 대상 chunk 수: {len(rows)}")

                for chunk_id, title, content in rows:
                    text = f"{title}\n{content}"
                    embedding = get_embedding(text)
                    vector_text = to_pgvector(embedding)

                    cur.execute("""
                        UPDATE ai_knowledge_chunk
                        SET embedding = %s::vector,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                    """, (vector_text, chunk_id))

                    print(f"완료: id={chunk_id}, dim={len(embedding)}, title={title}")

        print("전체 embedding 저장 완료")

    finally:
        conn.close()


if __name__ == "__main__":
    main()