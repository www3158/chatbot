# HiFive 회원 대시보드 챗봇 현재 작업 정리

## 1. 현재 상태

현재 회원 대시보드 챗봇은 Vue 화면의 우측 하단 챗봇 위젯에서 질문을 받고, Flask 챗봇 서버가 질문 의도를 판단한 뒤 PostgreSQL 데이터와 대시보드/FastAPI 계열 데이터를 기준으로 답변하는 구조까지 연결되어 있다.

현재 테스트 URL:

```text
http://127.0.0.1:5173/dashboard
```

현재 주요 서버:

```text
Vue 프론트: http://127.0.0.1:5173
Flask 챗봇: http://127.0.0.1:8000
Spring 백엔드: http://127.0.0.1:8585
PostgreSQL: 127.0.0.1:5433 / hifive
FastAPI 테스트 서버: http://127.0.0.1:8001
```

## 2. 수정한 핵심 파일

```text
C:\Users\A\Desktop\챗봇테스트\chatbot\app.py
C:\Users\A\Desktop\챗봇테스트\chatbot\seed_hifive_dummy_data.py
C:\Users\A\Desktop\챗봇테스트\chatbot\mock_dashboard_api.py
```

`app.py`에서는 대시보드 질문, 실제 DB 집계 질문, 원본 이벤트 질문이 자연스럽게 분기되도록 라우팅을 보정했다.

`seed_hifive_dummy_data.py`는 PostgreSQL에 대시보드/실제 백엔드용 더미 데이터를 한 번에 넣는 통합 시드 스크립트다.

`mock_dashboard_api.py`는 FastAPI 연동 테스트용 mock 대시보드 API다. 실제 FastAPI 대시보드 집계 서버가 아직 없거나 꺼져 있을 때, 같은 응답 구조를 흉내 내서 Flask 챗봇이 API 값을 읽는지 확인하는 용도다.

## 3. FastAPI 테스트 내용

Flask 챗봇은 `.env` 기준으로 아래 FastAPI 대시보드 API를 확인하도록 되어 있다.

```text
DASHBOARD_API_BASE_URL=http://127.0.0.1:8001
DASHBOARD_API_PATHS=/api/dashboard/summary,/api/dashboard/metrics,/dashboard/summary,/dashboard/metrics,/metrics,/status
```

FastAPI mock 서버 파일:

```text
C:\Users\A\Desktop\챗봇테스트\chatbot\mock_dashboard_api.py
```

FastAPI mock 서버 실행 명령:

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트\chatbot"
uvicorn mock_dashboard_api:app --host 127.0.0.1 --port 8001
```

FastAPI mock이 제공하는 테스트 엔드포인트:

```text
GET  /api/dashboard/summary
GET  /api/dashboard/metrics
GET  /dashboard/summary
GET  /dashboard/metrics
GET  /metrics
GET  /status
POST /api/mock/set
```

FastAPI mock 응답에 포함되는 주요 값:

```text
event_received: 1248
today_traffic: 1248
review_pending: 36
gps_out_count: 8
camera_delay_count: 3
field_alert_count: 3
settlement_pending: 142
settlement_hold: 36
settlement_done: 2356
today_settlement_amount: 2450800
fastapi_received_count: 1288
fastapi_error_count: 0
fastapi_latency_ms: 42
```

Flask 쪽 FastAPI 연동 확인용 디버그 API:

```text
http://127.0.0.1:8000/api/debug/dashboard-live
```

현재 확인 결과:

```json
{
  "dashboard_api_base_url": "http://127.0.0.1:8001",
  "dashboard_api_paths": [
    "/api/dashboard/summary",
    "/api/dashboard/metrics",
    "/dashboard/summary",
    "/dashboard/metrics",
    "/metrics",
    "/status"
  ],
  "live_api_available": false,
  "live_api_source": null,
  "keys_count": 0
}
```

의미:

```text
1. 현재 8001 FastAPI mock 서버는 꺼져 있다.
2. Flask는 8001 포트가 열려 있는지 먼저 확인한다.
3. FastAPI가 꺼져 있으면 오래 기다리지 않고 즉시 DB/default 경로로 답변한다.
4. 그래서 현재 대시보드 질문은 PostgreSQL에 넣은 더미 데이터 기준으로 정상 응답한다.
```

FastAPI mock 서버를 켠 상태에서 `http://127.0.0.1:8000/api/debug/dashboard-live`를 다시 호출하면 `live_api_available: true`가 나와야 하고, `live_api_source`에는 실제로 응답한 FastAPI path가 들어간다.

추가 확인 내용:

```text
FastAPI mock 서버를 웹에 띄운 뒤 브라우저에서 JSON 결과가 정상으로 오는 것도 확인했다.
확인 대상은 127.0.0.1:8001 계열 대시보드 API이며, JSON 안에는 event_received,
today_traffic, review_pending, gps_out_count, camera_delay_count, settlement_pending,
today_settlement_amount 같은 값이 내려온다.
```

확인한 대표 URL:

```text
http://127.0.0.1:8001/api/dashboard/summary
http://127.0.0.1:8001/api/dashboard/metrics
http://127.0.0.1:8001/status
```

서버가 켜져 있을 때 기대되는 응답 형태:

```json
{
  "ok": true,
  "source": "mock_fastapi",
  "event_received": 1248,
  "today_traffic": 1248,
  "review_pending": 36,
  "gps_out_count": 8,
  "camera_delay_count": 3,
  "settlement_pending": 142,
  "today_settlement_amount": 2450800
}
```

정리하면 FastAPI 테스트는 두 가지를 확인했다.

```text
1. FastAPI mock 서버를 켜면 브라우저에서 JSON 응답이 정상으로 내려온다.
2. FastAPI mock 서버가 꺼져 있으면 Flask 챗봇이 오래 대기하지 않고 PostgreSQL/default 데이터로 fallback한다.
```

## 4. 추가한 더미 데이터

PostgreSQL `hifive` DB에 아래 데이터가 들어가 있다.

```text
hifive_test_events: 3,000건
gps_telemetry: 2,500건
toll_history: 500건
passage_event: 120건
```

대시보드용 `hifive_test_events` 주요 값:

```text
전체 통행: 3,000건
정상 통행: 2,400건
이상 통행: 600건
정산 대기: 250건
정산 보류: 600건
검수 대기: 600건
GPS 이탈: 150건
카메라 지연: 120건
통신 지연: 60건
장비 이상: 60건
정산 금액 합계: 4,143,300원
```

실제 백엔드 테이블 주요 값:

```text
gps_telemetry
- 전체 TEST 데이터: 2,500건
- 정상 GPS: 2,000건
- GPS 이상: 500건
- NO_FIX: 200건
- LOW_ACCURACY: 150건
- OUT_OF_ZONE: 150건

toll_history
- 전체 TEST 데이터: 500건
- pending: 350건
- paid: 100건
- failed: 50건
- gps_with_plate: 300건
- plate_recognition: 200건

passage_event
- TEST 원본 이벤트: 120건
- payload_size_bytes 1024 이상: 12건
```

## 5. 답변 문구 정리

사용자에게는 내부 개발 용어처럼 보이는 표현을 줄이고, 아래 기준으로 통일했다.

```text
실제 백엔드 DB 기준
회원 대시보드 기준
테스트 데이터 기준
현재 데이터 기준
```

위 표현들이 응답에서 최대한 아래처럼 보이도록 정리했다.

```text
실제 데이터 기준
```

예시:

```text
실제 데이터 기준 오늘 통행은 3,000대입니다.
실제 데이터 기준 정산 대기는 250건입니다.
실제 데이터 기준 검수 대기는 600건입니다.
```

## 6. 라우팅 보정 결과

기존에는 `원본 이벤트 몇 건 들어왔어?`, `payload 큰 이벤트 있어?` 같은 질문이 대시보드 통행 수로 잘못 잡히는 문제가 있었다.

수정 후에는 원본 이벤트와 payload 질문은 `passage_event` 실제 테이블을 먼저 조회한다.

검증된 응답:

```text
Q. 원본 이벤트 몇 건 들어왔어?
A. 실제 데이터 기준 원본 passage event는 120건입니다.

Q. payload 큰 이벤트 있어?
A. 실제 데이터 기준 payload_size_bytes가 1024바이트 이상인 원본 이벤트는 12건입니다.
```

## 7. 현재 검증한 질문

프론트 프록시 경로 기준으로 확인했다.

```text
http://127.0.0.1:5173/chatbot-api/chat
```

검증 질문과 결과:

```text
오늘 통행 몇 대야?
→ 실제 데이터 기준 오늘 통행은 3,000대입니다.

정산 대기 몇 건이야?
→ 실제 데이터 기준 정산 대기는 250건입니다.

검수대기 몇건?
→ 실제 데이터 기준 검수 대기는 600건입니다.

GPS 이탈 몇 건이야?
→ 실제 데이터 기준 GPS 영역 이탈은 150건입니다.

카메라 지연 몇 건이야?
→ 실제 데이터 기준 카메라 지연은 120건입니다.

통신 지연 몇 건이야?
→ 실제 데이터 기준 통신 지연은 60건입니다.

오늘 GPS 데이터 몇 건이야?
→ 실제 데이터 기준 GPS 현황은 정상 판정 2,400건, 정상률 97.1%입니다. GPS 영역 이탈은 150건입니다.

gps 수신 어때?
→ GPS 수신은 정상입니다. 장비 상태 화면에서는 GPS Fix 정상, 운영 영향 정상으로 표시됩니다.

정산 금액 알려줘
→ 실제 데이터 기준 오늘 통행료는 4,143,300원입니다.
```

## 8. pgAdmin 확인용 쿼리

pgAdmin에서 아래 기준으로 직접 확인했다.

```sql
SELECT 'hifive_test_events' AS table_name, COUNT(*) AS row_count FROM hifive_test_events
UNION ALL
SELECT 'gps_telemetry', COUNT(*) FROM gps_telemetry
UNION ALL
SELECT 'toll_history', COUNT(*) FROM toll_history
UNION ALL
SELECT 'passage_event', COUNT(*) FROM passage_event;
```

예상 값:

```text
hifive_test_events: 3000
gps_telemetry: 2500
toll_history: 500
passage_event: 120
```

## 9. 다시 더미 데이터 넣는 방법

필요하면 아래 명령으로 더미 데이터를 다시 적재할 수 있다.

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트\chatbot"
python seed_hifive_dummy_data.py
```

검증 명령:

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트\chatbot"
python validate_real_backend_data.py
```

## 10. 현재 결론

현재까지 완료된 범위는 다음과 같다.

```text
1. 회원 대시보드 챗봇 UI 연결 완료
2. Flask 챗봇 서버 응답 라우팅 보정 완료
3. PostgreSQL 실제/더미 데이터 적재 완료
4. FastAPI mock 연동 구조와 디버그 확인 경로 정리 완료
5. FastAPI가 꺼져 있을 때 DB/default로 즉시 fallback되는 구조 확인 완료
6. GPS, 정산, 검수, 통행, 원본 이벤트, payload 질문 검증 완료
7. pgAdmin에서 직접 확인 가능한 쿼리 제공 완료
8. 사용자가 보는 답변 문구를 "실제 데이터 기준"으로 정리 완료
```

다음 단계는 질문 데이터셋을 더 늘려서 회원 대시보드 전체 메뉴별 질문을 자동 검증하고, 실패 케이스를 추가로 줄이는 작업이다.
