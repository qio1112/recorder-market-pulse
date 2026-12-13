<template>
  <section class="symbol-page" :class="{wide: lists.length > 1}">
    <router-link to="/tools/admin">← Admin Tools</router-link>
    <h1>{{ labels[jobType] || 'Review symbols' }}</h1>
    <p v-if="loading" role="status">Loading symbols…</p>
    <template v-else-if="lists.length">
      <p>Check symbols for this run. Save and Run permanently applies additions and deletions to the shared files.</p>
      <div class="lists">
        <fieldset v-for="list in lists" :key="list.key" :disabled="saving">
          <header>
            <div>
              <h2>{{ names[list.key] }}</h2>
              <code>{{ list.filename }}</code>
            </div>
            <span class="count">{{ list.selected.length }} / {{ list.symbols.length }} selected</span>
          </header>
          <form @submit.prevent="add(list)">
            <input v-model="list.input" :aria-label="'New symbol for ' + names[list.key]"
                   placeholder="Enter symbol" maxlength="31" autocomplete="off"
                   @input="list.error = ''">
            <button type="submit" :disabled="!list.input.trim()">Add symbol</button>
          </form>
          <p v-if="list.error" class="invalid" role="alert">{{ list.error }}</p>
          <div class="list-heading">
            <label>
              <input type="checkbox" :checked="list.symbols.length > 0 && list.selected.length === list.symbols.length"
                     :indeterminate="list.selected.length > 0 && list.selected.length < list.symbols.length"
                     :disabled="!list.symbols.length"
                     @change="list.selected = $event.target.checked ? [...list.symbols] : []">
              Select all
            </label>
            <span>This run</span>
          </div>
          <ul>
            <li v-for="symbol in list.symbols" :key="symbol">
              <label><input v-model="list.selected" type="checkbox" :value="symbol">
                {{ symbol }} <small v-if="!list.original.includes(symbol)">New</small>
              </label>
              <button class="delete" :aria-label="'Delete ' + symbol + ' from ' + list.filename"
                      @click="remove(list, symbol)">Delete</button>
            </li>
          </ul>
          <p v-if="!list.symbols.length">No symbols in this list.</p>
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
        <button :disabled="saving" @click="reset">Reset</button>
        <button class="primary" :disabled="saving || conflict || !total || pendingInput" @click="save">
          {{ saving ? 'Saving…' : 'Save and Run' }}
        </button>
      </div>
    </footer>
  </section>
</template>

<script>
import { getJobSymbols, saveSymbolsAndRun } from '../api/AdminToolsService.js'
import { JOB_TYPE_LABELS } from '../utils/adminJobs.js'

export default {
  name: 'AdminJobSymbolsPage',
  props: { id: { type: String, required: true } },
  data() {
    return {
      labels: JOB_TYPE_LABELS, names: { stock: 'Stocks', option: 'Options', news: 'Market news' },
      jobType: '', files: {}, lists: [], loading: true, saving: false, error: '', conflict: false
    };
  },
  computed: {
    total() { return this.lists.reduce((n, list) => n + list.selected.length, 0); },
    pendingInput() { return this.lists.some(list => list.input.trim()); },
    hint() {
      if (this.pendingInput) return 'Add or clear the typed symbol first.';
      return this.total ? this.total + ' selected for this run' : 'Select at least one symbol.';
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
    reset() {
      if (!this.conflict) this.error = '';
      this.lists = Object.entries(this.files).map(([key, file]) => ({
        key, filename: file.filename, version: file.version, original: file.symbols,
        symbols: [...file.symbols], selected: [...file.symbols], input: '', error: ''
      }));
    },
    removed(list) { return list.original.filter(symbol => !list.symbols.includes(symbol)); },
    add(list) {
      const symbol = list.input.trim().toUpperCase();
      if (!/^\^?[A-Z0-9][A-Z0-9.=^-]{0,29}$/.test(symbol)) {
        list.error = 'Enter one valid ticker, such as AAPL, BRK-B or ^SPX.';
      } else if (list.symbols.includes(symbol)) {
        list.error = symbol + ' is already in this list.';
      } else {
        list.symbols.push(symbol);
        list.selected.push(symbol);
        list.input = list.error = '';
      }
    },
    remove(list, symbol) {
      list.symbols = list.symbols.filter(item => item !== symbol);
      list.selected = list.selected.filter(item => item !== symbol);
      list.error = '';
    },
    async save() {
      if (this.saving || this.conflict || !this.total || this.pendingInput) return;
      this.saving = true;
      this.error = '';
      try {
        const edits = Object.fromEntries(this.lists.map(({key, version, original, symbols, selected}) =>
          [key, { version, original, symbols, selected: symbols.filter(symbol => selected.includes(symbol)) }]));
        const result = await saveSymbolsAndRun(this.id, edits);
        if (result.status === 'SKIPPED') {
          this.error = 'A run is already active. No changes were saved.';
          return;
        }
        await this.$router.replace({ path: '/tools/admin', query: { execution: result.id, jobType: this.jobType } });
      } catch (err) {
        this.conflict = err.response?.status === 409;
        const detail = err.response?.data?.detail;
        this.error = typeof detail === 'string' ? detail : 'Could not confirm the save. Check job history and reload before retrying.';
      } finally {
        this.saving = false;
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
input:not([type]), input[type=text], button { border: 1px solid #bcccdc; border-radius: 5px; padding: .55rem .75rem; font: inherit; }
form input { flex: 1; min-width: 0; text-transform: uppercase; }
input::placeholder { text-transform: none; }
input[type=checkbox] { accent-color: #00768d; height: 1rem; width: 1rem; margin: 0; }
button { background: #f8fafc; color: #164962; cursor: pointer; font-weight: 600; }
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
.pending { margin: .9rem 0 0; }
footer { position: sticky; bottom: .6rem; margin-top: 1rem; box-shadow: 0 4px 14px #102a4314; }
.actions { flex-wrap: wrap; }
.actions span { margin-right: auto; color: #40566d; }
.primary { color: white; background: #00768d; border-color: #00768d; }
.primary:hover:not(:disabled) { background: #045e70; }
.problem { padding: .85rem; line-height: 1.55; overflow-wrap: anywhere; max-height: 40vh; overflow: auto; }
.problem button { display: block; margin-top: .5rem; }
.problem + .actions { margin-top: .75rem; }
@media(max-width: 540px) {
  .actions span { width: 100%; }
  .actions { justify-content: flex-end; }
  fieldset, footer { padding: .75rem; }
}
</style>
