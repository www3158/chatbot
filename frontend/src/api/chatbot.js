import axios from 'axios'

const chatbotClient = axios.create({
  baseURL: import.meta.env.VITE_CHATBOT_API_BASE_URL || '/chatbot-api',
  headers: { 'Content-Type': 'application/json' },
  timeout: 10000
})

export async function askChatbot(question) {
  const response = await chatbotClient.post('/chat', { question })
  return response.data
}

