<template>
  <section class="preferences">
    <header>
      <h2>LLM model settings</h2>
      <router-link to="/tools/admin/llm-usage">Usage and cost →</router-link>
    </header>
    <p v-if="loading">Checking models…</p>
    <form v-else-if="settings" @submit.prevent="save">
      <div class="choices heading"><span>Service</span><span>Primary model</span><span>Fallback</span></div>
      <div class="choices" v-for="(route, key) in settings" :key="key">
        <strong>{{ serviceNames[key] }}</strong>
        <label>
          <span>Primary model</span>
          <select v-model="route.primary" :disabled="saving" :aria-label="serviceNames[key] + ' primary model'"
                  @change="changed(route)">
            <option v-if="key === 'health'" value="all">All configured models</option>
            <option v-for="m in models" :key="m.id" :value="m.id">{{ label(m) }}</option>
          </select>
        </label>
        <small v-if="key === 'health'">Checks each selected model directly.</small>
        <label v-else>
          <span>Fallback</span>
          <select v-model="route.fallback" :disabled="saving" :aria-label="serviceNames[key] + ' fallback'" @change="changed(route)">
            <option value="auto">{{ autoLabel(route.primary) }}</option>
            <option value="none">Off</option>
            <option v-for="m in models" :key="m.id" :value="m.id" :disabled="route.primary === m.id">{{ label(m) }}</option>
          </select>
        </label>
      </div>
      <footer>
        <p>For local-only processing, select a local model and turn fallback off. Choose chat models in LLM Chat.</p>
        <base-button type="submit" :disabled="saving">{{ saving ? 'Saving…' : 'Save settings' }}</base-button>
      </footer>
    </form>
    <p v-if="message" :class="{error}" role="status">{{ message }}
      <button v-if="!settings" @click="load">Retry</button>
    </p>
  </section>
</template>
<script>
import { getModels, getModelSettings, saveModelSettings, modelLabel, serviceNames } from '../api/LlmService'
export default {
  data: () => ({ models: [], serviceNames, settings: null, message: '', error: false, loading: true, saving: false }),
  mounted() { this.load(); },
  methods: {
    label(m) {
      return modelLabel(m) + (m.available ? '' : m.local ? ' (offline)' : ' (no API key)');
    },
    autoLabel(primary) {
      if (primary === 'local') return 'Auto · Luna → Backup local';
      return primary === 'localBackup' ? 'Auto · Primary local' : 'Auto · Primary local → Backup local';
    },
    changed(route) {
      if (route.primary === route.fallback) route.fallback = 'none';
      this.message = '';
    },
    async load() {
      this.loading = true;
      this.message = '';
      try {
        const [models, settings] = await Promise.all([getModels(), getModelSettings()]);
        this.models = models;
        this.settings = settings;
      } catch {
        this.error = true;
        this.message = 'Could not load model settings.';
      } finally { this.loading = false; }
    },
    async save() {
      if (this.saving) return;
      this.saving = true;
      try {
        this.settings = await saveModelSettings(this.settings);
        this.message = 'Saved. New runs will use these settings.';
        this.error = false;
      } catch {
        this.message = 'Could not save settings. Check the model choices and retry.';
        this.error = true;
      } finally { this.saving = false; }
    }
  }
}
</script>
<style scoped>
.preferences { font-size: .87rem; }
header,footer { display:flex; gap:.8rem; align-items:center; justify-content:space-between; flex-wrap:wrap; }
header { margin-bottom:.75rem; }
h2 { font-size:1.05rem; margin:0; }
a { color:#006a80; text-decoration:none; font-weight:700; }
.choices { display:grid; grid-template-columns: 1fr 1.45fr 1.45fr; gap:.65rem; align-items:center; padding:.46rem .35rem; border-bottom:1px solid #e5e8ed; }
.heading { font-size:.76rem; color:#52606d; text-transform:uppercase; font-weight:700; }
label { min-width:0; }
label span { display:none; }
select { width:100%; padding:.42rem; border:1px solid #bcccdc; background:white; color:#102a43; border-radius:4px; }
footer { margin-top:.75rem; }
footer p { color:#52606d; font-size:.8rem; }
p { color:#007265; margin:.5rem 0 0; }
.error { color:#ac2b33; }
@media(max-width:740px){
  .choices { grid-template-columns:1fr; }
  label span { display:block; font-size:.78rem; margin-bottom:.25rem; }
  .heading { display:none; }
}
</style>
