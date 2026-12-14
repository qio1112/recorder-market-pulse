<template>
  <formatted-text class="content" :text="text" :record-ids="recordIds" source-tags
                  @mouseover="show" @focusin="show" @mouseout="leave" @focusout="leave" />
  <teleport to="body">
    <aside v-if="anchor" ref="card" class="record-preview" :style="position"
           role="tooltip" @mouseenter="keepOpen" @mouseleave="leave">
      <span v-if="loading">Loading record…</span>
      <template v-else-if="record">
        <strong>{{ record.title || 'Untitled record' }}</strong>
        <formatted-text v-if="record.content" :text="record.content" preview />
        <span v-else>No content</span>
      </template>
      <span v-else>Record preview unavailable.</span>
    </aside>
  </teleport>
</template>

<script>
import FormattedText from './ui/FormattedText.vue'
import { getRecordDetail } from '../api/RecordService.js'

export default {
  components: { FormattedText },
  props: {
    text: { type: String, required: true },
    recordIds: { type: Array, required: true }
  },
  data() {
    return { anchor: null, position: {}, record: null, loading: false, openTimer: null, closeTimer: null };
  },
  watch: { text: 'hide' },
  beforeUnmount() { this.hide(); },
  methods: {
    show(event) {
      const link = event.target.closest('a[data-record-id]');
      if (!link) return;
      this.keepOpen();
      if (this.anchor === link) return;
      this.hide();
      this.anchor = link;
      this.loading = true;
      const box = link.getBoundingClientRect();
      const width = Math.min(360, window.innerWidth - 24);
      const above = box.top > window.innerHeight - box.bottom;
      this.position = {
        width: width + 'px',
        left: Math.max(12, Math.min(box.left, window.innerWidth - width - 12)) + 'px',
        [above ? 'bottom' : 'top']: (above ? window.innerHeight - box.top : box.bottom) + 6 + 'px',
        maxHeight: Math.min(240, (above ? box.top : window.innerHeight - box.bottom) - 18) + 'px'
      };
      window.addEventListener('scroll', this.onScroll, true);
      window.addEventListener('resize', this.hide);
      window.addEventListener('keydown', this.onKey);
      this.openTimer = setTimeout(async () => {
        const record = await getRecordDetail(link.dataset.recordId);
        if (this.anchor !== link) return;
        this.record = record && { title: record.title, content: record.content };
        this.loading = false;
      }, 150);
    },
    keepOpen() { clearTimeout(this.closeTimer); },
    leave() {
      if (!this.anchor) return;
      this.keepOpen();
      this.closeTimer = setTimeout(this.hide, 150);
    },
    onScroll(event) {
      if (!this.$refs.card?.contains(event.target)) this.hide();
    },
    onKey(event) {
      if (event.key === 'Escape') this.hide();
    },
    hide() {
      clearTimeout(this.openTimer);
      this.keepOpen();
      this.anchor = null;
      this.record = null;
      window.removeEventListener('scroll', this.onScroll, true);
      window.removeEventListener('resize', this.hide);
      window.removeEventListener('keydown', this.onKey);
    }
  }
}
</script>

<style scoped>
.record-preview {
  position: fixed;
  z-index: 1100;
  box-sizing: border-box;
  overflow: auto;
  overscroll-behavior: contain;
  padding: .8rem .95rem;
  border: 1px solid #c5d6e4;
  border-radius: 8px;
  background: #fff;
  color: #486581;
  box-shadow: 0 6px 24px #102a4326;
  font-size: .85rem;
  overflow-wrap: anywhere;
}
.record-preview strong {
  display: block;
  margin-bottom: .45rem;
  color: #102a43;
  font-size: .95rem;
}
</style>
