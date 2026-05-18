# HiFive 챗봇 실제 백엔드 DB 전환 작업 요약

작성일: 2026-05-18

## 1. 작업 흐름

1. Spring Boot 백엔드 구조 확인
   - 실제 DB 테이블 기준을 `gps_telemetry`, `toll_history`, `passage_event`로 정리
   - FastAPI/WebTransport는 DB 저장이 아니라 Spring Boot 전달 역할로 확인

2. 실제 백엔드 테스트 데이터 준비
   - `import_real_backend_test_data.py`로 실제 테이블에 테스트 데이터 적재
   - 삭제 조건은 `plate_number LIKE 'TEST-%'`, `gps_device_id LIKE 'TEST-GPS-%'`로 제한

3. 실제 데이터 검증
   - `validate_real_backend_data.py`로 기대값 검증
   - GPS 2,500건, 정산 500건 기준 검증 완료

4. Flask 챗봇 로직 전환
   - `app.py`의 `fast_precheck()` 앞단에서 실제 백엔드 DB 질문을 먼저 처리
   - 단순 집계/비교 질문은 Gemma 호출 없이 PostgreSQL 조회로 응답
   - 기존 `hifive_test_events` 로직은 남기되 실제 백엔드 질문보다 뒤로 밀림

5. 답변 제한 처리 추가
   - 카메라 지연, 검수 사유, 차량 판독 확인 대상은 현재 DB 컬럼만으로 직접 집계하지 않음
   - `passage_event.payload_bytes`는 SQL에서 바로 의미 필드 조회가 불가능하므로 제한 답변 처리
   - 장비 상태/FPS/Alive/Source Running도 별도 상태 테이블이 없어 제한 답변 처리

6. API/UI 테스트
   - Flask API `/api/chat` 직접 테스트 완료
   - `http://127.0.0.1:8000` 브라우저 UI 테스트 완료
   - 빠른 버튼 `GPS 2차선`, `카메라 지연`, `장비 상태` 확인 완료

## 2. 현재 검증된 데이터

### GPS

- 전체: 2,500건
- 정상 GPS: 2,000건
- GPS 이상: 500건
- `NO_FIX`: 200건
- `LOW_ACCURACY`: 150건
- 요금 구역 밖 GPS: 150건
- 차선별 GPS 이상
  - `LANE-2`: 270건
  - `LANE-1`: 125건
  - `LANE-3`: 105건

### 정산

- 전체: 500건
- `pending`: 350건
- `paid`: 100건
- `failed`: 50건
- `gps_with_plate`: 300건
- `plate_recognition`: 200건
- 번호판 신뢰도 낮음: 89건
- 차선별 pending
  - `LANE-2`: 208건
  - `LANE-1`: 83건
  - `LANE-3`: 59건

### 원본 이벤트

- `passage_event`: 0건
- `payload_size_bytes >= 1024`: 0건

## 3. 현재 동작하는 핵심 질문

- 오늘 GPS 데이터 몇 건이야?
- 정상 GPS 몇 건이야?
- GPS 이상 몇 건이야?
- NO_FIX 몇 건이야?
- GPS 정확도 낮은 건 몇 건이야?
- 요금 구역 밖 GPS 몇 건이야?
- 오늘 정산 이력 몇 건이야?
- 정산 대기 몇 건이야?
- 결제 완료 몇 건이야?
- 정산 실패 몇 건이야?
- GPS 기반 처리 몇 건이야?
- 번호판 인식 기반 처리 몇 건이야?
- 번호판 신뢰도 낮은 건 몇 건이야?
- 1차선이랑 2차선 중 GPS 이상이 어디가 많아?
- 1차선이랑 2차선 중 정산 대기가 어디가 많아?
- GPS 기반이랑 번호판 인식 기반 중 뭐가 많아?
- 원본 이벤트 몇 건 들어왔어?
- payload 큰 이벤트 있어?
- 장비별 GPS 상태 알려줘

## 4. 제한 답변 처리한 질문

- 카메라 지연 몇 건이야?
- 검수 필요 몇 건이야?
- 카메라별 검수 사유 알려줘
- 차량 판독 확인 대상 몇 건이야?
- 장비 상태 알려줘
- 통신 지연 몇 건이야?

이 질문들은 현재 실제 DB에 집계 가능한 컬럼이 없으므로 추측하지 않고 제한 답변을 반환한다.

## 5. 다음 단계 후보

- Spring Boot ingest API까지 포함한 전체 흐름 테스트
- `passage_event.payload_bytes` protobuf 파싱 로직 추가
- `passage_event_summary` 테이블 설계
- 장비 상태용 `device_status` 또는 `ingress_status_snapshot` 테이블/API 추가

