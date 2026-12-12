<template>
  <section class="workspace-page wide">
    <header class="workspace-header">
      <h1>Market Status</h1>
      <base-button
        v-if="isAdmin"
        type="button"
        class="refresh-button"
        :disabled="isLoading || isRefreshing"
        @click="refreshIndex"
      >
        {{ isRefreshing ? 'Refreshing…' : 'Refresh Fear & Greed' }}
      </base-button>
    </header>

    <p v-if="refreshError" class="workspace-error" role="alert">{{ refreshError }}</p>
    <p v-if="isLoading" class="workspace-muted" role="status">Loading market history…</p>
    <p v-else-if="loadError" class="workspace-error" role="alert">{{ loadError }}</p>
    <template v-else>
      <div class="range-controls" role="group" aria-label="Chart date range">
        <button
          v-for="range in dateRanges"
          :key="range.value"
          type="button"
          :aria-pressed="selectedDateRange === range.value"
          @click="selectedDateRange = range.value"
        >
          {{ range.label }}
        </button>
      </div>
      <div class="chart-grid">
        <dashboard-item v-for="chart in charts" :key="chart.key" :title="chart.title">
          <history-line-chart :option="chart.option" empty-message="No data in this range." />
        </dashboard-item>
      </div>
    </template>
  </section>
</template>

<script>
import DashboardItem from '../components/portfolio/DashboardItem.vue'
import HistoryLineChart from '../components/option-history/OptionHistoryLineChart.vue'
import { getMarketStatus, refreshFearGreedIndex } from '../api/MarketStatusService.js'

const DATE_RANGES = [
  { value: '1m', label: '1 Month' },
  { value: 'ytd', label: 'YTD' },
  { value: '1y', label: '1 Year' },
  { value: 'all', label: 'All' }
];

const SERIES = [
  { key: 'spx', title: 'S&P 500 (^SPX)' },
  { key: 'fearGreed', title: 'CNN Fear & Greed Index', valueKey: 'value', yAxis: { min: 0, max: 100 } },
  { key: 'dollarIndex', title: 'U.S. Dollar Index (DX-Y.NYB)' },
  { key: 'vix', title: 'VIX Index (^VIX)' },
  { key: 'treasuryYield', title: '10-Year Treasury Yield (^TNX)', unit: '%' }
];

function rangeStart(latestDate, range) {
  if (!latestDate || range === 'all') return '';
  if (range === 'ytd') return `${latestDate.slice(0, 4)}-01-01`;

  const [year, month, day] = latestDate.split('-').map(Number);
  const monthIndex = month - 1 - (range === '1m' ? 1 : 12);
  const lastDay = new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, monthIndex, Math.min(day, lastDay))).toISOString().slice(0, 10);
}

function buildLineOption(rows, { valueKey = 'close', yAxis = { scale: true }, unit = '' }) {
  if (!rows.length) return null;

  const axisLabel = { color: '#627d98', fontSize: 10, hideOverlap: true };
  return {
    textStyle: { color: '#52606d', fontSize: 11 },
    tooltip: { trigger: 'axis', valueFormatter: (value) => `${Number(value).toFixed(2)}${unit}` },
    grid: { left: '8%', right: '4%', top: '14%', bottom: '10%', containLabel: true },
    xAxis: { type: 'category', data: rows.map((row) => row.date), axisLabel },
    yAxis: {
      type: 'value',
      axisLabel: unit ? { ...axisLabel, formatter: `{value}${unit}` } : axisLabel,
      ...yAxis
    },
    series: [{
      name: 'Close',
      type: 'line',
      smooth: true,
      showSymbol: rows.length === 1,
      data: rows.map((row) => row[valueKey])
    }]
  };
}

export default {
  name: 'MarketStatusPage',
  components: { DashboardItem, HistoryLineChart },
  data() {
    return {
      history: {},
      dateRanges: DATE_RANGES,
      selectedDateRange: '1m',
      isLoading: true,
      isRefreshing: false,
      loadError: '',
      refreshError: ''
    };
  },
  computed: {
    isAdmin() {
      return this.$store.getters['user/isAdmin'];
    },
    charts() {
      const latestDate = SERIES.reduce((latest, { key }) => {
        const date = this.history[key]?.at(-1)?.date;
        return date && date > latest ? date : latest;
      }, '');
      const start = rangeStart(latestDate, this.selectedDateRange);

      return SERIES.map((series) => {
        const rows = this.history[series.key] || [];
        const points = start ? rows.filter((row) => row.date >= start) : rows;
        return { key: series.key, title: series.title, option: buildLineOption(points, series) };
      });
    }
  },
  mounted() {
    this.loadHistory();
  },
  methods: {
    async loadHistory() {
      this.loadError = '';
      try {
        this.history = await getMarketStatus();
      } catch (error) {
        this.loadError = 'Failed to load market history.';
      } finally {
        this.isLoading = false;
      }
    },
    async refreshIndex() {
      this.isRefreshing = true;
      this.refreshError = '';
      try {
        await refreshFearGreedIndex();
        await this.loadHistory();
      } catch (error) {
        this.refreshError = 'Failed to refresh the Fear & Greed Index.';
      } finally {
        this.isRefreshing = false;
      }
    }
  }
}
</script>

<style scoped>
.range-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin-bottom: 0.75rem;
}

.range-controls button {
  padding: 0.42rem 0.65rem;
  border: 1px solid #d9e2ec;
  border-radius: 4px;
  background: #fff;
  color: #486581;
  font: inherit;
  font-size: 0.8rem;
  cursor: pointer;
}

.range-controls button:hover,
.range-controls button[aria-pressed='true'] {
  border-color: #9ac5f3;
  background: #e5f3ff;
  color: #0f4c81;
}

.range-controls button:focus-visible {
  outline: 2px solid #2f80ed;
  outline-offset: 2px;
}

.chart-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 0.75rem;
}

.refresh-button:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}
</style>
