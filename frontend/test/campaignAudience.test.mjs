import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const currentFile = fileURLToPath(import.meta.url);
const frontendRoot = path.resolve(path.dirname(currentFile), '..');

const read = (relativePath) => fs.readFileSync(
  path.join(frontendRoot, relativePath),
  'utf8',
);

test('campaign audience requests use bounded server pagination and search', () => {
  const general = read('src/components/GeneralCampaign.jsx');
  const birthday = read('src/components/BirthdayCampaign.jsx');
  const hook = read('src/hooks/useCampaignAudience.js');

  assert.match(general, /page: String\(page\)/);
  assert.match(general, /per_page: String\(perPage\)/);
  assert.match(general, /params\.set\('search'/);
  assert.match(birthday, /page: String\(page\)/);
  assert.match(birthday, /per_page: String\(perPage\)/);
  assert.match(birthday, /params\.set\('search'/);
  assert.match(hook, /350/);
  assert.match(hook, /AbortController/);
});

test('select-all consent is represented as a server audience, not current-page ids', () => {
  const queue = read('src/utils/campaignQueue.js');
  const hook = read('src/hooks/useCampaignAudience.js');

  assert.match(queue, /selection_mode: selectionMode/);
  assert.match(queue, /selection_search: selectionSearch/);
  assert.match(queue, /excluded_customer_ids: selectionMode === 'all_consented'/);
  assert.match(queue, /\? excludedCustomerIds/);
  assert.match(queue, /selectionMode === 'explicit'/);
  assert.match(hook, /selectionMode: selectAllConsented \? 'all_consented'/);
  assert.match(queue, /audience\.consented_count/);
});

test('large pages render through a virtual window rather than every row', () => {
  const list = read('src/components/CampaignCustomerList.jsx');

  assert.match(list, /visibleCustomers = customers\.slice\(range\.start, range\.end\)/);
  assert.match(list, /OVERSCAN_ROWS = 3/);
  assert.match(list, /VIEWPORT_HEIGHT = 400/);
  assert.doesNotMatch(list, /customers\.map\(/);
});

test('general and birthday campaign payloads preserve backend audience selection', () => {
  const general = read('src/components/GeneralCampaign.jsx');
  const birthday = read('src/components/BirthdayCampaign.jsx');

  for (const source of [general, birthday]) {
    assert.match(source, /selectionMode,/);
    assert.match(source, /excludedCustomerIds,/);
    assert.match(source, /selectionSearch: debouncedSearch/);
  }
  assert.match(birthday, /birthdayMonth: selectedMonth/);
});
