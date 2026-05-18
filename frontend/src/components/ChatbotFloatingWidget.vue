<script setup>
import { nextTick, ref } from 'vue'
import { askChatbot } from '@/api/chatbot'

const quickQuestions = [
  '지금까지 작업한 내용 요약해줘',
  '오늘 GPS 데이터 몇 건이야?',
  'GPS 이상 몇 건이야?',
  '정산 대기 몇 건이야?',
  '1차선이랑 2차선 중 GPS 이상이 어디가 많아?',
  'GPS 기반 2차선 정산현황 알려줘',
  '카메라 지연 몇 건이야?',
  '장비 상태 알려줘'
]

const isOpen = ref(false)
const question = ref('')
const loading = ref(false)
const chatLog = ref(null)
const messages = ref([
  {
    role: 'bot',
    text: '안녕하세요. HiFive 회원용 대시보드 챗봇입니다. GPS, 정산, 원본 이벤트 현황을 질문해 주세요.'
  }
])

function toggleChat() {
  isOpen.value = !isOpen.value
  if (isOpen.value) {
    scrollToBottom()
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

  messages.value.push({ role: 'user', text: trimmed })
  question.value = ''
  loading.value = true
  await scrollToBottom()

  try {
    const data = await askChatbot(trimmed)
    messages.value.push({
      role: 'bot',
      text: data.answer || '응답이 비어 있습니다.',
      meta: `${data.answer_source || 'unknown'} · ${data.elapsed_sec ?? 0}s`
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
</script>

<template>
  <div class="dashboard-chatbot">
    <section v-if="isOpen" class="chat-window" aria-label="HiFive 챗봇">
      <header class="chat-header">
        <div>
          <strong>HiFive 챗봇</strong>
          <span>실제 백엔드 DB 기준 응답</span>
        </div>
        <button type="button" class="close-btn" aria-label="챗봇 닫기" @click="toggleChat">×</button>
      </header>

      <div ref="chatLog" class="chat-log">
        <div
          v-for="(message, index) in messages"
          :key="index"
          class="chat-message"
          :class="[message.role, { error: message.error }]"
        >
          <p>{{ message.text }}</p>
          <small v-if="message.meta">{{ message.meta }}</small>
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
  width: min(390px, calc(100vw - 32px));
  height: min(640px, calc(100vh - 110px));
  margin-bottom: 14px;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto auto;
  overflow: hidden;
  border: 1px solid rgba(11, 24, 64, 0.16);
  border-radius: 8px;
  background: #ffffff;
  box-shadow: 0 24px 54px rgba(8, 12, 24, 0.32);
}

.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px;
  background: #080c18;
  color: #ffffff;
}

.chat-header div {
  display: grid;
  gap: 3px;
}

.chat-header span {
  color: rgba(255, 255, 255, 0.66);
  font-size: 12px;
}

.close-btn {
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
    width: calc(100vw - 32px);
    height: min(620px, calc(100vh - 96px));
  }
}
</style>

