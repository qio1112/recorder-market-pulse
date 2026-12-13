import { readChatEvents } from '../utils/llmStream'
import http from './http'
import store from '../store'
import { API_BASE_URL } from './config'

export const serviceNames = {
  stock_news: 'Daily market news', record_labels: 'Record labels', chat_record: 'Chat to record',
  chat: 'Chat', health: 'Health check'
};

export function modelLabel(model) {
  if (model.local) return 'Local · ' + model.name;
  return model.id === 'gpt-6-luna' ? 'GPT-6 Luna · Economy' : 'GPT-6.2 Sol · Performance';
}

export async function getModels() {
  return (await http.get('/llm/models')).data;
}

export async function getModelSettings() {
  return (await http.get('/llm/settings')).data;
}

export async function saveModelSettings(settings) {
  return (await http.put('/llm/settings', settings)).data;
}

export async function getUsage(period) {
  return (await http.get('/llm/usage', { params: { period } })).data;
}

function toApiMessages(messages) {
  return messages.map(({ role, content }) => ({ role, content }));
}

export async function streamChat(messages, model, signal, onEvent) {
  const response = await fetch(API_BASE_URL + '/llm/chat/stream', {
    method: 'POST', signal,
    headers: {
      Authorization: 'Bearer ' + store.getters['user/getJwtToken'],
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({ messages: toApiMessages(messages), model })
  });
  if (!response.ok) {
    const error = new Error('Chat unavailable');
    error.response = response;
    throw error;
  }
  return readChatEvents(response.body, onEvent);
}

export async function generateRecordLabels({ title = '', content = '', maxLabels = 8 } = {}) {
  const response = await http.post('/llm/record-labels', {
    title,
    content,
    maxLabels
  }, {
    // Allow Spring's 10-second connect and 270-second read timeouts to finish first.
    timeout: 5 * 60 * 1000
  });
  return response.data;
}

export async function saveLlmChatAsRecord(messages, isPublic = false) {
  const response = await http.post('/llm/chat-record', {
    messages: toApiMessages(messages),
    public: isPublic
  }, {
    timeout: 3 * 60 * 1000
  });
  return response.data;
}
