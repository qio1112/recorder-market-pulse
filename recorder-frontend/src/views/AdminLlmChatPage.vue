<template>
  <section class="llm-chat workspace-page workspace-panel">
    <header class="page-header workspace-header">
      <h1>LLM Chat</h1>
      <select v-if="models.length" v-model="model" aria-label="Chat model" :disabled="busy">
        <option disabled value="">Select a model</option>
        <option v-for="m in models" :key="m.id" :value="m.id">{{ modelLabel(m) }}</option>
      </select>
      <div class="header-actions">
        <label class="mode-toggle" title="Show record-agent tool usage details above LLM answers.">
          <input
            v-model="showToolUsageInfo"
            type="checkbox"
            :disabled="isSending"
            @change="saveToolUsagePreference"
          >
          <span>Show tool info</span>
        </label>
        <button
          v-if="!noConnection && !isChecking"
          type="button"
          class="text-button"
          :disabled="busy || lastRole !== 'assistant'"
          title="Uses the Chat to record model and fallback configured in Admin Tools"
          @click="saveChatRecord"
        >
          {{ isSavingRecord ? 'Adding...' : 'Add Chat As Record' }}
        </button>
        <button
          type="button"
          class="icon-button"
          :disabled="busy" title="Start new chat"
          aria-label="Start new chat"
          @click="refreshChatHistory"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M21 12a9 9 0 0 1-15.2 6.5" />
            <path d="M3 12a9 9 0 0 1 15.2-6.5" />
            <path d="M18 2v4h-4" />
            <path d="M6 22v-4h4" />
          </svg>
        </button>
      </div>
    </header>
    <p
      v-if="recordMessage"
      class="record-message"
      :class="{ error: recordMessageIsError }"
    >
      {{ recordMessage }}
    </p>

    <div v-if="isChecking && !visibleMessages.length" class="connection-empty">
      Checking LLM connection...
    </div>

    <div v-else-if="noConnection && !visibleMessages.length" class="connection-empty">
      No models available. <button @click="checkConnection">Refresh</button>
    </div>

    <template v-else>
      <p v-if="noConnection" class="connection-banner">
        No models available. <button @click="checkConnection">Refresh</button>
      </p>
      <div class="conversation" ref="conversation" @scroll="trackScroll">
        <p class="hint" v-if="!visibleMessages.length">Ask a question, search your records or look up recent news.</p>
        <div
          v-for="(message, index) in visibleMessages"
          :key="index"
          class="message"
          :class="message.role"
        >
          <div class="message-meta">
            <div class="message-author">
              <span class="role">{{ message.role === 'user' ? 'You' : 'LLM' }}</span>
              <span
                v-if="message.role === 'assistant' && message.model"
                class="model-name"
                :title="message.provider ? `Provider: ${message.provider}` : 'Model used for this reply'"
              >
                {{ message.model }}
              </span>
            </div>
            <time v-if="message.createdAt" :datetime="message.createdAt">
              {{ formatMessageTime(message.createdAt) }}
            </time>
          </div>
          <div
            v-if="shouldShowToolUsages(message)"
            class="tool-usage"
          >
            <div
              v-for="(usage, usageIndex) in message.toolUsages"
              :key="usageIndex"
            >
              {{ usage }}
            </div>
          </div>
          <chat-record-text v-if="message.role === 'assistant' && message.recordIds?.length"
                            :text="message.content" :record-ids="message.recordIds" />
          <formatted-text v-else class="content" :text="message.content" :source-tags="message.role === 'assistant'" />
          <button v-if="message.role === 'assistant'" type="button" class="inline-action"
                  @click="copyReply(message)">{{ copied === message ? 'Copied' : 'Copy' }}</button>
        </div>
        <div
          v-if="isSending"
          class="message assistant waiting-message"
          role="status"
          aria-live="polite"
          aria-label="Waiting for the model to reply"
        >
          <div class="message-meta">
            <span class="role">LLM</span>
          </div>
          <formatted-text v-if="partial" class="content" :text="partial" preview />
          <div v-else class="reply-waiting">
            <span>{{ activity }}</span>
            <span class="typing-dots" aria-hidden="true">
              <i></i><i></i><i></i>
            </span>
          </div>
        </div>
      </div>

      <div class="chat-options">
        <span class="hint">{{ !model ? 'Select a model to continue.' : localChat ? 'Local chat' : 'OpenAI receives the conversation when you send.' }}</span>
        <button v-if="lastRole && !isSending" class="inline-action" type="button" :disabled="!canSend" @click="retry">
          {{ lastRole === 'user' ? 'Retry' : 'Regenerate' }}
        </button>
      </div>
      <form class="composer" @submit.prevent="sendMessage">
        <textarea
          ref="input" v-model="draft" rows="3" aria-label="Message"
          placeholder="Message · Shift + Enter for a new line"
          @keydown.enter.exact="enter"
        ></textarea>
        <button v-if="isSending" type="button" class="text-button" @click="controller.abort()">Stop</button>
        <base-button v-else class="send-button" mode="primary" :disabled="!canSend || !draft.trim()">
          <span>Send</span>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="m4 4 17 8-17 8 4-8-4-8Z" />
            <path d="M8 12h13" />
          </svg>
        </base-button>
      </form>
    </template>
  </section>
</template>

<script>
import { saveLlmChatAsRecord, getModels, modelLabel, streamChat } from '../api/LlmService.js'
import { parseJwtInfo } from '../api/UserService.js'
import FormattedText from '../components/ui/FormattedText.vue'
import ChatRecordText from '../components/ChatRecordText.vue'

const SYSTEM_MESSAGE = {
  role: 'system',
  content: 'You help the Recorder admin. Match the level of detail to the question.'
}
const CHAT_HISTORY_STORAGE_KEY = 'recorder.llmChat.messages'
const CHAT_TOOL_USAGE_STORAGE_KEY = 'recorder.llmChat.showToolUsageInfo'

export default {
  name: 'AdminLlmChatPage',
  components: { FormattedText, ChatRecordText },
  data() {
    return {
      messages: [SYSTEM_MESSAGE],
      draft: '',
      models: [],
      model: '',
      partial: '',
      pendingText: '',
      previewTimer: null,
      activity: '',
      controller: null,
      copied: null,
      follow: true,
      isChecking: true,
      isSending: false,
      isSavingRecord: false,
      recordMessage: '',
      recordMessageIsError: false,
      noConnection: false,
      showToolUsageInfo: false
    }
  },
  computed: {
    visibleMessages() {
      return this.messages.filter((message) => message.role !== 'system');
    },
    busy() { return this.isSending || this.isSavingRecord || this.isChecking; },
    lastRole() { return this.visibleMessages.at(-1)?.role; },
    canSend() { return !this.busy && !!this.model; },
    localChat() { return this.models.find(m => m.id === this.model)?.local; }
  },
  beforeUnmount() {
    this.controller?.abort();
    this.resetPreview();
  },
  mounted() {
    this.loadToolUsagePreference();
    this.loadChatHistory();
    this.checkConnection();
  },
  methods: {
    modelLabel,
    async copyReply(message) {
      try {
        await navigator.clipboard.writeText(message.content);
        this.copied = message;
        setTimeout(() => { if (this.copied === message) this.copied = null; }, 1800);
      } catch {
        this.recordMessage = 'Clipboard unavailable. Select the text to copy it.';
        this.recordMessageIsError = true;
      }
    },
    loadToolUsagePreference() {
      this.showToolUsageInfo = localStorage.getItem(CHAT_TOOL_USAGE_STORAGE_KEY) === 'true';
    },
    saveToolUsagePreference() {
      localStorage.setItem(CHAT_TOOL_USAGE_STORAGE_KEY, this.showToolUsageInfo ? 'true' : 'false');
    },
    getStoredTokenInfo() {
      return parseJwtInfo(localStorage.getItem('token'));
    },
    clearStoredChatHistory() {
      localStorage.removeItem(CHAT_HISTORY_STORAGE_KEY);
      this.messages = [SYSTEM_MESSAGE];
    },
    loadChatHistory() {
      const tokenInfo = this.getStoredTokenInfo();
      if (tokenInfo.expired) {
        this.clearStoredChatHistory();
        return;
      }
      try {
        const parsed = JSON.parse(localStorage.getItem(CHAT_HISTORY_STORAGE_KEY) || '[]');
        if (!Array.isArray(parsed)) {
          this.messages = [SYSTEM_MESSAGE];
          return;
        }
        const storedMessages = parsed
          .map(this.normalizeStoredMessage)
          .filter(Boolean);
        this.messages = [SYSTEM_MESSAGE, ...storedMessages];
        this.$nextTick(this.scrollToBottom);
      } catch (error) {
        this.clearStoredChatHistory();
      }
    },
    saveChatHistory() {
      const tokenInfo = this.getStoredTokenInfo();
      if (tokenInfo.expired) {
        this.clearStoredChatHistory();
        return;
      }
      localStorage.setItem(
        CHAT_HISTORY_STORAGE_KEY,
        JSON.stringify(this.visibleMessages)
      );
    },
    refreshChatHistory() {
      this.clearStoredChatHistory();
      this.draft = '';
      this.checkConnection();
      this.recordMessage = '';
      this.recordMessageIsError = false;
      this.$nextTick(this.scrollToBottom);
    },
    clearHistoryIfAuthError(error) {
      const status = error?.response?.status;
      if (status === 401 || status === 403) {
        this.clearStoredChatHistory();
        return true;
      }
      return false;
    },
    async checkConnection() {
      this.isChecking = true;
      this.model = '';
      this.models = [];
      try {
        this.models = (await getModels()).filter(m => m.available);
        const previous = this.visibleMessages.at(-1)?.selection;
        const selected = this.models.find(m => m.id === previous);
        // Never silently switch an existing local conversation to a cloud model.
        const preferred = this.models.find(m => m.local) || (!this.lastRole && this.models[0]);
        this.model = selected?.id || preferred?.id || '';
      } catch (error) {
        this.clearHistoryIfAuthError(error);
      } finally {
        this.isChecking = false;
        this.noConnection = !this.models.length;
        this.$nextTick(() => this.$refs.input?.focus());
      }
    },
    normalizeStoredMessage(message) {
      if (!['user', 'assistant'].includes(message?.role) || typeof message.content !== 'string') {
        return null;
      }
      if (message.role === 'assistant' && /<\|?\/?tool_calls?\|?>/i.test(message.content)) {
        return null;
      }
      // Older replies predate recordIds and passed strict validation of every bracketed ID.
      const oldRecordReply = Array.isArray(message.toolUsages) &&
        message.toolUsages.some(usage => typeof usage === 'string' && usage.startsWith('Used qdrant tool to search'));
      return {
        role: message.role,
        recordIds: Array.isArray(message.recordIds) ? message.recordIds : oldRecordReply
          ? Array.from(message.content.matchAll(/\[(\d+)\]/g), match => match[1]) : [],
        selection: message.selection,
        content: message.content,
        createdAt: this.isValidDateString(message.createdAt) ? message.createdAt : null,
        toolUsages: Array.isArray(message.toolUsages)
          ? message.toolUsages.filter((usage) => typeof usage === 'string' && usage.trim())
          : [],
        provider: typeof message.provider === 'string' ? message.provider : null,
        model: typeof message.model === 'string' ? message.model : null
      };
    },
    createChatMessage(role, content, toolUsages = [], provider = null, model = null, recordIds = []) {
      return {
        role,
        selection: this.model,
        content,
        createdAt: new Date().toISOString(),
        toolUsages: Array.isArray(toolUsages) ? toolUsages : [],
        recordIds: Array.isArray(recordIds) ? recordIds : [],
        provider: typeof provider === 'string' ? provider : null,
        model: typeof model === 'string' ? model : null
      };
    },
    shouldShowToolUsages(message) {
      return this.showToolUsageInfo
        && message?.role === 'assistant'
        && Array.isArray(message.toolUsages)
        && message.toolUsages.length > 0;
    },
    isValidDateString(value) {
      return typeof value === 'string' && !Number.isNaN(new Date(value).getTime());
    },
    formatMessageTime(value) {
      if (!this.isValidDateString(value)) return '';
      return new Date(value).toLocaleString([], {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    },
    enter(event) {
      if (event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      this.sendMessage();
    },
    sendMessage() {
      if (!this.canSend || !this.draft.trim()) return;
      this.messages.push(this.createChatMessage('user', this.draft.trim()));
      this.saveChatHistory();
      this.draft = '';
      this.generate();
    },
    retry() {
      if (this.canSend) this.generate(this.lastRole === 'assistant');
    },
    trackScroll() {
      const el = this.$refs.conversation;
      if (el) this.follow = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
    },
    resetPreview() {
      clearTimeout(this.previewTimer);
      this.previewTimer = null;
      this.partial = '';
      this.pendingText = '';
    },
    receive(event) {
      if (event.type === 'delta') {
        // Batch tokens so long tables and code blocks are not reparsed for every token.
        this.pendingText += event.text;
        if (!this.previewTimer) {
          this.previewTimer = setTimeout(() => {
            this.partial = this.pendingText;
            this.previewTimer = null;
            this.$nextTick(() => { if (this.follow) this.scrollToBottom(); });
          }, 80);
        }
        return;
      }
      if (event.type === 'buffered') this.activity = 'Waiting for local reply';
      if (event.type === 'reset' || event.type === 'tool') {
        this.resetPreview();
        this.activity = event.type === 'reset' ? 'Thinking'
          : event.name === 'search_records' ? 'Searching records' : 'Searching the web';
      }
      this.$nextTick(() => { if (this.follow) this.scrollToBottom(); });
    },
    async generate(regenerate = false) {
      this.isSending = true;
      this.controller = new AbortController();
      this.follow = true;
      this.activity = 'Thinking';
      this.recordMessage = '';
      this.recordMessageIsError = false;
      this.$nextTick(this.scrollToBottom);
      try {
        const history = regenerate ? this.messages.slice(0, -1) : this.messages;
        const response = await streamChat(history, this.model, this.controller.signal, this.receive);
        if (regenerate) this.messages.pop();
        this.messages.push(this.createChatMessage(
          'assistant', response.reply, response.toolUsages, response.provider, response.model, response.recordIds
        ));
        this.saveChatHistory();
      } catch (error) {
        if (this.clearHistoryIfAuthError(error)) {
          this.models = [];
          this.model = '';
          this.noConnection = true;
          return;
        }
        this.recordMessageIsError = !this.controller.signal.aborted;
        this.recordMessage = this.recordMessageIsError
          ? 'Reply failed. Retry or choose another model.' : 'Reply stopped.';
      } finally {
        this.resetPreview();
        this.controller = null;
        this.isSending = false;
        this.$nextTick(() => {
          if (this.follow) this.scrollToBottom();
          this.$refs.input?.focus();
        });
      }
    },
    async saveChatRecord() {
      if (this.isSavingRecord || !this.visibleMessages.length) return;
      this.isSavingRecord = true;
      this.recordMessage = '';
      this.recordMessageIsError = false;
      try {
        const response = await saveLlmChatAsRecord(this.visibleMessages, false);
        if (response?.status !== 'started' && !response?.recordId) {
          throw new Error('Record job was not started');
        }
        this.recordMessage = response?.message || 'Chat record creation started.';
        this.recordMessageIsError = false;
      } catch (error) {
        this.clearHistoryIfAuthError(error);
        this.recordMessage = 'Failed to add chat as record.';
        this.recordMessageIsError = true;
      } finally {
        this.isSavingRecord = false;
      }
    },
    scrollToBottom() {
      const el = this.$refs.conversation;
      if (el) {
        el.scrollTop = el.scrollHeight;
      }
    }
  }
}
</script>

<style scoped>
.llm-chat {
  max-width: 960px;
  height: calc(100dvh - 7rem);
  min-height: 28rem;
  display: flex;
  flex-direction: column;
  gap: 0.8rem;
}

select {
  max-width: 100%;
  min-width: 0;
  border: 1px solid #bcccdc;
  background: white;
  color: #102a43;
  padding: .45rem;
  border-radius: 4px;
}
.chat-options { display: flex; align-items: center; justify-content: space-between; }
.hint { color: #52667c; font-size: .8rem; }
.inline-action { background: none; border: 0; padding: .2rem 0; color: #006a80; font-size: .78rem; cursor: pointer; }
.inline-action:disabled { opacity: .5; }
.page-header, .header-actions { flex-wrap: wrap; }
.page-header h1 {
  margin: 0;
  color: #0f4c81;
  font-size: 1.4rem;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.mode-toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  min-height: 2.25rem;
  color: #334e68;
  font-size: 0.78rem;
  font-weight: 700;
  white-space: nowrap;
}

.mode-toggle input {
  width: 1rem;
  height: 1rem;
  accent-color: #2f80ed;
}

.icon-button {
  display: inline-grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  border: 1px solid #cfd7e2;
  border-radius: 4px;
  background: #f7fafc;
  color: #0f4c81;
  cursor: pointer;
  font-size: 1rem;
  line-height: 1;
}

.icon-button svg {
  width: 1.15rem;
  height: 1.15rem;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.icon-button:hover,
.icon-button:focus-visible {
  border-color: #2f80ed;
  background: #eef6ff;
  outline: none;
}

.text-button {
  min-height: 2.25rem;
  padding: 0.42rem 0.65rem;
  border: 1px solid #cfd7e2;
  border-radius: 4px;
  background: #f7fafc;
  color: #0f4c81;
  cursor: pointer;
  font: inherit;
  font-size: 0.78rem;
  font-weight: 700;
}

.text-button:hover,
.text-button:focus-visible {
  border-color: #2f80ed;
  background: #eef6ff;
  outline: none;
}

.text-button:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.record-message {
  margin: -0.25rem 0 0;
  color: #0f7b4d;
  font-size: 0.8rem;
  font-weight: 700;
}

.record-message.error {
  color: #d64045;
}

.connection-empty {
  border: 1px solid #d9e2ec;
  border-radius: 4px;
  background: #f7fafc;
  color: #52606d;
  padding: 0.85rem;
  font-size: 0.8rem;
  flex: 1;
}

.connection-banner {
  margin: 0;
  padding: 0.55rem 0.7rem;
  border: 1px solid #f0c7c1;
  border-radius: 4px;
  background: #fff7f5;
  color: #b42318;
  font-size: 0.78rem;
  font-weight: 700;
}

.conversation {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  border: 1px solid #d9e2ec;
  border-radius: 4px;
  background: #f7fafc;
  padding: 0.6rem;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}

.message {
  flex-shrink: 0;
  min-width: 0;
  max-width: min(48rem, 92%);
  padding: 0.5rem 0.6rem;
  border: 1px solid #d9e2ec;
  border-radius: 4px;
  background: #fff;
  overflow: visible;
}

.message.user {
  align-self: flex-end;
  background: #e5f3ff;
}

.message.assistant {
  align-self: flex-start;
}

.message-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.7rem;
  margin-bottom: 0.22rem;
}

.message-author {
  display: flex;
  align-items: baseline;
  gap: 0.45rem;
  min-width: 0;
}

.role,
.message-meta time {
  font-size: 0.72rem;
  line-height: 1.15;
}

.role {
  font-weight: 700;
  color: #52606d;
}

.model-name {
  max-width: 24rem;
  overflow: hidden;
  color: #627d98;
  font-size: 0.68rem;
  line-height: 1.15;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.message-meta time {
  color: #7b8794;
  white-space: nowrap;
}

.tool-usage {
  margin: 0 0 0.45rem;
  padding: 0.35rem 0.45rem;
  border: 1px solid #cfe0f5;
  border-radius: 4px;
  background: #f3f8ff;
  color: #334e68;
  font-size: 0.74rem;
  line-height: 1.3;
  overflow-wrap: anywhere;
}

.waiting-message {
  min-width: 7.5rem;
  color: #52606d;
}

.reply-waiting {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.8rem;
}

.typing-dots {
  display: inline-flex;
  gap: 0.2rem;
}

.typing-dots i {
  width: 0.35rem;
  height: 0.35rem;
  border-radius: 50%;
  background: #2f80ed;
  animation: typing-dot 1.2s ease-in-out infinite;
}

.typing-dots i:nth-child(2) {
  animation-delay: 0.15s;
}

.typing-dots i:nth-child(3) {
  animation-delay: 0.3s;
}

@keyframes typing-dot {
  0%, 60%, 100% { opacity: 0.3; transform: translateY(0); }
  30% { opacity: 1; transform: translateY(-0.2rem); }
}

.composer {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 0.75rem;
  align-items: end;
}

.send-button {
  min-width: 5.5rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
}

.send-button svg {
  width: 1rem;
  height: 1rem;
  fill: none;
  stroke: currentColor;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 1.8;
}

@media (prefers-reduced-motion: reduce) {
  .typing-dots i {
    animation: none;
    opacity: 0.7;
  }
}

textarea {
  width: 100%;
  resize: none;
  height: 5rem;
  border: 1px solid #cfd7e2;
  border-radius: 4px;
  padding: 0.6rem;
  font: inherit;
  font-size: 0.84rem;
}

textarea:focus {
  outline: none;
  border-color: #2f80ed;
  box-shadow: 0 0 0 3px rgba(47, 128, 237, 0.14);
}

@media (max-width: 640px) {
  .llm-chat {
    height: calc(100dvh - 7.5rem);
    gap: .5rem;
    margin: 0.75rem;
  }

  .page-header { gap: .35rem; margin-bottom: 0; }
  .header-actions { gap: .3rem; justify-content: center; }
  .chat-options { gap: .5rem; }
  .send-button { min-width: auto; }

  textarea {
    height: 4rem;
  }
}
</style>
