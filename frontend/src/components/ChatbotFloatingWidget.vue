<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { askChatbot } from '@/api/chatbot'

const quickQuestions = [
  '대시보드 메뉴 뭐 있어?',
  '실시간 관제 화면 설명해줘',
  '통행 이벤트 화면 뭐야?',
  'GPS 수신 어때?',
  '오늘 GPS 데이터 몇 건이야?',
  'GPS 판정 화면 설명해줘',
  '정산 화면 뭐 볼 수 있어?',
  '정산 대기 몇 건이야?',
  '검수 대기 몇 건이야?',
  'CCTV 영상 보고 싶어',
  '장비 상태 화면 설명해줘',
  '설정에서 뭐 바꿔?'
]

const isOpen = ref(false)
const question = ref('')
const loading = ref(false)
const chatLog = ref(null)
const chatWindowRef = ref(null)

// 챗봇 창 전체 불투명도
// 1에 가까울수록 진하고, 0.15에 가까울수록 뒤 대시보드가 더 잘 보임
const chatOpacity = ref(0.88)

const chatOpacityPercent = computed(() => {
  return `${Math.round(chatOpacity.value * 100)}%`
})

// 채팅창 위치 저장값
// null이면 기본 위치인 우측 하단 버튼 위에 표시하고,
// 사용자가 드래그하면 left/top 좌표로 채팅창만 고정한다.
const chatWindowPosition = ref({
  left: null,
  top: null
})

const dragState = ref({
  dragging: false,
  pointerId: null,
  startX: 0,
  startY: 0,
  startLeft: 0,
  startTop: 0
})

const chatWindowStyle = computed(() => {
  if (
    chatWindowPosition.value.left === null ||
    chatWindowPosition.value.top === null
  ) {
    return {
      '--chat-window-opacity': chatOpacity.value
    }
  }

  return {
    '--chat-window-opacity': chatOpacity.value,
    left: `${chatWindowPosition.value.left}px`,
    top: `${chatWindowPosition.value.top}px`,
    right: 'auto',
    bottom: 'auto'
  }
})

const messages = ref([
  {
    role: 'bot',
    text: '안녕하세요. HiFive 회원용 대시보드 챗봇입니다. 실시간 관제, 통행 이벤트, GPS 판정, 정산, CCTV, 검수, 장비 상태를 질문해 주세요.'
  }
])

function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max)
}

function loadChatWindowPosition() {
  const saved = localStorage.getItem('hifive-chatbot-window-position')

  if (!saved) {
    return
  }

  try {
    const parsed = JSON.parse(saved)

    if (
      typeof parsed.left === 'number' &&
      typeof parsed.top === 'number'
    ) {
      chatWindowPosition.value = {
        left: parsed.left,
        top: parsed.top
      }
    }
  } catch {
    localStorage.removeItem('hifive-chatbot-window-position')
  }
}

function saveChatWindowPosition() {
  if (
    chatWindowPosition.value.left === null ||
    chatWindowPosition.value.top === null
  ) {
    return
  }

  localStorage.setItem(
    'hifive-chatbot-window-position',
    JSON.stringify(chatWindowPosition.value)
  )
}

function resetChatWindowPosition() {
  chatWindowPosition.value = {
    left: null,
    top: null
  }

  localStorage.removeItem('hifive-chatbot-window-position')
}

function keepChatWindowInViewport() {
  if (
    chatWindowPosition.value.left === null ||
    chatWindowPosition.value.top === null
  ) {
    return
  }

  const chatWindow = chatWindowRef.value

  if (!chatWindow) {
    return
  }

  const rect = chatWindow.getBoundingClientRect()

  chatWindowPosition.value = {
    left: clamp(chatWindowPosition.value.left, 8, window.innerWidth - rect.width - 8),
    top: clamp(chatWindowPosition.value.top, 8, window.innerHeight - rect.height - 8)
  }

  saveChatWindowPosition()
}

function startDrag(event) {
  if (event.pointerType === 'mouse' && event.button !== 0) {
    return
  }

  const chatWindow = chatWindowRef.value

  if (!chatWindow) {
    return
  }

  const rect = chatWindow.getBoundingClientRect()

  dragState.value = {
    dragging: true,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    startLeft: rect.left,
    startTop: rect.top
  }

  chatWindowPosition.value = {
    left: rect.left,
    top: rect.top
  }

  event.currentTarget.setPointerCapture(event.pointerId)
  event.preventDefault()
}

function moveDrag(event) {
  if (!dragState.value.dragging || dragState.value.pointerId !== event.pointerId) {
    return
  }

  const chatWindow = chatWindowRef.value

  if (!chatWindow) {
    return
  }

  const rect = chatWindow.getBoundingClientRect()
  const nextLeft = dragState.value.startLeft + event.clientX - dragState.value.startX
  const nextTop = dragState.value.startTop + event.clientY - dragState.value.startY

  chatWindowPosition.value = {
    left: clamp(nextLeft, 8, window.innerWidth - rect.width - 8),
    top: clamp(nextTop, 8, window.innerHeight - rect.height - 8)
  }
}

function endDrag(event) {
  if (!dragState.value.dragging) {
    return
  }

  dragState.value.dragging = false
  dragState.value.pointerId = null
  saveChatWindowPosition()

  if (event.currentTarget?.hasPointerCapture?.(event.pointerId)) {
    event.currentTarget.releasePointerCapture(event.pointerId)
  }
}

function toggleChat() {
  isOpen.value = !isOpen.value

  if (isOpen.value) {
    nextTick(() => {
      keepChatWindowInViewport()
      scrollToBottom()
    })
  }
}

async function scrollToBottom() {
  await nextTick()

  if (chatLog.value) {
    chatLog.value.scrollTop = chatLog.value.scrollHeight
  }
}

async function submitQuestion(text = question.value) {
  const trimmed = text.trim()

  if (!trimmed || loading.value) {
    return
  }

  messages.value.push({
    role: 'user',
    text: trimmed
  })

  question.value = ''
  loading.value = true

  await scrollToBottom()

  try {
    // 중요:
    // 여기서 질문을 프론트에서 표준화하지 않는다.
    // "오늘 정산 얼마?", "어제 정산 얼마?", "5일 전 정산 얼마?" 같은 문장은
    // app.py에서 날짜/의도 파싱을 해야 한다.
    const data = await askChatbot(trimmed)

    messages.value.push({
      role: 'bot',
      text: data.answer || '응답이 비어 있습니다.'
    })
  } catch {
    messages.value.push({
      role: 'bot',
      text: '챗봇 서버에 연결할 수 없습니다. Flask 서버가 127.0.0.1:8000에서 실행 중인지 확인하세요.',
      error: true
    })
  } finally {
    loading.value = false
    await scrollToBottom()
  }
}

onMounted(() => {
  loadChatWindowPosition()

  nextTick(() => {
    keepChatWindowInViewport()
  })

  window.addEventListener('resize', keepChatWindowInViewport)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', keepChatWindowInViewport)
})
</script>

<template>
  <div class="dashboard-chatbot">
    <section
      v-if="isOpen"
      ref="chatWindowRef"
      class="chat-window"
      aria-label="HiFive 챗봇"
      :style="chatWindowStyle"
    >
      <header class="chat-header">
        <div
          class="title-area drag-handle"
          title="마우스로 드래그해서 채팅창만 이동, 더블클릭하면 기본 위치로 초기화"
          @pointerdown="startDrag"
          @pointermove="moveDrag"
          @pointerup="endDrag"
          @pointercancel="endDrag"
          @dblclick="resetChatWindowPosition"
        >
          <strong>HiFive 챗봇</strong>
          <span>회원 대시보드 업무 도우미 · 창 이동</span>
        </div>

        <div class="opacity-control">
          <label for="chat-opacity">투명도</label>
          <input
            id="chat-opacity"
            v-model.number="chatOpacity"
            type="range"
            min="0.15"
            max="1"
            step="0.05"
            aria-label="챗봇 창 투명도 조절"
          />
          <span class="opacity-value">{{ chatOpacityPercent }}</span>
        </div>

        <button type="button" class="close-btn" aria-label="챗봇 닫기" @click="toggleChat">
          ×
        </button>
      </header>

      <div ref="chatLog" class="chat-log">
        <div
          v-for="(message, index) in messages"
          :key="index"
          class="chat-message"
          :class="[message.role, { error: message.error }]"
        >
          <p>{{ message.text }}</p>
        </div>
      </div>

      <div class="quick-list">
        <button
          v-for="item in quickQuestions"
          :key="item"
          type="button"
          :disabled="loading"
          @click="submitQuestion(item)"
        >
          {{ item }}
        </button>
      </div>

      <form class="chat-form" @submit.prevent="submitQuestion()">
        <input
          v-model="question"
          type="text"
          placeholder="질문을 입력하세요"
          :disabled="loading"
        />
        <button type="submit" :disabled="loading || !question.trim()">
          {{ loading ? '조회 중' : '전송' }}
        </button>
      </form>
    </section>

    <button
      type="button"
      class="chat-toggle"
      :aria-label="isOpen ? '챗봇 닫기' : '챗봇 열기'"
      @click="toggleChat"
    >
      <span class="bubble-icon"></span>
      <strong>챗봇</strong>
    </button>
  </div>
</template>

<style scoped>
.dashboard-chatbot {
  position: fixed;
  right: 28px;
  bottom: 28px;
  z-index: 2000;
  font-family: 'Noto Sans KR', sans-serif;
}

.chat-toggle {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  min-width: 112px;
  height: 52px;
  border: 0;
  border-radius: 999px;
  background: #1b3be8;
  color: #ffffff;
  box-shadow: 0 18px 36px rgba(8, 12, 24, 0.28);
  cursor: pointer;
  font: inherit;
  font-weight: 800;
  justify-content: center;
}

.bubble-icon {
  position: relative;
  width: 21px;
  height: 17px;
  border: 2px solid #ffffff;
  border-radius: 9px;
}

.bubble-icon::after {
  content: '';
  position: absolute;
  right: 2px;
  bottom: -6px;
  width: 7px;
  height: 7px;
  border-right: 2px solid #ffffff;
  border-bottom: 2px solid #ffffff;
  transform: rotate(35deg);
  background: #1b3be8;
}

.chat-window {
  position: fixed;
  right: 28px;
  bottom: 94px;
  width: min(390px, calc(100vw - 32px));
  height: min(640px, calc(100vh - 110px));
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto auto;
  overflow: hidden;
  border: 1px solid rgba(11, 24, 64, 0.16);
  border-radius: 8px;
  background: #ffffff;
  box-shadow: 0 24px 54px rgba(8, 12, 24, 0.32);

  /* 창 전체를 투명화해서 뒤 대시보드가 실제로 보이게 함 */
  opacity: var(--chat-window-opacity, 0.88);
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px;
  background: #080c18;
  color: #ffffff;
}

.title-area {
  display: grid;
  gap: 3px;
  min-width: 120px;
}

.title-area span {
  color: rgba(255, 255, 255, 0.66);
  font-size: 12px;
}

.drag-handle {
  cursor: grab;
  user-select: none;
  touch-action: none;
}

.drag-handle:active {
  cursor: grabbing;
}

.opacity-control {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 140px;
  color: rgba(255, 255, 255, 0.78);
  font-size: 11px;
  font-weight: 700;
}

.opacity-control label {
  white-space: nowrap;
}

.opacity-control input {
  width: 70px;
  accent-color: #ffffff;
  cursor: pointer;
}

.opacity-value {
  min-width: 32px;
  text-align: right;
  color: rgba(255, 255, 255, 0.72);
  font-size: 11px;
}

.close-btn {
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: 8px;
  background: transparent;
  color: #ffffff;
  cursor: pointer;
  font-size: 22px;
  line-height: 1;
}

.chat-log {
  overflow-y: auto;
  padding: 16px;
  background: #f3f6ff;
}

.chat-message {
  width: fit-content;
  max-width: 88%;
  margin-bottom: 10px;
  padding: 11px 13px;
  border-radius: 8px;
  line-height: 1.55;
  white-space: pre-wrap;
}

.chat-message p {
  margin: 0;
}

.chat-message small {
  display: block;
  margin-top: 4px;
  color: rgba(11, 24, 64, 0.48);
  font-size: 11px;
}

.chat-message.bot {
  background: #ffffff;
  border: 1px solid rgba(11, 24, 64, 0.12);
  color: #0b1840;
}

.chat-message.user {
  margin-left: auto;
  background: #1b3be8;
  color: #ffffff;
}

.chat-message.user small {
  color: rgba(255, 255, 255, 0.72);
}

.chat-message.error {
  border-color: rgba(220, 38, 38, 0.38);
  color: #991b1b;
}

.quick-list {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding: 12px 14px;
  border-top: 1px solid rgba(11, 24, 64, 0.1);
  background: #ffffff;
}

.quick-list button {
  flex: 0 0 auto;
  border: 1px solid rgba(11, 24, 64, 0.12);
  border-radius: 999px;
  background: #f7f9ff;
  color: #0b1840;
  padding: 8px 11px;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  font-weight: 700;
}

.quick-list button:hover {
  border-color: #1b3be8;
  color: #1b3be8;
}

.chat-form {
  display: flex;
  gap: 8px;
  padding: 14px;
  border-top: 1px solid rgba(11, 24, 64, 0.1);
  background: #ffffff;
}

.chat-form input {
  flex: 1;
  min-width: 0;
  border: 1px solid rgba(11, 24, 64, 0.16);
  border-radius: 8px;
  padding: 11px 12px;
  color: #0b1840;
  font: inherit;
}

.chat-form input:focus {
  outline: none;
  border-color: #1b3be8;
  box-shadow: 0 0 0 3px rgba(27, 59, 232, 0.12);
}

.chat-form button {
  border: 0;
  border-radius: 8px;
  background: #1b3be8;
  color: #ffffff;
  padding: 0 14px;
  cursor: pointer;
  font: inherit;
  font-weight: 800;
}

.chat-form button:disabled,
.quick-list button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

@media (max-width: 640px) {
  .dashboard-chatbot {
    right: 16px;
    bottom: 16px;
  }

  .chat-window {
    right: 16px;
    bottom: 82px;
    width: calc(100vw - 32px);
    height: min(620px, calc(100vh - 96px));
  }

  .chat-header {
    padding: 14px;
  }

  .opacity-control {
    display: none;
  }
}
</style>