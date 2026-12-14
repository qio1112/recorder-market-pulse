<template>
  <section class="workspace-page usage">
    <router-link to="/tools/admin">← Admin Tools</router-link>
    <header class="workspace-header">
      <div><h1>LLM usage and cost</h1>
        <p v-if="report">{{ report.start }} – {{ report.end }} · {{ report.timezone }}</p>
      </div>
      <div class="filters">
        <select aria-label="Reporting period" v-model="period" @change="load" :disabled="loading">
          <option value="1">Today</option><option value="7">Last 7 days</option>
          <option value="30">Last 30 days</option><option value="month">This month</option>
        </select>
        <base-button :disabled="loading" @click="load">Refresh</base-button>
      </div>
    </header>
    <p v-if="loading" role="status">Loading usage…</p>
    <p v-else-if="error" role="alert">Could not load usage. Please retry.</p>
    <template v-else-if="report">
      <div class="cards">
        <article v-for="(value, title) in metrics" :key="title" class="workspace-panel">
          <span>{{ title }}</span><strong>{{ value }}</strong>
        </article>
      </div>
      <p v-if="period === 'month' && budget != null" class="workspace-panel">
        OpenAI news this month · {{ money(news.cost) }} spent of {{ money(budget) }}
        <span v-if="news.reserved"> · {{ money(news.reserved) }} reserved for pending or unconfirmed calls</span>
        · {{ money(Math.max(0, budget - news.cost - news.reserved)) }} available
      </p>
      <p v-if="!report.rows.length" class="workspace-panel">No model calls recorded for this period.</p>
      <section v-for="table in tables" :key="table.title" class="workspace-panel">
        <h2>{{ table.title }}</h2>
        <div class="scroll">
          <table>
            <thead><tr><th>{{ table.key }}</th><th v-if="table.byModel">Requested → Used</th>
              <th>Calls</th><th>Input</th><th>Cached</th><th>Output</th><th>Avg. time</th>
              <th>Fallbacks</th><th>Errors</th><th>Stopped</th><th>Searches</th><th>Search fees</th><th>Tokens USD</th><th>Est. USD</th>
            </tr></thead>
            <tbody>
              <tr v-for="row in table.rows" :key="row.key">
                <td>{{ row.label }}</td>
                <td v-if="table.byModel" class="model">{{ row.requested === row.model ? row.model : row.requested + ' → ' + row.model }}
                  <small>{{ row.provider }}</small>
                </td>
                <td>{{ number(row.calls) }}</td><td>{{ number(row.inputs) }}</td><td>{{ number(row.cached) }}</td>
                <td>{{ number(row.outputs) }}</td><td>{{ (row.seconds / row.calls).toFixed(1) }}s</td>
                <td>{{ row.fallbacks }}</td><td>{{ row.errors }}</td><td>{{ row.cancelled }}</td>
                <td>{{ number(row.searches) }}</td><td>{{ money(row.search_cost) }}</td>
                <td>{{ money(row.token_cost) }}</td><td>{{ money(row.cost) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <p v-if="totals.missing" class="warning">{{ totals.missing }} calls lack full token counts. Token charges for {{ totals.unpriced }} OpenAI calls are unknown.</p>
      <p class="workspace-muted">Counts include tool follow-ups, corrections and health probes. Cached tokens are part of input.
        Estimates include standard OpenAI token rates and $0.01 per OpenAI search. Local inference, SearXNG and Yahoo Finance have no API charge.</p>
    </template>
  </section>
</template>
<script>
import { getUsage, getModelSettings, serviceNames } from '../api/LlmService'
const fields = ['calls','inputs','outputs','cached','seconds','fallbacks','errors','cancelled','cost','missing','unpriced','searches','search_cost','token_cost','reserved'];
function combine(rows) {
  return Object.fromEntries(fields.map(key => [key, rows.reduce((sum, r) => sum + (r[key] ?? 0), 0)]));
}
function group(rows, byModel) {
  const groups = new Map();
  for (const row of rows) {
    const key = byModel ? JSON.stringify([row.service,row.provider,row.requested,row.model]) : row.day;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return Array.from(groups, ([key, group]) => ({
    ...group[0], ...combine(group), key,
    label: byModel ? serviceNames[group[0].service] || group[0].service : key
  }));
}
export default {
  data: () => ({period:'month', report:null, budget:null, loading:true, error:false}),
  mounted() { this.load(); },
  computed: {
    totals() { return combine(this.report.rows); },
    news() { return combine(this.report.rows.filter(r => r.service === 'stock_news' && r.provider === 'openai')); },
    metrics() {
      const r = this.totals;
      return {'Estimated cost':this.money(r.cost), 'Model calls': this.number(r.calls),
        'Search fees':this.money(r.search_cost), 'Token cost':this.money(r.token_cost),
        'Input tokens':this.number(r.inputs), 'Output tokens':this.number(r.outputs)};
    },
    tables() {
      if (!this.report.rows.length) return [];
      return [
        {title:'By service and model', key:'Service', byModel:true, rows:group(this.report.rows,true)},
        {title:'Daily totals', key:'Date', rows:group(this.report.rows,false)}
      ];
    }
  },
  methods: {
    number(n) { return n.toLocaleString(); },
    money(n) { return n > 0 && n < .0001 ? '<$0.0001' : '$' + n.toFixed(4); },
    async load() {
      this.loading = true;
      this.error = false;
      try {
        const [report, settings] = await Promise.all([
          getUsage(this.period), this.period === 'month' ? getModelSettings().catch(() => null) : null
        ]);
        this.report = report;
        this.budget = settings?.stock_news?.monthlyBudgetUsd;
      }
      catch { this.error = true; }
      finally { this.loading = false; }
    }
  }
}
</script>
<style scoped>
a { color:#006a80; text-decoration:none; }
header { margin-top:1rem; flex-wrap:wrap; }
.filters { display:flex; gap:.6rem; }
select { border:1px solid #bcccdc; padding:.45rem; background:white; border-radius:4px; }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(146px,1fr)); gap:.65rem; margin:1rem 0; }
.cards article { margin:0; color:#52667c; }
strong { display:block; font-size:1.35rem; margin-top:.4rem; color:#0c495d; }
h2 { font-size:1rem; margin:0 0 .7rem; }
.scroll { overflow:auto; }
table { width:100%; border-collapse:collapse; text-align:right; white-space:nowrap; font-size:.82rem; font-variant-numeric:tabular-nums; }
th,td { padding:.65rem .45rem; border-bottom:1px solid #e5e8ed; }
th { background:#f1f5f9; color:#40566d; }
th:first-child,td:first-child,.model { text-align:left; }
small { display:block; color:#627d98; }
.warning { color:#8c5100; }
</style>
