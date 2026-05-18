# HiFive 챗봇 DB 저장/조회 흐름 정리

## 1. 전체 구조

현재 회원 대시보드 챗봇은 아래 흐름으로 동작한다.

```text
Vue 회원 대시보드
→ 우측 하단 챗봇 위젯
→ /chatbot-api/chat
→ Flask app.py
→ PostgreSQL 조회
→ 답변 반환
```

현재 테스트 서버 기준:

```text
Vue 화면: http://127.0.0.1:5173/dashboard
Flask 챗봇: http://127.0.0.1:8000
FastAPI mock: http://127.0.0.1:8001
Spring 백엔드: http://127.0.0.1:8585
PostgreSQL: 127.0.0.1:5433 / hifive
```

DB 접속 정보:

```env
DB_HOST=127.0.0.1
DB_PORT=5433
DB_NAME=hifive
DB_USER=postgres
DB_PASSWORD=1234
```

## 2. 더미 데이터 적재 파일

더미 데이터는 아래 파일에서 한 번에 넣는다.

```text
C:\Users\A\Desktop\챗봇테스트\seed_hifive_dummy_data.py
```

실제 GPS/정산 데이터 생성은 기존 파일도 함께 사용한다.

```text
C:\Users\A\Desktop\챗봇테스트\import_real_backend_test_data.py
```

실행 명령:

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트"
python seed_hifive_dummy_data.py
```

검증 명령:

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트"
python validate_real_backend_data.py
```

## 3. 저장되는 주요 테이블

현재 챗봇이 보는 핵심 테이블은 4개다.

```text
hifive_test_events
gps_telemetry
toll_history
passage_event
```

역할은 아래처럼 나뉜다.

```text
hifive_test_events
→ 회원 대시보드용 운영 지표 더미 테이블
→ 오늘 통행, 검수 대기, 정산 대기, 카메라 지연, 통신 지연, 장비 이상 같은 화면형 질문에 사용

gps_telemetry
→ Spring 백엔드 실제 GPS 테이블
→ GPS 전체, 정상 GPS, GPS 이상, NO_FIX, LOW_ACCURACY, 요금 구역 밖 GPS 질문에 사용

toll_history
→ Spring 백엔드 실제 정산/과금 테이블
→ 정산 대기, 결제 완료, 정산 실패, 정산 금액, source_type 비교 질문에 사용

passage_event
→ Spring 백엔드 실제 원본 이벤트 테이블
→ 원본 이벤트 수, payload 크기 질문에 사용
```

## 4. 현재 저장된 데이터 규모

현재 더미 데이터 적재 기준:

```text
hifive_test_events: 3,000건
gps_telemetry: 2,500건
toll_history: 500건
passage_event: 120건
```

대시보드용 데이터:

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

실제 GPS 테이블:

```text
gps_telemetry 전체 TEST 데이터: 2,500건
정상 GPS: 2,000건
GPS 이상: 500건
NO_FIX: 200건
LOW_ACCURACY: 150건
OUT_OF_ZONE: 150건
```

실제 정산 테이블:

```text
toll_history 전체 TEST 데이터: 500건
pending: 350건
paid: 100건
failed: 50건
gps_with_plate: 300건
plate_recognition: 200건
```

원본 이벤트 테이블:

```text
passage_event TEST 데이터: 120건
payload_size_bytes 1024 이상: 12건
```

## 5. hifive_test_events 저장 방식

`hifive_test_events`는 챗봇/대시보드 테스트용 테이블이다.

`seed_hifive_dummy_data.py`가 실행되면 먼저 기존 테이블을 지우고 다시 만든다.

```sql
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
```

이 테이블은 Spring 백엔드 원본 테이블이 아니라, 회원 대시보드 챗봇이 운영 지표를 빠르게 답하기 위한 테스트 집계 테이블이다.

주요 판단 기준:

```text
오늘 통행:
COUNT(*) FROM hifive_test_events

정상 통행:
is_anomaly = 0

이상 통행:
is_anomaly = 1

정산 대기:
settlement_status = '정산대기'

정산 보류:
settlement_status = '정산보류'

검수 대기:
review_status = '검수필요'

GPS 이탈:
anomaly_type = 'gps_out_of_area'

카메라 지연:
anomaly_type = 'camera_delay'

통신 지연:
anomaly_type = 'communication_delay'

장비 이상:
anomaly_type = 'edge_abnormal'

정산 금액:
SUM(toll_amount)
```

## 6. gps_telemetry 저장 방식

`gps_telemetry`는 Spring 백엔드가 생성한 실제 GPS 테이블이다.

더미 데이터는 아래 조건으로 식별한다.

```text
plate_number LIKE 'TEST-%'
gps_device_id LIKE 'TEST-GPS-%'
```

기존 TEST 데이터만 삭제하고 다시 넣는다.

```sql
DELETE FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%';
```

저장되는 주요 컬럼:

```text
gps_device_id
plate_number
edge_node_id
lane_id
track_id
latitude
longitude
speed_kmh
heading
altitude_m
accuracy_m
provider
fix_status
status_message
raw_sentence
captured_at
received_at
```

챗봇 판단 기준:

```text
정상 GPS:
fix_status = 'FIXED'
AND status_message = '정상 GPS 데이터'

NO_FIX:
fix_status = 'NO_FIX'

GPS 정확도 낮음:
fix_status = 'LOW_ACCURACY'
OR accuracy_m >= 30

요금 구역 밖 GPS:
status_message = '요금 구역 밖 GPS'

GPS 이상:
정상 GPS가 아닌 데이터
```

## 7. toll_history 저장 방식

`toll_history`는 Spring 백엔드가 생성한 실제 정산/과금 테이블이다.

더미 데이터는 아래 조건으로 식별한다.

```text
plate_number LIKE 'TEST-%'
gps_device_id LIKE 'TEST-GPS-%'
```

기존 TEST 데이터만 삭제하고 다시 넣는다.

```sql
DELETE FROM toll_history
WHERE plate_number LIKE 'TEST-%';
```

저장되는 주요 컬럼:

```text
plate_number
gps_device_id
lane_id
toll_zone_id
gps_telemetry_id
amount
payment_status
source_type
plate_confidence
charged_at
```

챗봇 판단 기준:

```text
정산 대기:
payment_status = 'pending'

결제 완료:
payment_status = 'paid'

정산 실패:
payment_status = 'failed'

GPS 기반 처리:
source_type = 'gps_with_plate'

번호판 인식 기반 처리:
source_type = 'plate_recognition'

번호판 신뢰도 낮음:
plate_confidence < 0.8

정산 금액:
SUM(amount)
```

## 8. passage_event 저장 방식

`passage_event`는 원본 통행 이벤트를 저장하는 테이블이다.

저장되는 주요 컬럼:

```text
event_id
payload_format
payload_bytes
payload_size_bytes
received_at
```

중요한 점:

```text
payload_bytes는 PostgreSQL oid large object 컬럼이다.
따라서 일반 문자열이나 JSON처럼 바로 SELECT해서 내용을 보는 구조가 아니다.
```

더미 데이터는 아래 조건으로 식별한다.

```text
event_id LIKE 'TEST-PASSAGE-%'
```

기존 TEST 원본 이벤트를 지울 때는 연결된 large object도 같이 삭제한다.

```text
1. passage_event에서 TEST-PASSAGE payload_bytes oid 조회
2. pg_largeobject_metadata에 존재하는 oid인지 확인
3. lo_unlink(oid) 실행
4. passage_event row 삭제
```

챗봇이 직접 답변 가능한 기준:

```text
원본 이벤트 수:
COUNT(*) FROM passage_event

payload 큰 이벤트:
payload_size_bytes >= 1024
```

챗봇이 직접 답하면 안 되는 기준:

```text
카메라 지연 사유
검수 사유
차량 판독 사유
카메라별 상세 사유
```

이유:

```text
해당 값은 payload_bytes 내부 protobuf에 들어갈 수 있지만,
현재 DB 컬럼으로 풀려 있지 않다.
SQL로 바로 집계할 수 있는 컬럼은 payload_size_bytes, received_at 같은 메타데이터뿐이다.
```

## 9. 챗봇이 데이터를 읽는 방식

챗봇 API는 아래 파일에서 처리한다.

```text
C:\Users\A\Desktop\챗봇테스트\chatbot\app.py
```

프론트에서 질문이 들어오면:

```text
Vue ChatbotFloatingWidget
→ askChatbot(question)
→ /chatbot-api/chat
→ Flask /api/chat
→ fast_precheck()
→ 질문 종류별 함수로 분기
→ PostgreSQL SELECT
→ 답변 반환
```

현재 실행 화면에서는 `serve_vue_dashboard.py`가 `/chatbot-api` 요청을 Flask로 프록시한다.

```text
브라우저 요청:
http://127.0.0.1:5173/chatbot-api/chat

내부 전달:
http://127.0.0.1:8000/api/chat
```

## 10. app.py 주요 조회 흐름

질문 처리 우선순위는 대략 아래 순서다.

```text
1. 작업 요약 질문
2. 원본 이벤트 / payload 질문
3. 회원 대시보드 지표 질문
4. 실제 백엔드 GPS/정산 질문
5. 기존 테스트 데이터 fallback 질문
6. 대시보드 사용법/도움말
7. Gemma fallback
```

주요 함수:

```text
fast_precheck(question, dashboard_state)
→ 모델 호출 전에 빠른 규칙/DB 조회로 처리

get_dashboard_data_answer(question, dashboard_state)
→ 회원 대시보드 지표 질문 처리
→ hifive_test_events 우선 조회

query_dashboard_db_metric(metric_key, q)
→ 대시보드 지표를 DB에서 조회

build_hifive_test_metric_conditions(metric_key, q)
→ metric_key별 WHERE 조건 생성

get_real_backend_count_answer(question)
→ gps_telemetry, toll_history, passage_event 실제 테이블 조회

count_real_gps()
→ GPS 테이블 COUNT

count_real_toll()
→ 정산 테이블 COUNT/SUM

count_real_passage()
→ 원본 이벤트 테이블 COUNT
```

## 11. 질문별 실제 조회 예시

### 오늘 통행 몇 대야?

```sql
SELECT COUNT(*)
FROM hifive_test_events
WHERE detected_at >= CURRENT_DATE
  AND detected_at < CURRENT_DATE + INTERVAL '1 day';
```

답변:

```text
실제 데이터 기준 오늘 통행은 3,000대입니다.
```

### 검수대기 몇건?

```sql
SELECT COUNT(*)
FROM hifive_test_events
WHERE review_status = '검수필요';
```

답변:

```text
실제 데이터 기준 검수 대기는 600건입니다.
```

### 정산 대기 몇 건이야?

대시보드 질문으로 들어오면:

```sql
SELECT COUNT(*)
FROM hifive_test_events
WHERE settlement_status = '정산대기';
```

실제 정산 테이블 질문으로 들어오면:

```sql
SELECT COUNT(*)
FROM toll_history
WHERE payment_status = 'pending'
  AND (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%');
```

### 오늘 GPS 데이터 몇 건이야?

대시보드 GPS 현황 질문이면:

```sql
SELECT COUNT(*)
FROM hifive_test_events
WHERE gps_status = '정상'
   OR is_anomaly = 0;
```

실제 GPS 테이블 질문이면:

```sql
SELECT COUNT(*)
FROM gps_telemetry
WHERE captured_at >= CURRENT_DATE
  AND captured_at < CURRENT_DATE + INTERVAL '1 day'
  AND (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%');
```

### GPS 이상 몇 건이야?

```sql
SELECT COUNT(*)
FROM gps_telemetry
WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
  AND NOT (
    fix_status = 'FIXED'
    AND status_message = '정상 GPS 데이터'
  );
```

### 원본 이벤트 몇 건 들어왔어?

```sql
SELECT COUNT(*)
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%';
```

답변:

```text
실제 데이터 기준 원본 passage event는 120건입니다.
```

### payload 큰 이벤트 있어?

```sql
SELECT COUNT(*)
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%'
  AND payload_size_bytes >= 1024;
```

답변:

```text
실제 데이터 기준 payload_size_bytes가 1024바이트 이상인 원본 이벤트는 12건입니다.
```

## 12. FastAPI 데이터 읽기 방식

FastAPI mock 서버는 아래 파일이다.

```text
C:\Users\A\Desktop\챗봇테스트\mock_dashboard_api.py
```

FastAPI mock은 DB에 저장하지 않고 JSON 형태의 대시보드 상태값을 제공한다.

대표 URL:

```text
http://127.0.0.1:8001/api/dashboard/summary
http://127.0.0.1:8001/api/dashboard/metrics
http://127.0.0.1:8001/status
```

응답 예시:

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

Flask는 FastAPI가 켜져 있으면 해당 JSON을 읽을 수 있다.

FastAPI가 꺼져 있으면 오래 기다리지 않고 PostgreSQL/default 데이터로 fallback한다.

확인 URL:

```text
http://127.0.0.1:8000/api/debug/dashboard-live
```

## 13. 날짜 처리 방식

챗봇은 질문에 들어온 날짜 표현을 기간 조건으로 바꾼다.

예:

```text
오늘
어제
5일 전
최근 7일
이번 달
지난달
2026-05-20
2026년 5월 20일
```

테이블별 날짜 기준 컬럼:

```text
hifive_test_events: detected_at / detected_time / received_at
gps_telemetry: captured_at
toll_history: charged_at
passage_event: received_at
```

따라서 `오늘 통행 몇 대야?` 같은 질문은 현재 날짜 기준으로 `CURRENT_DATE` 범위만 조회한다.

## 14. 데이터 흐름 요약

```text
1. seed_hifive_dummy_data.py 실행
2. hifive_test_events 재생성 후 3,000건 삽입
3. passage_event에 TEST-PASSAGE 원본 이벤트 120건 삽입
4. import_real_backend_test_data.py 호출
5. gps_telemetry에 TEST GPS 2,500건 삽입
6. toll_history에 TEST 정산 500건 삽입
7. Vue 대시보드에서 챗봇 질문
8. Flask app.py가 질문을 metric/query_type으로 분류
9. PostgreSQL SELECT 실행
10. 숫자 결과를 자연어 답변으로 반환
```

## 15. 주의할 점

```text
1. hifive_test_events는 대시보드 챗봇 테스트용 집계 테이블이다.
2. gps_telemetry, toll_history, passage_event는 Spring 백엔드 실제 구조 기준 테이블이다.
3. TEST 더미 데이터는 plate_number, gps_device_id, event_id prefix로 구분한다.
4. passage_event.payload_bytes 내부 값은 SQL로 직접 집계하지 않는다.
5. payload 내부 검수 사유를 답하려면 protobuf 파싱 또는 summary 테이블이 추가로 필요하다.
6. 현재 화면 카드 값과 챗봇 답변 값은 다를 수 있다. 화면 카드 값은 빌드된 Vue 기본값이고, 챗봇 답변은 PostgreSQL 더미 데이터 기준이다.
```
