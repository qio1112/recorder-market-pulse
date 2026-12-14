<template>
  <div class="formatted-text" v-html="rendered"></div>
</template>

<script>
import { renderFormattedText } from '../../utils/formattedText.js'

export default {
  name: 'FormattedText',
  props: {
    text: { type: String, default: '' },
    recordIds: { type: Array, default: () => [] },
    sourceTags: Boolean,
    preview: Boolean
  },
  computed: {
    rendered() {
      return renderFormattedText(this.text, this.preview, this.recordIds, this.sourceTags);
    }
  }
}
</script>

<style scoped>
.formatted-text {
  min-width: 0;
  max-width: 100%;
  color: #243b53;
  font-size: .88rem;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.formatted-text :deep(:is(p, ul, ol, blockquote, pre, .table-scroll)) {
  margin: .65em 0;
}

.formatted-text :deep(:is(h1, h2, h3, h4, h5, h6)) {
  margin: 1.1em 0 .35em;
  font-size: 1.06em;
  line-height: 1.35;
  color: #102a43;
}

.formatted-text :deep(h1) { font-size: 1.4em; }
.formatted-text :deep(h2) { font-size: 1.22em; }
.formatted-text :deep(:is(ul, ol)) { padding-left: 1.65em; }
.formatted-text :deep(li + li) { margin-top: .2em; }
.formatted-text :deep(li > :is(ul, ol)) { margin: .25em 0; }
.formatted-text :deep(li::marker) { color: #486581; }
.formatted-text :deep(blockquote) {
  border-left: 3px solid #9abace;
  padding: .25em .85em;
  color: #40566d;
}

.formatted-text :deep(hr) {
  margin: 1em 0;
  border: 0;
  border-top: 1px solid #c6d5e2;
}

.formatted-text :deep(a) {
  color: #125ca0;
  text-decoration: underline;
  text-underline-offset: .15em;
}

.formatted-text :deep(a:hover),
.formatted-text :deep(a:focus-visible) { color: #083d70; }

.formatted-text :deep(a.source-tag) {
  display: inline-block;
  vertical-align: baseline;
  max-width: 100%;
  margin-inline: .12em;
  padding: .1em .55em;
  border: 1px solid #bee1df;
  border-radius: 1em;
  background: #edf9f8;
  color: #075e65;
  font-size: .85em;
  font-weight: 600;
  line-height: 1.4;
  text-decoration: none;
  overflow-wrap: anywhere;
}
.formatted-text :deep(a.source-tag)::after { content: ' ↗'; }
.formatted-text :deep(a.source-tag:hover),
.formatted-text :deep(a.source-tag:focus-visible) {
  border-color: #509c9b;
  background: #d9f2f0;
  color: #064950;
}

.formatted-text :deep(code) {
  padding: .08em .28em;
  border-radius: 3px;
  background: #e7eef5;
  color: #193d56;
  font: .92em/1.5 ui-monospace, Menlo, Consolas, monospace;
}

.formatted-text :deep(pre) {
  overflow-x: auto;
  padding: .8em 1em;
  border-radius: 5px;
  background: #162d41;
  color: #edf5fc;
  tab-size: 4;
}

.formatted-text :deep(pre code) {
  padding: 0;
  background: none;
  color: inherit;
}

.formatted-text :deep(.table-scroll) {
  overflow-x: auto;
  border: 1px solid #cbd9e5;
  border-radius: 5px;
}

.formatted-text :deep(table) {
  width: max-content;
  min-width: 100%;
  border-collapse: collapse;
  overflow-wrap: normal;
  font-size: .96em;
  font-variant-numeric: tabular-nums;
  text-align: left;
  background: #fff;
}

.formatted-text :deep(:is(th, td)) {
  min-width: 5em;
  max-width: 23em;
  overflow-wrap: break-word;
  padding: .48em .7em;
  border-bottom: 1px solid #dce5ed;
  vertical-align: top;
  line-height: 1.4;
}

.formatted-text :deep(th) { color: #163e5a; background: #e7f0f7; }
.formatted-text :deep(tbody tr:nth-child(even)) { background: #f6f9fc; }
.formatted-text :deep(tbody tr:last-child td) { border-bottom: 0; }
.formatted-text > :deep(:first-child) { margin-top: 0; }
.formatted-text > :deep(:last-child) { margin-bottom: 0; }
</style>
