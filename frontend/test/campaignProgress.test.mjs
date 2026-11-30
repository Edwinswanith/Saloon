import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const sourceUrl = new URL('../src/utils/campaignProgress.js', import.meta.url);
const source = await readFile(sourceUrl, 'utf8');
const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const {
  CAMPAIGN_SETTLEMENT_WINDOW_MS,
  getCampaignDeliveryState,
  hasSettlementWindowExpired,
  shouldContinueSettlementPolling,
} = await import(moduleUrl);

const progress = overrides => ({
  status: 'completed',
  eligible_count: 2,
  queued_count: 0,
  processing_count: 0,
  accepted_count: 2,
  sent_count: 0,
  delivered_count: 0,
  read_count: 0,
  failed_count: 0,
  unknown_count: 0,
  ...overrides,
});

test('accepted recipients remain under settlement polling', () => {
  const state = getCampaignDeliveryState(progress());
  assert.equal(state.phase, 'waiting_for_delivery');
  assert.equal(state.label, 'Waiting for delivery updates');
  assert.equal(state.unresolved, 2);
  assert.equal(shouldContinueSettlementPolling(state), true);
});

test('later delivered and failed webhooks become completed with issues', () => {
  const state = getCampaignDeliveryState(progress({
    delivered_count: 1,
    failed_count: 1,
  }));
  assert.equal(state.phase, 'completed_with_issues');
  assert.equal(state.label, 'Completed • 1 not delivered');
  assert.equal(state.unresolved, 0);
  assert.equal(shouldContinueSettlementPolling(state), false);
});

test('two delivered recipients become completed', () => {
  const state = getCampaignDeliveryState(progress({ delivered_count: 2 }));
  assert.equal(state.phase, 'completed');
  assert.equal(state.label, 'Completed');
});

test('one read and one delivered recipient become completed', () => {
  const state = getCampaignDeliveryState(progress({
    delivered_count: 2,
    read_count: 1,
  }));
  assert.equal(state.phase, 'completed');
});

test('unresolved recipients become pending after the settlement timeout', () => {
  const state = getCampaignDeliveryState(progress(), { settlementTimedOut: true });
  assert.equal(state.phase, 'delivery_updates_pending');
  assert.equal(state.label, 'Delivery updates pending');
  assert.equal(shouldContinueSettlementPolling(state), false);
});

test('settlement timeout is bounded', () => {
  const startedAt = 1000;
  assert.equal(
    hasSettlementWindowExpired(
      startedAt,
      startedAt + CAMPAIGN_SETTLEMENT_WINDOW_MS - 1,
    ),
    false,
  );
  assert.equal(
    hasSettlementWindowExpired(
      startedAt,
      startedAt + CAMPAIGN_SETTLEMENT_WINDOW_MS,
    ),
    true,
  );
});

test('queued or processing recipients remain in sending state', () => {
  assert.equal(
    getCampaignDeliveryState(progress({ queued_count: 1, accepted_count: 1 })).phase,
    'sending',
  );
  assert.equal(
    getCampaignDeliveryState(progress({ processing_count: 1, accepted_count: 1 })).phase,
    'sending',
  );
});
