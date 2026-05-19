import json
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path

from flask import Flask, Response, request, send_from_directory


ROOT_DIR = Path(__file__).resolve().parent
DIST_DIR = ROOT_DIR / "frontend" / "dist"

CHATBOT_BASE_URL = os.getenv("CHATBOT_BASE_URL", "http://127.0.0.1:8000")
SPRING_BASE_URL = os.getenv("SPRING_BASE_URL", "http://127.0.0.1:8585")

app = Flask(__name__, static_folder=None)


def serve_index():
    html = (DIST_DIR / "index.html").read_text(encoding="utf-8")
    member_payload = json.dumps(
        {
            "memberId": 1,
            "memberName": "테스트 회원",
            "role": "MEMBER",
            "assignedDashboardId": "SEOUL_A",
            "companyName": "HiFive 테스트",
        },
        ensure_ascii=False,
    )
    login_script = (
        "<script>"
        f"localStorage.setItem('hifive.member', {json.dumps(member_payload, ensure_ascii=False)});"
        "</script>"
    )
    chatbot_enhancement_script = r"""
<style>
  .chat-window {
    opacity: var(--hifive-chat-opacity, 0.88);
  }

  .chat-header {
    cursor: grab;
    user-select: none;
    touch-action: none;
  }

  .chat-header:active {
    cursor: grabbing;
  }

  .hifive-opacity-control {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    margin-left: auto;
    color: rgba(255, 255, 255, 0.78);
    font-size: 11px;
    font-weight: 700;
    white-space: nowrap;
  }

  .hifive-opacity-control input {
    width: 74px;
    accent-color: #ffffff;
    cursor: pointer;
  }

  .hifive-opacity-control output {
    min-width: 32px;
    color: rgba(255, 255, 255, 0.72);
    text-align: right;
  }

  .dashboard-chatbot .quick-list {
    display: none !important;
  }

  .hifive-related-panel {
    padding: 11px 14px 12px;
    border-top: 1px solid rgba(11, 24, 64, 0.1);
    background: #ffffff;
  }

  .hifive-related-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
    color: #0b1840;
    font-size: 12px;
    font-weight: 800;
  }

  .hifive-related-head span {
    color: rgba(11, 24, 64, 0.52);
    font-size: 11px;
    font-weight: 700;
  }

  .hifive-related-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    max-height: 154px;
    overflow-y: auto;
    padding-right: 2px;
  }

  .hifive-related-card {
    display: grid;
    gap: 3px;
    min-width: 0;
    border: 1px solid rgba(11, 24, 64, 0.12);
    border-radius: 8px;
    background: #f7f9ff;
    color: #0b1840;
    padding: 9px 10px;
    text-align: left;
    cursor: pointer;
    font: inherit;
  }

  .hifive-related-card:hover {
    border-color: #1b3be8;
    background: #eef3ff;
  }

  .hifive-related-card strong {
    overflow: hidden;
    color: #0b1840;
    font-size: 12px;
    font-weight: 900;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .hifive-related-card small {
    overflow: hidden;
    color: rgba(11, 24, 64, 0.62);
    font-size: 11px;
    line-height: 1.35;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .hifive-related-card em {
    width: fit-content;
    border-radius: 999px;
    background: rgba(27, 59, 232, 0.1);
    color: #1b3be8;
    padding: 2px 6px;
    font-size: 10px;
    font-style: normal;
    font-weight: 800;
  }

  @media (max-width: 640px) {
    .hifive-opacity-control {
      display: none;
    }

    .hifive-related-grid {
      grid-template-columns: 1fr;
      max-height: 132px;
    }
  }
</style>
<script>
(() => {
  const OPACITY_KEY = 'hifive-chatbot-window-opacity';
  const MIN_MARGIN = 8;
  let sessionPosition = null;
  const RELATED_CARD_GROUPS = {
    default: [
      { title: '오늘 통행', desc: 'PostgreSQL 통행 수 조회', question: '오늘 통행량 얼마?' },
      { title: '날짜 통행', desc: '5/13 같은 날짜 조회', question: '5/13일 통행량 얼마?' },
      { title: '이벤트 수신', desc: 'FastAPI/대시보드 수신 건수', question: '이벤트 수신 몇 건?' },
      { title: 'GPS 수신', desc: '장비 GPS 수신 상태', question: 'GPS 수신 어때?' },
      { title: '정산 대기', desc: '정산 DB 상태 집계', question: '정산 대기 몇 건이야?' },
      { title: '검수 대기', desc: '검수 필요 데이터', question: '검수 대기 몇 건이야?' },
      { title: 'CCTV 위치', desc: '영상 확인 화면 안내', question: 'CCTV 영상 보고 싶어' },
    ],
    traffic: [
      { title: '오늘 통행', desc: '오늘 DB 통행 수', question: '오늘 통행량 얼마?' },
      { title: '어제 통행', desc: '어제 날짜로 조회', question: '어제 통행량 얼마?' },
      { title: '5/13 통행', desc: '지정 날짜 조회', question: '5/13일 통행량 얼마?' },
      { title: '이벤트 수신', desc: '수신 이벤트 건수', question: '이벤트 수신 몇 건?' },
    ],
    gps: [
      { title: 'GPS 수신', desc: '정상/이상 상태', question: 'GPS 수신 어때?' },
      { title: 'GPS 이탈', desc: '구역 밖 GPS 건수', question: 'GPS 이탈 몇 건이야?' },
      { title: 'NO_FIX', desc: '미수신 GPS 건수', question: 'NO_FIX 몇 건이야?' },
      { title: '차선별 GPS', desc: '차선별 이상 비교', question: '차선별 GPS 이상 알려줘' },
    ],
    settlement: [
      { title: '정산 금액', desc: '통행료 합계', question: '오늘 정산 금액 얼마?' },
      { title: '정산 대기', desc: 'pending 상태 건수', question: '정산 대기 몇 건이야?' },
      { title: '결제 완료', desc: 'paid 상태 건수', question: '결제 완료 몇 건이야?' },
      { title: '정산 실패', desc: 'failed 상태 건수', question: '정산 실패 몇 건이야?' },
    ],
    review: [
      { title: '검수 대기', desc: '검수 필요 건수', question: '검수 대기 몇 건이야?' },
      { title: '카메라 지연', desc: '카메라/검수 제한 확인', question: '카메라 지연 몇 건이야?' },
      { title: 'CCTV 영상', desc: '영상 화면 위치', question: 'CCTV 영상 보고 싶어' },
      { title: '검수 사유', desc: '가능한 사유 집계', question: '검수 사유 알려줘' },
    ],
    equipment: [
      { title: '장비 상태', desc: '장비 정상/이상', question: '장비 상태 어때?' },
      { title: '통신 상태', desc: 'LTE/Ingress 상태', question: '통신 상태 어때?' },
      { title: 'GPS 수신', desc: '장비 GPS Fix', question: 'GPS 수신 어때?' },
      { title: '이벤트 수신', desc: '통행 이벤트 수신', question: '이벤트 수신 상태 어때?' },
    ],
  };

  function clamp(value, min, max) {
    return Math.min(Math.max(value, min), max);
  }

  function getSavedOpacity() {
    const saved = Number.parseFloat(localStorage.getItem(OPACITY_KEY));
    return Number.isFinite(saved) ? clamp(saved, 0.15, 1) : 0.88;
  }

  function setOpacity(chatWindow, value) {
    const opacity = clamp(Number.parseFloat(value), 0.15, 1);
    chatWindow.style.setProperty('--hifive-chat-opacity', String(opacity));
    localStorage.setItem(OPACITY_KEY, String(opacity));

    const output = chatWindow.querySelector('.hifive-opacity-control output');
    if (output) {
      output.textContent = `${Math.round(opacity * 100)}%`;
    }
  }

  function getConversationText(chatWindow) {
    const userMessages = Array.from(chatWindow.querySelectorAll('.chat-message.user'));
    const lastUserMessage = userMessages[userMessages.length - 1];

    if (lastUserMessage) {
      return lastUserMessage.textContent || '';
    }

    return '';
  }

  function detectRelatedTopic(chatWindow) {
    const text = getConversationText(chatWindow);

    if (/GPS|NO_FIX|수신|이탈|정확도/i.test(text)) {
      return 'gps';
    }
    if (/정산|결제|통행료|금액|수납|보류|대기/i.test(text)) {
      return 'settlement';
    }
    if (/검수|CCTV|카메라|영상|판독/i.test(text)) {
      return 'review';
    }
    if (/장비|통신|LTE|Ingress|이벤트 수신/i.test(text)) {
      return 'equipment';
    }
    if (/통행|이벤트|차량|5\/13|어제/i.test(text)) {
      return 'traffic';
    }

    return 'default';
  }

  function submitRelatedQuestion(question) {
    const chatWindow = document.querySelector('.dashboard-chatbot .chat-window');
    const form = chatWindow?.querySelector('.chat-form');
    const input = form?.querySelector('input');

    if (!form || !input || input.disabled) {
      return;
    }

    const valueSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
    if (valueSetter) {
      valueSetter.call(input, question);
    } else {
      input.value = question;
    }

    input.dispatchEvent(new Event('input', { bubbles: true }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  }

  function renderRelatedSearchCards(chatWindow) {
    const quickList = chatWindow.querySelector('.quick-list');
    const chatForm = chatWindow.querySelector('.chat-form');

    if (!quickList || !chatForm) {
      return;
    }

    quickList.style.display = 'none';

    let panel = chatWindow.querySelector('.hifive-related-panel');
    if (!panel) {
      panel = document.createElement('div');
      panel.className = 'hifive-related-panel';
      chatWindow.insertBefore(panel, chatForm);
    }

    const topic = detectRelatedTopic(chatWindow);
    if (panel.dataset.topic === topic) {
      return;
    }

    panel.dataset.topic = topic;
    const items = RELATED_CARD_GROUPS[topic] || RELATED_CARD_GROUPS.default;
    panel.innerHTML = `
      <div class="hifive-related-head">
        <strong>연관 검색어</strong>
        <span>카드 클릭 시 DB 조회</span>
      </div>
      <div class="hifive-related-grid">
        ${items.map(item => `
          <button type="button" class="hifive-related-card" data-question="${item.question.replace(/"/g, '&quot;')}">
            <strong>${item.title}</strong>
            <small>${item.desc}</small>
            <em>DB 조회</em>
          </button>
        `).join('')}
      </div>
    `;

    panel.querySelectorAll('.hifive-related-card').forEach(card => {
      card.addEventListener('click', () => submitRelatedQuestion(card.dataset.question || ''));
    });
  }

  function applyPosition(chatWindow, position) {
    if (!position) {
      return;
    }

    const rect = chatWindow.getBoundingClientRect();
    const left = clamp(position.left, MIN_MARGIN, window.innerWidth - rect.width - MIN_MARGIN);
    const top = clamp(position.top, MIN_MARGIN, window.innerHeight - rect.height - MIN_MARGIN);

    chatWindow.style.position = 'fixed';
    chatWindow.style.left = `${left}px`;
    chatWindow.style.top = `${top}px`;
    chatWindow.style.right = 'auto';
    chatWindow.style.bottom = 'auto';
  }

  function resetPosition(chatWindow) {
    sessionPosition = null;
    chatWindow.style.left = '';
    chatWindow.style.top = '';
    chatWindow.style.right = '';
    chatWindow.style.bottom = '';
  }

  function addOpacityControl(chatWindow, header) {
    if (header.querySelector('.hifive-opacity-control')) {
      return;
    }

    const control = document.createElement('label');
    control.className = 'hifive-opacity-control';
    control.innerHTML = `
      <span>투명도</span>
      <input type="range" min="0.15" max="1" step="0.05" aria-label="챗봇 투명도 조절">
      <output></output>
    `;

    const input = control.querySelector('input');
    input.value = String(getSavedOpacity());
    input.addEventListener('pointerdown', event => event.stopPropagation());
    input.addEventListener('input', event => setOpacity(chatWindow, event.target.value));

    const closeButton = header.querySelector('.close-btn, button[aria-label*="닫기"]');
    if (closeButton) {
      header.insertBefore(control, closeButton);
    } else {
      header.appendChild(control);
    }

    setOpacity(chatWindow, input.value);
  }

  function addDrag(chatWindow, header) {
    let dragState = null;

    header.addEventListener('pointerdown', event => {
      if (event.button !== 0) {
        return;
      }

      if (event.target.closest('button, input, textarea, select, label, .hifive-opacity-control')) {
        return;
      }

      const rect = chatWindow.getBoundingClientRect();
      dragState = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        startLeft: rect.left,
        startTop: rect.top,
        width: rect.width,
        height: rect.height,
      };

      chatWindow.style.position = 'fixed';
      chatWindow.style.left = `${rect.left}px`;
      chatWindow.style.top = `${rect.top}px`;
      chatWindow.style.right = 'auto';
      chatWindow.style.bottom = 'auto';
      header.setPointerCapture(event.pointerId);
      event.preventDefault();
    });

    header.addEventListener('pointermove', event => {
      if (!dragState || dragState.pointerId !== event.pointerId) {
        return;
      }

      const nextLeft = clamp(
        dragState.startLeft + event.clientX - dragState.startX,
        MIN_MARGIN,
        window.innerWidth - dragState.width - MIN_MARGIN
      );
      const nextTop = clamp(
        dragState.startTop + event.clientY - dragState.startY,
        MIN_MARGIN,
        window.innerHeight - dragState.height - MIN_MARGIN
      );

      chatWindow.style.left = `${nextLeft}px`;
      chatWindow.style.top = `${nextTop}px`;
    });

    function endDrag(event) {
      if (!dragState) {
        return;
      }

      const rect = chatWindow.getBoundingClientRect();
      sessionPosition = {
        left: rect.left,
        top: rect.top,
      };

      if (header.hasPointerCapture?.(event.pointerId)) {
        header.releasePointerCapture(event.pointerId);
      }

      dragState = null;
    }

    header.addEventListener('pointerup', endDrag);
    header.addEventListener('pointercancel', endDrag);
    header.addEventListener('dblclick', () => resetPosition(chatWindow));
  }

  function normalizeChatbotCopy(chatWindow, header) {
    const subtitle = header.querySelector('span');
    if (subtitle && /백엔드|DB/.test(subtitle.textContent || '')) {
      subtitle.textContent = '회원 대시보드 데이터 응답 · 창 이동';
    }

    const firstBotText = chatWindow.querySelector('.chat-log .chat-message.bot p');
    if (firstBotText && /GPS, 정산, 원본 이벤트/.test(firstBotText.textContent || '')) {
      firstBotText.textContent = '안녕하세요. HiFive 회원용 대시보드 챗봇입니다. 통행, 이벤트 수신, GPS, 정산, 검수, CCTV, 장비/통신 상태를 질문해 주세요.';
    }
  }

  function enhanceChatbotWindow() {
    const chatWindow = document.querySelector('.dashboard-chatbot .chat-window');
    if (!chatWindow) {
      return;
    }

    const header = chatWindow.querySelector('.chat-header');
    if (!header) {
      return;
    }

    if (chatWindow.dataset.hifiveEnhanced === 'true') {
      normalizeChatbotCopy(chatWindow, header);
      renderRelatedSearchCards(chatWindow);
      return;
    }

    chatWindow.dataset.hifiveEnhanced = 'true';
    normalizeChatbotCopy(chatWindow, header);
    addOpacityControl(chatWindow, header);
    addDrag(chatWindow, header);
    renderRelatedSearchCards(chatWindow);
    applyPosition(chatWindow, sessionPosition);
  }

  window.addEventListener('resize', () => {
    const chatWindow = document.querySelector('.dashboard-chatbot .chat-window');
    if (chatWindow) {
      applyPosition(chatWindow, sessionPosition);
    }
  });

  new MutationObserver(enhanceChatbotWindow).observe(document.documentElement, {
    childList: true,
    subtree: true,
  });

  document.addEventListener('DOMContentLoaded', enhanceChatbotWindow);
  setInterval(enhanceChatbotWindow, 800);
})();
</script>
"""

    if "hifive.member" not in html:
        html = html.replace("</head>", f"{login_script}{chatbot_enhancement_script}</head>")

    return Response(html, content_type="text/html; charset=utf-8")


def proxy_request(base_url: str, target_path: str):
    target_url = f"{base_url.rstrip('/')}/{target_path.lstrip('/')}"
    if request.query_string:
        target_url += "?" + request.query_string.decode("utf-8", errors="ignore")

    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in {"host", "content-length", "connection"}
    }
    body = request.get_data() if request.method not in {"GET", "HEAD"} else None

    upstream_request = urllib.request.Request(
        target_url,
        data=body,
        headers=headers,
        method=request.method,
    )

    try:
        with urllib.request.urlopen(upstream_request, timeout=12) as upstream:
            response_body = upstream.read()
            response_headers = dict(upstream.headers.items())
            return Response(
                response_body,
                status=upstream.status,
                content_type=response_headers.get("Content-Type"),
            )
    except urllib.error.HTTPError as exc:
        return Response(
            exc.read(),
            status=exc.code,
            content_type=exc.headers.get("Content-Type", "application/json"),
        )
    except Exception as exc:
        return Response(
            json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False),
            status=502,
            content_type="application/json; charset=utf-8",
        )


@app.route("/chatbot-api/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def chatbot_proxy(path):
    return proxy_request(CHATBOT_BASE_URL, f"/api/{path}")


@app.route("/api/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def spring_proxy(path):
    return proxy_request(SPRING_BASE_URL, f"/api/{path}")


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def vue_app(path):
    requested = DIST_DIR / path

    if path and requested.is_file():
        content_type = mimetypes.guess_type(str(requested))[0]
        return send_from_directory(DIST_DIR, path, mimetype=content_type)

    return serve_index()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5173, debug=False)
