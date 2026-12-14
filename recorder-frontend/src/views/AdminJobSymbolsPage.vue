<template>
  <section class="symbol-page" :class="{wide: lists.length > 1}">
    <router-link to="/tools/admin">← Admin Tools</router-link>
    <h1>{{ labels[jobType] || 'Review symbols' }}</h1>
    <p v-if="loading" role="status">Loading symbols…</p>
    <template v-else-if="lists.length">
      <p>Both save buttons write the full list, including unchecked entries. Check only the entries you want to run now.</p>
      <div class="lists">
        <fieldset v-for="list in lists" :key="list.key" :disabled="!!saving">
          <header>
            <div>
              <h2>{{ names[list.key] }}</h2>
              <code>{{ files[list.key].filename }}</code>
            </div>
            <span class="count">{{ checkedCount(list) }} / {{ list.rows.length }} selected</span>
          </header>
          <p v-if="isNews" class="tip">Choose Symbol or Topic on each row. Use letters, numbers and spaces for topics. Topics go to search providers and appear in public records.</p>
          <form v-else @submit.prevent="addSymbol(list)">
            <input v-model="list.input" :aria-label="'Symbol for ' + names[list.key]" placeholder="Enter symbol"
                   class="ticker" autocomplete="off" @paste="checkPaste(list, $event)" @input="list.error = ''">
            <button type="submit" :disabled="!list.input.trim()">Add symbol</button>
          </form>
          <p v-if="list.error" class="invalid" role="alert">{{ list.error }}</p>
          <div class="list-heading">
            <label>
              <input type="checkbox" :checked="list.rows.length > 0 && checkedCount(list) === list.rows.length"
                     :indeterminate="checkedCount(list) > 0 && checkedCount(list) < list.rows.length"
                     :disabled="!list.rows.length" @change="selectAll(list, $event.target.checked)">
              Select all
            </label>
            <button v-if="isNews" @click="addNewsRow(list)">+ Add row</button>
            <span v-else>This run</span>
          </div>
          <ul>
            <li v-for="(row, index) in list.rows" :key="row.id" :class="{news: isNews, changed: changed(row)}">
              <template v-if="isNews">
                <input v-model="row.checked" type="checkbox" :aria-label="'Run row ' + (index + 1) + ' ' + row.text">
                <select v-model="row.type" :aria-label="'Type for row ' + (index + 1)" @change="edited(row)">
                  <option value="symbol">Symbol</option>
                  <option value="topic">Topic</option>
                </select>
                <input v-model="row.text" :id="'entry-' + row.id" type="text" :class="{ticker: row.type === 'symbol'}"
                       :aria-label="(row.type === 'topic' ? 'Topic' : 'Symbol') + ' for row ' + (index + 1)"
                       :placeholder="row.type === 'topic' ? 'gold price or 黄金价格' : 'Enter symbol'"
                       :aria-invalid="!!row.error" :aria-describedby="row.error ? 'error-' + row.id : null"
                       autocomplete="off" @paste="checkPaste(row, $event)" @input="edited(row)">
              </template>
              <label v-else>
                <input v-model="row.checked" type="checkbox">
                <span class="entry">{{ row.text }}</span>
                <small v-if="!row.original">New</small>
              </label>
              <button class="delete" :aria-label="'Delete ' + (row.text || 'row ' + (index + 1)) + ' from ' + files[list.key].filename"
                      @click="remove(list, index)">Delete</button>
              <span v-if="row.error" :id="'error-' + row.id" class="invalid" role="alert">{{ row.error }}</span>
            </li>
          </ul>
          <p v-if="!list.rows.length">No entries in this list.</p>
          <p v-if="removed(list).length" class="pending">Pending deletion — {{ removed(list).join(', ') }}</p>
        </fieldset>
      </div>
    </template>
    <footer v-if="!loading">
      <div v-if="error" class="problem" role="alert">
        {{ error }}
        <button v-if="conflict || !lists.length" @click="load">Reload latest lists</button>
      </div>
      <div v-if="lists.length" class="actions">
        <span aria-live="polite">{{ hint }}</span>
        <button :disabled="!!saving" @click="reset">Reset</button>
        <button :disabled="saveDisabled" @click="save(false)">
          {{ saving === 'save' ? 'Saving…' : 'Save Without Run' }}
        </button>
        <button class="primary" :disabled="saveDisabled || !total" @click="save(true)">
          {{ saving === 'run' ? 'Saving…' : 'Save and Run' }}
        </button>
      </div>
    </footer>
  </section>
</template>

<script>
import { getJobSymbols, saveJobSymbols, saveSymbolsAndRun } from '../api/AdminToolsService.js'
import { JOB_TYPE_LABELS, jobEntryKey, jobListEdit, newsEntry } from '../utils/adminJobs.js'

export default {
  name: 'AdminJobSymbolsPage',
  props: { id: { type: String, required: true } },
  data() {
    return {
      labels: JOB_TYPE_LABELS, names: { stock: 'Stocks', option: 'Options', news: 'Market news' },
      jobType: '', files: {}, lists: [], nextId: 0, loading: true, saving: '', saved: false, error: '', conflict: false
    };
  },
  computed: {
    isNews() { return this.jobType === 'MARKET_NEWS_SUMMARY_RECORD'; },
    total() { return this.lists.reduce((n, list) => n + this.checkedCount(list), 0); },
    pendingInput() { return this.lists.some(list => list.input.trim()); },
    saveDisabled() { return !!this.saving || this.conflict || this.pendingInput; },
    hint() {
      if (this.pendingInput) return 'Add or clear the typed symbol first.';
      if (this.saved) return 'Saved. No job started.';
      if (this.lists.some(list => list.rows.some(this.changed) || this.removed(list).length)) return 'Unsaved changes';
      return this.total ? this.total + ' selected for this run' : 'Select an entry to run.';
    }
  },
  watch: { id: { immediate: true, handler: 'load' } },
  methods: {
    async load() {
      const id = this.id;
      this.loading = true;
      this.error = '';
      this.conflict = false;
      this.lists = [];
      try {
        const data = await getJobSymbols(id);
        if (id !== this.id) return;
        this.jobType = data.jobType;
        this.files = data.files;
        this.reset();
      } catch {
        this.error = 'Could not load the symbol files. Please try again.';
      } finally {
        if (id === this.id) this.loading = false;
      }
    },
    makeRow(original = '', checked = true) {
      // The DOM key must stay stable while an input is blank or being renamed.
      return { id: ++this.nextId, original, ...newsEntry(original), checked, error: '' };
    },
    reset() {
      if (!this.conflict) this.error = '';
      this.saved = false;
      this.lists = Object.entries(this.files).map(([key, file]) => ({
        key, rows: file.symbols.map(symbol => this.makeRow(symbol)), input: '', error: ''
      }));
    },
    checkedCount(list) {
      return list.rows.filter(row => row.checked).length;
    },
    selectAll(list, checked) {
      for (const row of list.rows) row.checked = checked;
    },
    changed(row) {
      const original = newsEntry(row.original);
      return !row.original || original.type !== row.type || original.text !== row.text;
    },
    removed(list) {
      const remaining = new Set(list.rows.map(row => row.original));
      return this.files[list.key].symbols.filter(key => !remaining.has(key)).map(key => {
        const { type, text } = newsEntry(key);
        return type === 'topic' ? 'Topic · ' + text : text;
      });
    },
    edited(target) {
      this.saved = false;
      target.error = '';
      if (!this.conflict) this.error = '';
    },
    checkPaste(target, event) {
      // Browsers silently join lines pasted into a single-line input.
      if (/[\r\n]/.test(event.clipboardData.getData('text'))) {
        event.preventDefault();
        target.error = 'Enter one line at a time.';
      }
    },
    focusRow(row) {
      this.$nextTick(() => {
        const input = document.getElementById('entry-' + row.id);
        input?.focus();
        input?.scrollIntoView({ block: 'center' });
      });
    },
    addNewsRow(list) {
      this.edited(list);
      const row = this.makeRow();
      list.rows.push(row);
      this.focusRow(row);
    },
    addSymbol(list) {
      let symbol;
      try {
        symbol = jobEntryKey('symbol', list.input);
      } catch (error) {
        list.error = error.message;
        return;
      }
      if (list.rows.some(row => row.text === symbol)) {
        list.error = symbol + ' is already in this list.';
        return;
      }
      this.edited(list);
      const original = this.files[list.key].symbols.includes(symbol) ? symbol : '';
      list.rows.push({ ...this.makeRow(original), text: symbol });
      list.input = '';
    },
    remove(list, index) {
      list.rows.splice(index, 1);
      this.edited(list);
    },
    buildEdits(run) {
      const edits = {};
      for (const list of this.lists) {
        const { edit, index, error } = jobListEdit(this.files[list.key], list.rows, run);
        if (error) {
          if (this.isNews) {
            const row = list.rows[index];
            row.error = error;
            this.focusRow(row);
          } else {
            list.error = error;
          }
          return null;
        }
        edits[list.key] = edit;
      }
      return edits;
    },
    acceptSave(edits, versions) {
      // Advance Reset and the next version check together, keeping this run's checkboxes.
      for (const list of this.lists) {
        const file = this.files[list.key];
        file.version = versions[list.key];
        file.symbols = edits[list.key].symbols;
        list.rows = file.symbols.map((key, i) => this.makeRow(key, list.rows[i].checked));
      }
      this.saved = true;
    },
    async save(run) {
      if (this.saveDisabled || (run && !this.total)) return;
      const edits = this.buildEdits(run);
      if (!edits) return;
      const id = this.id;
      this.saving = run ? 'run' : 'save';
      this.error = '';
      try {
        if (!run) {
          const result = await saveJobSymbols(id, edits);
          if (id === this.id) this.acceptSave(edits, result.versions);
          return;
        }
        const result = await saveSymbolsAndRun(id, edits);
        if (id !== this.id) return;
        if (result.status === 'SKIPPED') {
          this.error = 'A run is already active. No changes were saved.';
          return;
        }
        await this.$router.replace({ path: '/tools/admin', query: { execution: result.id, jobType: this.jobType } });
      } catch (err) {
        if (id !== this.id) return;
        this.conflict = err.response?.status === 409;
        const detail = err.response?.data?.detail;
        this.error = typeof detail === 'string' ? detail : 'Could not confirm the save. Reload the lists before retrying.';
      } finally {
        this.saving = '';
      }
    }
  }
}
</script>

<style scoped>
.symbol-page { max-width: 680px; margin: 1.25rem auto; padding: 0 1rem; color: #102a43; font-size: .91rem; }
.wide { max-width: 1000px; }
a { color: #006879; text-decoration: none; }
a:hover { text-decoration: underline; }
h1 { margin: .85rem 0 .45rem; font-size: 1.4rem; }
h2 { margin: 0 0 .2rem; font-size: 1.06rem; }
p { margin: .4rem 0 .9rem; line-height: 1.5; color: #40566d; }
.lists { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 350px), 1fr)); align-items: start; }
fieldset, footer { min-width: 0; background: white; border: 1px solid #d4dfe8; border-radius: 9px; margin: 0; padding: 1rem; }
header, form, .list-heading, li, .actions, label { display: flex; align-items: center; gap: .6rem; }
header, .list-heading, li { justify-content: space-between; }
header { flex-wrap: wrap; }
code, .list-heading { font-size: .79rem; color: #52687b; }
.count, small { color: #006454; background: #e0f5ef; border-radius: 4px; padding: .28rem .45rem; font-weight: bold; }
form { margin: 1rem 0; }
input:not([type]), input[type=text], select, button { border: 1px solid #bcccdc; border-radius: 4px; font-family: inherit; }
form button { padding: .48rem .6rem; font-size: .8rem; }
form input { flex: 1; min-width: 0; }
.ticker { text-transform: uppercase; }
select { color: #164962; background: white; }
.tip { font-size: .86rem; margin: .85rem 0; }
.news {
  display: grid;
  grid-template-columns: auto 6.25rem minmax(0, 1fr) auto;
  gap: .5rem;
}
.news input[type=text], .news select { min-width: 0; width: 100%; box-sizing: border-box; color: #102a43; background: white; }
.news input[aria-invalid=true] { border-color: #ac2b33; }
.news .invalid { grid-column: 2 / -1; font-size: .85rem; }
.changed { background: #f0faf9; box-shadow: inset 3px 0 #00768d; }
.list-heading button { padding: .38rem .6rem; font-size: .85rem; background: white; }
.entry, li label { min-width: 0; }
.entry { flex: 1; }
input::placeholder { text-transform: none; }
input[type=checkbox] { accent-color: #00768d; height: 1rem; width: 1rem; flex-shrink: 0; margin: 0; }
button { background: #f8fafc; color: #164962; cursor: pointer; font-size: inherit; font-weight: 600; padding: .55rem .75rem; }
button:hover:not(:disabled) { background: #e8f3f7; }
button:disabled { cursor: default; opacity: .55; }
ul { list-style: none; margin: 0; padding: 0; }
.list-heading { background: #f1f5f9; padding: .55rem; border-radius: 4px; }
li { padding: .3rem .55rem; border-bottom: 1px solid #e5e8ed; }
li label { flex: 1; font-weight: bold; padding: .45rem 0; overflow-wrap: anywhere; }
label, input[type=checkbox] { cursor: pointer; }
.delete { color: #ac2b33; background: transparent; border: none; font-size: .82rem; padding: .45rem; }
.delete:hover:not(:disabled), .problem { background: #fff0ef; }
.invalid, .problem, .pending { color: #992d29; }
.pending { margin: .9rem 0 0; overflow-wrap: anywhere; }
footer { position: sticky; bottom: .6rem; margin-top: 1rem; box-shadow: 0 4px 14px #102a4314; }
.actions { flex-wrap: wrap; }
.actions span { margin-right: auto; color: #40566d; }
.primary { color: white; background: #00768d; border-color: #00768d; }
.primary:hover:not(:disabled) { background: #045e70; }
.problem { padding: .85rem; line-height: 1.55; overflow-wrap: anywhere; max-height: 40vh; overflow: auto; }
.problem button { display: block; margin-top: .5rem; }
.problem + .actions { margin-top: .75rem; }
@media(max-width: 620px) {
  li, li label { gap: .3rem; }
  .news { grid-template-columns: auto minmax(0, 1fr) auto; gap: .3rem .45rem; }
  .news select { width: fit-content; }
  .news input[type=text] { grid-row: 2; grid-column: 2 / -1; }
  .news .delete { grid-row: 1; grid-column: 3; }
  .actions { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem; }
  .actions button { padding: .55rem .25rem; font-size: .83rem; }
  .actions button:first-of-type { justify-self: end; padding: .35rem .65rem; }
  fieldset, footer { padding: .75rem; }
}
</style>
