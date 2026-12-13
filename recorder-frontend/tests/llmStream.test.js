import assert from 'node:assert/strict';
import test from 'node:test';
import { readChatEvents } from '../src/utils/llmStream.js';

function stream(text) {
  return new ReadableStream({
    start(controller) {
      for (const b of new TextEncoder().encode(text)) controller.enqueue(new Uint8Array([b]));
      controller.close();
    }
  });
}

test('handles split UTF-8, keepalives and a corrected final answer', async () => {
  const events = [];
  const input = [
    {type:'delta', text:'東京'}, {type:'reset'}, {type:'tool',name:'search_records'},
    {type:'buffered'}, {type:'done',reply:'Cited answer', model:'local'}
  ];
  const result = await readChatEvents(stream(input.map(e=>JSON.stringify(e)).join('\n\n')), e=>events.push(e));
  assert.deepEqual(events,input.slice(0,-1));
  assert.deepEqual(result,input.at(-1));
});

test('rejects interrupted or failed streams', async () => {
  await assert.rejects(readChatEvents(stream('{"type":"delta","text":"a"}'),()=>{}),/interrupted/);
  await assert.rejects(readChatEvents(stream('{"type":"error","message":"failed"}')),/failed/);
});
