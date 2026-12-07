import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

import {
  getNotificationPollDelay,
  isNotificationAuthFailure,
  NOTIFICATION_MAX_BACKOFF_MS,
  NOTIFICATION_POLL_INTERVAL_MS,
} from '../src/utils/notificationPolling.js';

const readSource = (relativePath) => readFile(new URL(relativePath, import.meta.url), 'utf8');

test('notification polling uses bounded exponential backoff', () => {
  assert.equal(getNotificationPollDelay(0), NOTIFICATION_POLL_INTERVAL_MS);
  assert.equal(getNotificationPollDelay(1), 120000);
  assert.equal(getNotificationPollDelay(2), 240000);
  assert.equal(getNotificationPollDelay(3), NOTIFICATION_MAX_BACKOFF_MS);
  assert.equal(getNotificationPollDelay(20), NOTIFICATION_MAX_BACKOFF_MS);
});

test('notification polling recognizes authentication failures', () => {
  assert.equal(isNotificationAuthFailure(401), true);
  assert.equal(isNotificationAuthFailure(403), true);
  assert.equal(isNotificationAuthFailure(429), false);
  assert.equal(isNotificationAuthFailure(500), false);
});

test('notification polling stops on auth failure and pauses in hidden tabs', async () => {
  const source = await readSource('../src/components/GlobalHeader.jsx');
  assert.doesNotMatch(source, /setInterval\(/);
  assert.match(source, /notificationPollingStoppedRef\.current = true/);
  assert.match(source, /result === 'auth-blocked'/);
  assert.match(source, /document\.visibilityState !== 'visible'/);
  assert.match(source, /addEventListener\('visibilitychange'/);
});

test('high-traffic pages do not register duplicate branch fetch listeners', async () => {
  for (const path of [
    '../src/components/CustomerList.jsx',
    '../src/components/QuickSale.jsx',
    '../src/components/Appointment.jsx',
  ]) {
    const source = await readSource(path);
    assert.doesNotMatch(source, /addEventListener\(['"]branchChanged['"]/);
  }
});

test('customer search waits for its debounced value', async () => {
  const source = await readSource('../src/components/CustomerList.jsx');
  assert.match(source, /setTimeout\(\(\) =>[\s\S]*setDebouncedSearchQuery\(searchQuery\.trim\(\)\)[\s\S]*350/);
  assert.match(source, /params\.append\('search', debouncedSearchQuery\)/);
});

test('Vercel serves hashed assets with immutable caching', async () => {
  const config = JSON.parse(await readSource('../../vercel.json'));
  const assetHeaders = config.headers?.find((entry) => entry.source === '/assets/(.*)');
  assert.ok(assetHeaders);
  assert.ok(assetHeaders.headers.some((header) => (
    header.key === 'Cache-Control'
    && header.value === 'public, max-age=31536000, immutable'
  )));
});
