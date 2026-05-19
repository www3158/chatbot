-- 1. 전체 적재 건수 확인
SELECT 'hifive_test_events' AS table_name, COUNT(*) AS row_count FROM hifive_test_events
UNION ALL
SELECT 'gps_telemetry', COUNT(*) FROM gps_telemetry
UNION ALL
SELECT 'toll_history', COUNT(*) FROM toll_history
UNION ALL
SELECT 'passage_event', COUNT(*) FROM passage_event;

-- 2. 대시보드용 더미 데이터 핵심 집계
SELECT
    COUNT(*) AS 전체_통행,
    COUNT(*) FILTER (WHERE is_anomaly = 0) AS 정상_통행,
    COUNT(*) FILTER (WHERE is_anomaly = 1) AS 이상_통행,
    COUNT(*) FILTER (WHERE settlement_status = '정산대기') AS 정산_대기,
    COUNT(*) FILTER (WHERE settlement_status = '정산보류') AS 정산_보류,
    COUNT(*) FILTER (WHERE review_status = '검수필요') AS 검수_대기,
    COUNT(*) FILTER (WHERE anomaly_type = 'gps_out_of_area') AS gps_이탈,
    COUNT(*) FILTER (WHERE anomaly_type = 'camera_delay') AS 카메라_지연,
    COUNT(*) FILTER (WHERE anomaly_type = 'communication_delay') AS 통신_지연,
    COUNT(*) FILTER (WHERE anomaly_type = 'edge_abnormal') AS 장비_이상,
    SUM(toll_amount) AS 정산_금액합계
FROM hifive_test_events;

-- 3. 실제 GPS 테이블 검증
SELECT
    COUNT(*) AS gps_전체,
    COUNT(*) FILTER (
        WHERE fix_status = 'FIXED'
        AND status_message = '정상 GPS 데이터'
    ) AS 정상_gps,
    COUNT(*) FILTER (WHERE fix_status = 'NO_FIX') AS no_fix,
    COUNT(*) FILTER (
        WHERE fix_status = 'LOW_ACCURACY'
        OR accuracy_m >= 30
    ) AS 낮은_정확도,
    COUNT(*) FILTER (
        WHERE status_message = '요금 구역 밖 GPS'
    ) AS 요금구역밖_gps
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%';


-- 4. 실제 정산 테이블 검증
SELECT
    COUNT(*) AS 정산_전체,
    COUNT(*) FILTER (WHERE payment_status = 'pending') AS pending,
    COUNT(*) FILTER (WHERE payment_status = 'paid') AS paid,
    COUNT(*) FILTER (WHERE payment_status = 'failed') AS failed,
    COUNT(*) FILTER (WHERE source_type = 'gps_with_plate') AS gps_기반,
    COUNT(*) FILTER (WHERE source_type = 'plate_recognition') AS 번호판_기반,
    COUNT(*) FILTER (WHERE plate_confidence < 0.8) AS 번호판_신뢰도_낮음
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%';



-- 5. 원본 passage_event 검증
SELECT
    COUNT(*) AS 원본_이벤트_전체,
    COUNT(*) FILTER (WHERE payload_size_bytes >= 1024) AS 큰_payload_이벤트,
    MIN(received_at) AS 최초_수신시각,
    MAX(received_at) AS 최근_수신시각
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%';



-- 6. 샘플 데이터 직접 보기
SELECT *
FROM hifive_test_events
ORDER BY detected_at DESC
LIMIT 30;

SELECT *
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
ORDER BY captured_at DESC
LIMIT 30;

SELECT *
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
ORDER BY charged_at DESC
LIMIT 30;

SELECT
    passage_event_id,
    event_id,
    payload_format,
    payload_size_bytes,
    received_at
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%'
ORDER BY received_at DESC
LIMIT 30;


