from datetime import datetime
from fastapi import FastAPI
from pydantic import BaseModel
from typing import Any

app = FastAPI(title="HiFive Mock Dashboard API")

state = {
    "event_received": 1248,
    "today_traffic": 1248,
    "review_pending": 36,
    "gps_out_count": 8,
    "camera_delay_count": 3,
    "field_alert_count": 3,
    "settlement_pending": 142,
    "settlement_hold": 36,
    "settlement_done": 2356,
    "today_settlement_amount": 2450800,
    "equipment_status": "정상",
    "camera_status": "정상",
    "gps_status": "정상",
    "network_status": "정상",
    "fastapi_received_count": 1288,
    "fastapi_error_count": 0,
    "fastapi_latency_ms": 42,
}


class PatchMetrics(BaseModel):
    data: dict[str, Any]


def response_payload():
    updated_at = datetime.now().isoformat(timespec="seconds")

    return {
        "ok": True,
        "source": "mock_fastapi",
        "updatedAt": updated_at,

        # app.py에서 어떤 키를 보더라도 잡히도록 flat key와 nested key를 같이 제공
        "event_received": state["event_received"],
        "eventReceived": state["event_received"],
        "event_received_count": state["event_received"],

        "today_traffic": state["today_traffic"],
        "todayTraffic": state["today_traffic"],
        "traffic_count": state["today_traffic"],

        "review_pending": state["review_pending"],
        "reviewPending": state["review_pending"],
        "review_pending_count": state["review_pending"],

        "gps_out_count": state["gps_out_count"],
        "gpsOutCount": state["gps_out_count"],

        "camera_delay_count": state["camera_delay_count"],
        "cameraDelayCount": state["camera_delay_count"],

        "field_alert_count": state["field_alert_count"],
        "alertCount": state["field_alert_count"],
        "fieldAlertCount": state["field_alert_count"],

        "settlement_pending": state["settlement_pending"],
        "settlementPending": state["settlement_pending"],

        "settlement_hold": state["settlement_hold"],
        "settlementHold": state["settlement_hold"],

        "settlement_done": state["settlement_done"],
        "settlementDone": state["settlement_done"],

        "today_settlement_amount": state["today_settlement_amount"],
        "todaySettlementAmount": state["today_settlement_amount"],

        "equipment_status": state["equipment_status"],
        "equipmentStatus": state["equipment_status"],

        "fastapi_received_count": state["fastapi_received_count"],
        "fastapiReceivedCount": state["fastapi_received_count"],

        "fastapi_error_count": state["fastapi_error_count"],
        "fastapiErrorCount": state["fastapi_error_count"],

        "fastapi_latency_ms": state["fastapi_latency_ms"],
        "fastapiLatencyMs": state["fastapi_latency_ms"],

        "summary": {
            "eventReceived": state["event_received"],
            "todayTraffic": state["today_traffic"],
            "reviewPending": state["review_pending"],
            "gpsOutCount": state["gps_out_count"],
            "cameraDelayCount": state["camera_delay_count"],
            "fieldAlertCount": state["field_alert_count"],
            "settlementPending": state["settlement_pending"],
            "settlementHold": state["settlement_hold"],
            "settlementDone": state["settlement_done"],
            "todaySettlementAmount": state["today_settlement_amount"],
            "equipmentStatus": state["equipment_status"],
        },

        "metrics": {
            "event_received": state["event_received"],
            "today_traffic": state["today_traffic"],
            "review_pending": state["review_pending"],
            "gps_out_count": state["gps_out_count"],
            "camera_delay_count": state["camera_delay_count"],
            "field_alert_count": state["field_alert_count"],
            "settlement_pending": state["settlement_pending"],
            "settlement_hold": state["settlement_hold"],
            "settlement_done": state["settlement_done"],
            "today_settlement_amount": state["today_settlement_amount"],
        },

        "equipment": {
            "status": state["equipment_status"],
            "camera": state["camera_status"],
            "gps": state["gps_status"],
            "network": state["network_status"],
        },

        "fastapi": {
            "receivedCount": state["fastapi_received_count"],
            "errorCount": state["fastapi_error_count"],
            "latencyMs": state["fastapi_latency_ms"],
        },
    }


@app.get("/api/dashboard/summary")
def dashboard_summary():
    return response_payload()


@app.get("/api/dashboard/metrics")
def dashboard_metrics():
    return response_payload()


@app.get("/dashboard/summary")
def dashboard_summary_alt():
    return response_payload()


@app.get("/dashboard/metrics")
def dashboard_metrics_alt():
    return response_payload()


@app.get("/metrics")
def metrics():
    return response_payload()


@app.get("/status")
def status():
    return response_payload()


@app.post("/api/mock/set")
def update_metrics(payload: PatchMetrics):
    for key, value in payload.data.items():
        if key in state:
            state[key] = value

    return {
        "ok": True,
        "message": "mock metrics updated",
        "state": state,
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
    }