import { apiGet, apiPost, apiPostForm } from './api';

export const CAMPAIGN_TEMPLATE_LANGUAGE = 'en_US';
export const CAMPAIGN_TEMPLATE_NAMES = Object.freeze({
  general: 'priyanka_promotional_offer',
  birthday: 'priyanka_birthday_offer',
});
export const MAX_CAMPAIGN_IMAGE_BYTES = 3 * 1024 * 1024;
export const CAMPAIGN_CUSTOMER_PAGE_SIZE = 100;

export const normalizeCampaignPhone = (value) => {
  const raw = String(value || '').trim();
  if (!raw || !/^[+0-9 ().-]+$/.test(raw)) return '';

  let digits = raw.replace(/\D/g, '');
  if (digits.length === 11 && digits.startsWith('0')) digits = digits.slice(1);
  if (digits.length === 10 && /^[6-9]/.test(digits)) digits = `91${digits}`;
  return /^91[6-9][0-9]{9}$/.test(digits) ? digits : '';
};

export const analyzeCampaignSelection = (customers, selectedCustomers) => {
  const selected = customers.filter(customer => selectedCustomers.has(customer.id));
  let consented = 0;
  let eligible = 0;
  let excludedNoConsent = 0;
  let excludedInvalidPhone = 0;

  selected.forEach(customer => {
    if (customer.whatsapp_consent !== true) {
      excludedNoConsent += 1;
      return;
    }
    consented += 1;
    if (normalizeCampaignPhone(customer.mobile)) eligible += 1;
    else excludedInvalidPhone += 1;
  });

  return {
    selected: selected.length,
    consented,
    eligible,
    excludedNoConsent,
    excludedInvalidPhone,
    excluded: excludedNoConsent + excludedInvalidPhone,
  };
};

export const summarizeCampaignSelection = ({
  audience,
  selectAllConsented,
  selectedCustomers,
  excludedCustomers,
}) => {
  if (!selectAllConsented) {
    return analyzeCampaignSelection(
      Array.from(selectedCustomers.values()),
      new Set(selectedCustomers.keys()),
    );
  }

  let excludedEligible = 0;
  let excludedInvalidPhone = 0;
  excludedCustomers.forEach(customer => {
    if (normalizeCampaignPhone(customer.mobile)) excludedEligible += 1;
    else excludedInvalidPhone += 1;
  });

  const consented = Math.max(
    0,
    Number(audience.consented_count || 0) - excludedCustomers.size,
  );
  const eligible = Math.max(
    0,
    Number(audience.eligible_count || 0) - excludedEligible,
  );
  const invalidPhone = Math.max(
    0,
    Number(audience.invalid_phone_count || 0) - excludedInvalidPhone,
  );
  return {
    selected: consented,
    consented,
    eligible,
    excludedNoConsent: 0,
    excludedInvalidPhone: invalidPhone,
    excluded: invalidPhone,
  };
};

const readJson = async (response) => {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || 'Campaign request failed.');
  return data;
};

export const uploadCampaignImage = async (file) => {
  const formData = new FormData();
  formData.append('file', file, file.name);
  const response = await apiPostForm('/api/campaigns/media', formData);
  const data = await readJson(response);
  if (!data.media?.id) throw new Error('The uploaded image could not be identified.');
  return data.media.id;
};

export const createQueuedCampaign = async ({
  name,
  messageText,
  filterType,
  customerIds,
  campaignType,
  mediaAssetId,
  selectionMode = 'explicit',
  selectionSearch = '',
  excludedCustomerIds = [],
  birthdayMonth = null,
}) => {
  if (!globalThis.crypto?.randomUUID) {
    throw new Error('This browser cannot create a secure campaign request ID.');
  }
  const templateName = CAMPAIGN_TEMPLATE_NAMES[campaignType];
  if (!templateName) {
    throw new Error('This campaign type is not supported.');
  }
  const requestId = globalThis.crypto.randomUUID();
  const response = await apiPost('/api/campaigns/send', {
    name,
    message_text: messageText,
    filter_type: filterType,
    customer_ids: selectionMode === 'explicit' ? customerIds : [],
    selection_mode: selectionMode,
    selection_search: selectionSearch,
    excluded_customer_ids: selectionMode === 'all_consented'
      ? excludedCustomerIds
      : [],
    birthday_month: birthdayMonth,
    campaign_type: campaignType,
    delivery_method: 'api',
    request_id: requestId,
    template_name: templateName,
    language: CAMPAIGN_TEMPLATE_LANGUAGE,
    media_asset_id: mediaAssetId,
  }, {
    headers: { 'Idempotency-Key': requestId },
  });
  const data = await readJson(response);
  if (response.status !== 202 && !data.duplicate) {
    throw new Error('The campaign was not accepted into the queue.');
  }
  return data;
};

export const getCampaignProgress = async (campaignId, options = {}) => {
  const response = await apiGet(`/api/campaigns/${campaignId}`, options);
  return readJson(response);
};

export const getCampaignRecipientIssues = async (campaignId, options = {}) => {
  const response = await apiGet(`/api/campaigns/${campaignId}/recipient-issues`, options);
  return readJson(response);
};

export const processQueuedCampaignBatch = async (campaignId, options = {}) => {
  const response = await apiPost('/api/campaigns/process-queue', {
    campaign_id: campaignId,
  }, options);
  return readJson(response);
};
