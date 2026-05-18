import json
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from search_chunks import search_chunks
from rag_answer_test import build_context, ask_qwen


HOST = "127.0.0.1"
PORT = 8010


def make_json_response(handler: BaseHTTPRequestHandler, status_code: int, data: dict):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")

    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class ChatHandler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/" or path == "/health":
            make_json_response(self, 200, {
                "status": "ok",
                "message": "HiFive RAG test server is running"
            })
            return

        make_json_response(self, 404, {
            "error": "Not Found"
        })

    def do_POST(self):
        path = urlparse(self.path).path

        if path != "/chat":
            make_json_response(self, 404, {
                "error": "Not Found"
            })
            return

        try:
            content_length = int(self.headers.get("Content-Length", 0))
            raw_body = self.rfile.read(content_length).decode("utf-8")
            payload = json.loads(raw_body)

            question = str(payload.get("question", "")).strip()

            if not question:
                make_json_response(self, 400, {
                    "error": "question 값이 비어 있습니다."
                })
                return

            query_type, results = search_chunks(question, limit=3)

            if not results:
                make_json_response(self, 200, {
                    "question": question,
                    "intent": query_type,
                    "sources": [],
                    "answer": "현재 연결된 데이터가 없어 확인할 수 없습니다."
                })
                return

            context = build_context(results)
            answer = ask_qwen(question, context)

            sources = []

            for row in results:
                chunk_id, source_type, title, content, metadata, distance, priority = row

                sources.append({
                    "id": chunk_id,
                    "source_type": source_type,
                    "title": title,
                    "content": content,
                    "metadata": metadata,
                    "distance": float(distance) if distance is not None else None,
                    "priority": int(priority) if priority is not None else None
                })

            make_json_response(self, 200, {
                "question": question,
                "intent": query_type,
                "sources": sources,
                "answer": answer
            })

        except Exception as e:
            print("[ERROR]", e)
            traceback.print_exc()

            make_json_response(self, 500, {
                "error": "서버 처리 중 오류가 발생했습니다.",
                "detail": str(e)
            })


def main():
    server = ThreadingHTTPServer((HOST, PORT), ChatHandler)

    print(f"HiFive RAG test server running")
    print(f"URL: http://{HOST}:{PORT}")
    print(f"Chat endpoint: http://{HOST}:{PORT}/chat")
    print("종료하려면 Ctrl + C")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버 종료")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()