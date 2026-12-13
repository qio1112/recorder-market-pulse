export async function readChatEvents(stream, onEvent) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      const lines = pending.split('\n');
      pending = done ? '' : lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.type === 'done' && event.reply) return event;
        if (event.type === 'error') throw new Error(event.message);
        onEvent(event);
      }
      if (done) throw new Error('Stream interrupted');
    }
  } finally {
    reader.releaseLock();
  }
}
