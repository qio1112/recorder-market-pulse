import http from './http'

export async function getMarketStatus() {
  const response = await http.get('/market-status');
  return response.data;
}

export async function refreshFearGreedIndex() {
  const response = await http.post('/market-status/fear-greed/refresh', null, { timeout: 35000 });
  return response.data;
}
