/*
HiFive 더미 데이터 종합 확인 쿼리

pgAdmin Query Tool에서 그대로 실행하면 됩니다.

DB 접속 정보:
- Host: 127.0.0.1
- Port: 5433
- Database: hifive
- User: postgres
- Password: 1234

주의:
- passage_event.payload_bytes는 oid large object 컬럼이라 직접 열람하지 않습니다.
- payload 내용 확인은 현재 DB 구조상 별도 파싱 로직이 필요합니다.
*/


-- ============================================================
-- 1. 전체 테이블 적재 건수
-- ============================================================

SELECT 'hifive_test_events' AS table_name, COUNT(*) AS row_count FROM hifive_test_events
UNION ALL
SELECT 'gps_telemetry', COUNT(*) FROM gps_telemetry
UNION ALL
SELECT 'toll_history', COUNT(*) FROM toll_history
UNION ALL
SELECT 'passage_event', COUNT(*) FROM passage_event
ORDER BY table_name;


-- ============================================================
-- 2. 한 화면용 종합 요약
-- ============================================================

SELECT
    -- 대시보드용 더미 데이터
    (SELECT COUNT(*) FROM hifive_test_events) AS dashboard_total,
    (SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 0) AS dashboard_normal,
    (SELECT COUNT(*) FROM hifive_test_events WHERE is_anomaly = 1) AS dashboard_anomaly,
    (SELECT COUNT(*) FROM hifive_test_events WHERE settlement_status = '정산대기') AS dashboard_settlement_waiting,
    (SELECT COUNT(*) FROM hifive_test_events WHERE settlement_status = '정산보류') AS dashboard_settlement_hold,
    (SELECT COUNT(*) FROM hifive_test_events WHERE review_status = '검수필요') AS dashboard_review_pending,
    (SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'gps_out_of_area') AS dashboard_gps_out,
    (SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'camera_delay') AS dashboard_camera_delay,
    (SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'communication_delay') AS dashboard_communication_delay,
    (SELECT COUNT(*) FROM hifive_test_events WHERE anomaly_type = 'edge_abnormal') AS dashboard_edge_abnormal,
    (SELECT COALESCE(SUM(toll_amount), 0) FROM hifive_test_events) AS dashboard_toll_amount_sum,

    -- 실제 GPS 테이블
    (SELECT COUNT(*) FROM gps_telemetry WHERE plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%') AS gps_total,
    (
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND fix_status = 'FIXED'
          AND status_message = '정상 GPS 데이터'
    ) AS gps_normal,
    (
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND NOT (fix_status = 'FIXED' AND status_message = '정상 GPS 데이터')
    ) AS gps_anomaly,
    (
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND fix_status = 'NO_FIX'
    ) AS gps_no_fix,
    (
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND (fix_status = 'LOW_ACCURACY' OR accuracy_m >= 30)
    ) AS gps_low_accuracy,
    (
        SELECT COUNT(*)
        FROM gps_telemetry
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND status_message = '요금 구역 밖 GPS'
    ) AS gps_out_of_zone,

    -- 실제 정산 테이블
    (SELECT COUNT(*) FROM toll_history WHERE plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%') AS toll_total,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND payment_status = 'pending'
    ) AS toll_pending,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND payment_status = 'paid'
    ) AS toll_paid,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND payment_status = 'failed'
    ) AS toll_failed,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND source_type = 'gps_with_plate'
    ) AS toll_gps_based,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND source_type = 'plate_recognition'
    ) AS toll_plate_based,
    (
        SELECT COUNT(*)
        FROM toll_history
        WHERE (plate_number LIKE 'TEST-%' OR gps_device_id LIKE 'TEST-GPS-%')
          AND plate_confidence < 0.8
    ) AS toll_low_plate_confidence,

    -- 원본 이벤트 테이블
    (SELECT COUNT(*) FROM passage_event WHERE event_id LIKE 'TEST-PASSAGE-%') AS passage_total,
    (
        SELECT COUNT(*)
        FROM passage_event
        WHERE event_id LIKE 'TEST-PASSAGE-%'
          AND payload_size_bytes >= 1024
    ) AS passage_large_payload;


-- ============================================================
-- 3. 대시보드 더미 데이터 상세
-- ============================================================

SELECT
    COUNT(*) AS total_count,
    COUNT(*) FILTER (WHERE is_anomaly = 0) AS normal_count,
    COUNT(*) FILTER (WHERE is_anomaly = 1) AS anomaly_count,
    COUNT(*) FILTER (WHERE settlement_status = '정산대기') AS settlement_waiting_count,
    COUNT(*) FILTER (WHERE settlement_status = '정산보류') AS settlement_hold_count,
    COUNT(*) FILTER (WHERE review_status = '검수필요') AS review_pending_count,
    COUNT(*) FILTER (WHERE anomaly_type = 'gps_out_of_area') AS gps_out_count,
    COUNT(*) FILTER (WHERE anomaly_type = 'camera_delay') AS camera_delay_count,
    COUNT(*) FILTER (WHERE anomaly_type = 'communication_delay') AS communication_delay_count,
    COUNT(*) FILTER (WHERE anomaly_type = 'edge_abnormal') AS edge_abnormal_count,
    SUM(toll_amount) AS toll_amount_sum,
    MIN(detected_at) AS first_detected_at,
    MAX(detected_at) AS last_detected_at
FROM hifive_test_events;

SELECT
    COALESCE(anomaly_type, 'normal_or_waiting') AS anomaly_type,
    COUNT(*) AS count
FROM hifive_test_events
GROUP BY COALESCE(anomaly_type, 'normal_or_waiting')
ORDER BY count DESC, anomaly_type;

SELECT
    site_id,
    site_name,
    lane_no,
    COUNT(*) AS total_count,
    COUNT(*) FILTER (WHERE is_anomaly = 1) AS anomaly_count,
    COUNT(*) FILTER (WHERE settlement_status = '정산대기') AS settlement_waiting_count,
    COUNT(*) FILTER (WHERE settlement_status = '정산보류') AS settlement_hold_count,
    COUNT(*) FILTER (WHERE review_status = '검수필요') AS review_pending_count
FROM hifive_test_events
GROUP BY site_id, site_name, lane_no
ORDER BY site_id, lane_no;

SELECT
    settlement_status,
    payment_status,
    COUNT(*) AS count,
    SUM(toll_amount) AS amount_sum
FROM hifive_test_events
GROUP BY settlement_status, payment_status
ORDER BY count DESC;


-- ============================================================
-- 4. GPS 실제 테이블 상세
-- ============================================================

SELECT
    fix_status,
    status_message,
    COUNT(*) AS count,
    ROUND(AVG(accuracy_m)::numeric, 2) AS avg_accuracy_m
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY fix_status, status_message
ORDER BY count DESC;

SELECT
    lane_id,
    COUNT(*) AS total_count,
    COUNT(*) FILTER (
        WHERE fix_status = 'FIXED'
          AND status_message = '정상 GPS 데이터'
    ) AS normal_count,
    COUNT(*) FILTER (
        WHERE NOT (fix_status = 'FIXED' AND status_message = '정상 GPS 데이터')
    ) AS anomaly_count,
    COUNT(*) FILTER (WHERE fix_status = 'NO_FIX') AS no_fix_count,
    COUNT(*) FILTER (WHERE fix_status = 'LOW_ACCURACY' OR accuracy_m >= 30) AS low_accuracy_count,
    COUNT(*) FILTER (WHERE status_message = '요금 구역 밖 GPS') AS out_of_zone_count
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY lane_id
ORDER BY lane_id;

SELECT
    gps_device_id,
    edge_node_id,
    COUNT(*) AS total_count,
    COUNT(*) FILTER (
        WHERE NOT (fix_status = 'FIXED' AND status_message = '정상 GPS 데이터')
    ) AS anomaly_count
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY gps_device_id, edge_node_id
ORDER BY anomaly_count DESC, total_count DESC
LIMIT 30;


-- ============================================================
-- 5. 정산 실제 테이블 상세
-- ============================================================

SELECT
    payment_status,
    COUNT(*) AS count,
    SUM(amount) AS amount_sum
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY payment_status
ORDER BY count DESC;

SELECT
    source_type,
    COUNT(*) AS count,
    SUM(amount) AS amount_sum,
    COUNT(*) FILTER (WHERE plate_confidence < 0.8) AS low_plate_confidence_count
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY source_type
ORDER BY count DESC;

SELECT
    lane_id,
    COUNT(*) AS total_count,
    COUNT(*) FILTER (WHERE payment_status = 'pending') AS pending_count,
    COUNT(*) FILTER (WHERE payment_status = 'paid') AS paid_count,
    COUNT(*) FILTER (WHERE payment_status = 'failed') AS failed_count,
    SUM(amount) AS amount_sum
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
GROUP BY lane_id
ORDER BY lane_id;


-- ============================================================
-- 6. 원본 passage_event 상세
-- ============================================================

SELECT
    payload_format,
    COUNT(*) AS count,
    MIN(payload_size_bytes) AS min_payload_size,
    MAX(payload_size_bytes) AS max_payload_size,
    ROUND(AVG(payload_size_bytes)::numeric, 2) AS avg_payload_size,
    COUNT(*) FILTER (WHERE payload_size_bytes >= 1024) AS large_payload_count,
    MIN(received_at) AS first_received_at,
    MAX(received_at) AS last_received_at
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%'
GROUP BY payload_format;

SELECT
    CASE
        WHEN payload_size_bytes >= 1024 THEN 'large_payload'
        ELSE 'normal_payload'
    END AS payload_group,
    COUNT(*) AS count
FROM passage_event
WHERE event_id LIKE 'TEST-PASSAGE-%'
GROUP BY payload_group
ORDER BY payload_group;


-- ============================================================
-- 7. 샘플 데이터 확인
-- ============================================================

SELECT
    event_id,
    site_id,
    site_name,
    lane_no,
    plate_number,
    gps_status,
    camera_status,
    edge_status,
    ingress_status,
    settlement_status,
    review_status,
    hold_reason,
    toll_amount,
    is_anomaly,
    anomaly_type,
    detected_at
FROM hifive_test_events
ORDER BY detected_at DESC
LIMIT 30;

SELECT
    gps_telemetry_id,
    gps_device_id,
    plate_number,
    edge_node_id,
    lane_id,
    latitude,
    longitude,
    accuracy_m,
    fix_status,
    status_message,
    captured_at
FROM gps_telemetry
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
ORDER BY captured_at DESC
LIMIT 30;

SELECT
    toll_history_id,
    plate_number,
    gps_device_id,
    lane_id,
    amount,
    payment_status,
    source_type,
    plate_confidence,
    charged_at
FROM toll_history
WHERE plate_number LIKE 'TEST-%'
   OR gps_device_id LIKE 'TEST-GPS-%'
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
