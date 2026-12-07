import React, { useCallback, useEffect, useState } from 'react';
import { FaCheck, FaImage, FaPaperPlane, FaSearch, FaTimes, FaUsers } from 'react-icons/fa';
import {
  MAX_CAMPAIGN_IMAGE_BYTES,
  createQueuedCampaign,
  uploadCampaignImage,
} from '../utils/campaignQueue';
import { showError, showSuccess } from '../utils/toast.jsx';
import { useAuth } from '../contexts/AuthContext';
import useCampaignAudience from '../hooks/useCampaignAudience';
import CampaignCustomerList from './CampaignCustomerList';
import CompactSelect from './shared/CompactSelect';

const FILTER_TYPE_OPTIONS = [
  { value: 'all', label: 'All Customers' },
  { value: 'top10_revenue', label: 'Top 10 by Revenue' },
  { value: 'top10_visits', label: 'Top 10 by Visits' },
  { value: 'gender_female', label: 'Female Customers' },
  { value: 'gender_male', label: 'Male Customers' },
  { value: 'inactive', label: 'Inactive (60+ days)' },
];

const buildGeneralNotes = () =>
  '[Enter the offer details, validity period, and internal campaign notes]';

const GeneralCampaign = ({ onCampaignSent }) => {
  const { currentBranch } = useAuth();
  const [campaignName, setCampaignName] = useState('');
  const [messageText, setMessageText] = useState(buildGeneralNotes);
  const [imageFile, setImageFile] = useState(null);
  const [imagePreview, setImagePreview] = useState('');
  const [filterType, setFilterType] = useState('all');
  const [sending, setSending] = useState(false);
  const [showConfirmModal, setShowConfirmModal] = useState(false);

  const buildAudienceEndpoint = useCallback(({
    page, perPage, search, includeSummary,
  }) => {
    const params = new URLSearchParams({
      filter: filterType,
      page: String(page),
      per_page: String(perPage),
      include_summary: String(includeSummary),
    });
    if (search) params.set('search', search);
    return `/api/campaigns/customers?${params.toString()}`;
  }, [filterType]);

  const branchKey = currentBranch
    ? (currentBranch.id || (currentBranch.isAll ? 'all' : 'selected'))
    : '';
  const audienceState = useCampaignAudience({
    sourceKey: branchKey ? `${branchKey}:${filterType}` : '',
    buildEndpoint: buildAudienceEndpoint,
  });
  const {
    audience,
    audienceError,
    customerSearch,
    customers,
    debouncedSearch,
    excludedCustomerIds,
    isCustomerSelected,
    loadingCustomers,
    page,
    pagination,
    resetSelection,
    selectedCustomerIds,
    selection,
    selectionMode,
    selectAllConsented,
    setCustomerSearch,
    setPage,
    toggleCustomer,
    toggleSelectAll,
  } = audienceState;

  useEffect(() => {
    if (audienceError) showError(audienceError);
  }, [audienceError]);

  const handleImageUpload = (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!['image/jpeg', 'image/png'].includes(file.type)) {
      showError('Select a JPEG or PNG image.');
      event.target.value = '';
      return;
    }
    if (file.size > MAX_CAMPAIGN_IMAGE_BYTES) {
      showError('Image must be 3 MiB or smaller.');
      event.target.value = '';
      return;
    }
    setImageFile(file);
    const reader = new FileReader();
    reader.onload = () => setImagePreview(String(reader.result || ''));
    reader.readAsDataURL(file);
  };

  const removeImage = () => {
    setImageFile(null);
    setImagePreview('');
  };

  const handleSend = () => {
    if (!messageText.trim()) {
      showError('Enter campaign notes or offer details.');
      return;
    }
    if (/\[[^\]]+\]/.test(messageText)) {
      showError('Replace the bracketed instruction with the actual offer details.');
      return;
    }
    if (!imageFile) {
      showError('Upload the promotional image required by the approved template.');
      return;
    }
    if (!selection.selected) {
      showError('Select at least one customer.');
      return;
    }
    if (!selection.eligible) {
      showError('None of the selected customers are eligible for WhatsApp delivery.');
      return;
    }
    setShowConfirmModal(true);
  };

  const submitQueuedCampaign = async () => {
    try {
      setSending(true);
      const mediaAssetId = await uploadCampaignImage(imageFile);
      const data = await createQueuedCampaign({
        name: campaignName.trim() || 'Untitled Campaign',
        messageText: messageText.trim(),
        filterType,
        customerIds: selectedCustomerIds,
        campaignType: 'general',
        mediaAssetId,
        selectionMode,
        selectionSearch: debouncedSearch,
        excludedCustomerIds,
      });
      setShowConfirmModal(false);
      showSuccess(
        `Campaign started for ${data.eligible_count || 0} customers; ${data.excluded_count || 0} excluded.`
      );
      setCampaignName('');
      setMessageText(buildGeneralNotes());
      removeImage();
      resetSelection();
      if (onCampaignSent) onCampaignSent(data);
    } catch (error) {
      console.error('Error starting campaign:', error);
      showError(error.message || 'Campaign could not be started.');
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="campaign-container">
      <div className="campaign-section">
        <h2>Create Campaign</h2>
        <div className="campaign-form">
          <div className="form-group">
            <label>Campaign Name (Optional)</label>
            <input
              type="text"
              value={campaignName}
              onChange={event => setCampaignName(event.target.value)}
              placeholder="e.g., Women's Day Special"
            />
          </div>

          <div className="form-group">
            <label>Promotional Image *</label>
            <div className="image-upload-area">
              {imagePreview ? (
                <div className="image-preview-container">
                  <img src={imagePreview} alt="Campaign preview" className="image-preview" />
                  <button type="button" onClick={removeImage} className="remove-image-btn">
                    <FaTimes /> Remove
                  </button>
                </div>
              ) : (
                <label className="image-upload-label">
                  <FaImage size={24} />
                  <span>Upload JPEG or PNG, up to 3 MiB</span>
                  <input
                    type="file"
                    accept="image/jpeg,image/png"
                    onChange={handleImageUpload}
                    style={{ display: 'none' }}
                  />
                </label>
              )}
            </div>
          </div>

          <div className="form-group">
            <label>Offer Details / Internal Notes *</label>
            <textarea
              value={messageText}
              onChange={event => setMessageText(event.target.value)}
              rows={6}
              required
            />
            <small className="campaign-help-text">
              WhatsApp sends the approved priyanka_promotional_offer template in en_US.
            </small>
          </div>
        </div>
      </div>

      <div className="campaign-section">
        <h2>Target Customers</h2>
        <div className="campaign-target-tools">
          <div className="filter-section">
            <label>Filter Customers</label>
            <CompactSelect
              value={filterType}
              onChange={setFilterType}
              className="filter-select"
              options={FILTER_TYPE_OPTIONS}
              placeholder="All Customers"
            />
          </div>
          <div className="campaign-customer-search">
            <label htmlFor="general-campaign-customer-search">Search Customer</label>
            <div className="campaign-search-control">
              <FaSearch aria-hidden="true" />
              <input
                id="general-campaign-customer-search"
                type="search"
                value={customerSearch}
                onChange={event => setCustomerSearch(event.target.value)}
                placeholder="Name or mobile number"
              />
            </div>
          </div>
        </div>

        <div className="customers-summary">
          <div className="summary-item">
            <FaUsers />
            <span>
              Showing: {pagination.from}-{pagination.to} of {pagination.total}
            </span>
          </div>
          <div className="summary-item"><FaCheck /><span>Selected: {selection.selected}</span></div>
          <div className="summary-item"><FaCheck /><span>Consented: {selection.consented}</span></div>
          <div className="summary-item selected"><FaPaperPlane /><span>Eligible: {selection.eligible}</span></div>
          <div className="summary-item"><span>No consent: {selection.excludedNoConsent}</span></div>
          <div className="summary-item"><span>Invalid phone: {selection.excludedInvalidPhone}</span></div>
          <div className="summary-item campaign-audience-total">
            Audience: {audience.total_count}
          </div>
        </div>

        <CampaignCustomerList
          customers={customers}
          emptyMessage="No customer matches this search."
          isCustomerSelected={isCustomerSelected}
          loading={loadingCustomers}
          onPageChange={setPage}
          onToggleCustomer={toggleCustomer}
          onToggleSelectAll={toggleSelectAll}
          pagination={{ ...pagination, page }}
          selectAllConsented={selectAllConsented}
        />
      </div>

      <div className="campaign-section send-section">
        <div className="send-summary">
          <h3>Ready to Queue</h3>
          <p>
            {selection.eligible} eligible of {selection.selected} selected. {selection.excluded} will be excluded.
          </p>
        </div>
        <button
          type="button"
          onClick={handleSend}
          disabled={sending || !selection.eligible || !messageText.trim() || !imageFile}
          className="send-campaign-btn"
        >
          {sending ? 'Queueing...' : 'Send Campaign'}
        </button>
      </div>

      {showConfirmModal && (
        <div className="modal-overlay" onClick={() => !sending && setShowConfirmModal(false)}>
          <div className="modal-content" onClick={event => event.stopPropagation()}>
            <div className="modal-header">
              <h3>Confirm Campaign Queue</h3>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowConfirmModal(false)}
                disabled={sending}
              >
                <FaTimes />
              </button>
            </div>
            <div className="modal-body">
              <p>This creates one queued campaign. Delivery continues in controlled server batches.</p>
              <div className="campaign-confirmation-grid">
                <span>Selected<strong>{selection.selected}</strong></span>
                <span>Consented<strong>{selection.consented}</strong></span>
                <span>Eligible<strong>{selection.eligible}</strong></span>
                <span>No consent<strong>{selection.excludedNoConsent}</strong></span>
                <span>Invalid phone<strong>{selection.excludedInvalidPhone}</strong></span>
              </div>
              <div className="modal-preview">
                <img src={imagePreview} alt="Campaign preview" />
              </div>
            </div>
            <div className="modal-actions">
              <button
                type="button"
                className="btn-cancel"
                onClick={() => setShowConfirmModal(false)}
                disabled={sending}
              >
                Cancel
              </button>
              <button type="button" className="btn-primary" onClick={submitQueuedCampaign} disabled={sending}>
                {sending ? 'Queueing...' : `Queue for ${selection.eligible} Customers`}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default GeneralCampaign;
