import React, { useCallback, useEffect, useState } from 'react';
import Header from './Header';
import GeneralCampaign from './GeneralCampaign';
import BirthdayCampaign from './BirthdayCampaign';
import './OfferCampaigns.css';
import { apiGet, apiPost } from '../utils/api';
import {
  getCampaignProgress,
  getCampaignRecipientIssues,
  processQueuedCampaignBatch,
} from '../utils/campaignQueue';
import {
  CAMPAIGN_PROGRESS_POLL_INTERVAL_MS,
  CAMPAIGN_SETTLEMENT_WINDOW_MS,
  getCampaignDeliveryState,
  hasSettlementWindowExpired,
  shouldContinueSettlementPolling,
} from '../utils/campaignProgress';
import { showError, showSuccess } from '../utils/toast.jsx';
import { useAuth } from '../contexts/AuthContext';
import CompactSelect from './shared/CompactSelect';

const CAMPAIGN_TYPE_FILTER_OPTIONS = [
  { value: 'all', label: 'All Campaigns' },
  { value: 'general', label: 'General Only' },
  { value: 'birthday', label: 'Birthday Only' },
];

const ACTIVE_CAMPAIGN_STATUSES = ['queued', 'processing', 'in_progress'];
const campaignProgressMessage = deliveryState => {
  if (deliveryState.phase === 'waiting_for_delivery') {
    return 'Meta accepted the messages. Waiting for final delivery updates from WhatsApp.';
  }
  if (deliveryState.phase === 'delivery_updates_pending') {
    return 'Some final delivery updates have not arrived yet. Accepted messages are not counted as delivered.';
  }
  if (deliveryState.phase === 'completed_with_issues') {
    return 'Delivery updates are complete. Open the details to see which customers were not reached.';
  }
  if (deliveryState.phase === 'completed') {
    return 'All eligible recipients reached a delivered or read status.';
  }
  if (deliveryState.phase === 'failed') {
    return 'No eligible message could be completed. Review the failed count before retrying.';
  }
  if (deliveryState.phase === 'paused') {
    return 'Sending is paused safely. Resolve the reason below, then resume the remaining queue.';
  }
  return 'Sending continues in controlled server batches and the counts update live.';
};

const waitFor = (milliseconds, signal) => new Promise(resolve => {
  if (signal.aborted) {
    resolve();
    return;
  }
  const timer = window.setTimeout(resolve, milliseconds);
  signal.addEventListener('abort', () => {
    window.clearTimeout(timer);
    resolve();
  }, { once: true });
});

const PROGRESS_FIELDS = [
  ['queued_count', 'Queued'],
  ['processing_count', 'Processing'],
  ['accepted_count', 'Accepted'],
  ['sent_count', 'Sent'],
  ['delivered_count', 'Delivered'],
  ['read_count', 'Read'],
  ['failed_count', 'Failed'],
  ['unknown_count', 'Unknown'],
  ['excluded_count', 'Excluded'],
];

const OfferCampaigns = () => {
  const { currentBranch } = useAuth();
  const [activeTab, setActiveTab] = useState('general'); // 'general' or 'birthday'
  const [campaigns, setCampaigns] = useState([]);
  const [loadingCampaigns, setLoadingCampaigns] = useState(true);
  const [campaignTypeFilter, setCampaignTypeFilter] = useState('all'); // 'all', 'general', 'birthday'
  const [activeCampaign, setActiveCampaign] = useState(null);
  const [processingRun, setProcessingRun] = useState(0);
  const [settlementTimedOutCampaignId, setSettlementTimedOutCampaignId] = useState(null);
  const [expandedIssueCampaignId, setExpandedIssueCampaignId] = useState(null);
  const [campaignIssues, setCampaignIssues] = useState({});
  const [loadingIssueCampaignId, setLoadingIssueCampaignId] = useState(null);

  const syncCampaignProgress = useCallback((progress) => {
    setActiveCampaign(progress);
    setCampaigns(current => current.map(campaign => (
      campaign.id === progress.campaign_id
        ? { ...campaign, ...progress, id: campaign.id }
        : campaign
    )));
  }, []);

  const fetchCampaigns = useCallback(async () => {
    try {
      setLoadingCampaigns(true);
      const url = campaignTypeFilter === 'all'
        ? '/api/campaigns'
        : `/api/campaigns?type=${campaignTypeFilter}`;
      const response = await apiGet(url);
      if (!response.ok) throw new Error('Failed to fetch campaigns');
      const data = await response.json();
      setCampaigns(data.campaigns || []);
    } catch (error) {
      console.error('Error fetching campaigns:', error);
      showError('Failed to load campaign history');
    } finally {
      setLoadingCampaigns(false);
    }
  }, [campaignTypeFilter]);

  useEffect(() => {
    fetchCampaigns();
  }, [fetchCampaigns, currentBranch]);

  useEffect(() => {
    if (!activeCampaign?.campaign_id) return undefined;
    const campaignId = activeCampaign.campaign_id;
    const controller = new AbortController();
    let settlementStartedAt = null;

    const continueCampaign = async () => {
      try {
        let progress = await getCampaignProgress(campaignId, {
          signal: controller.signal,
        });

        while (!controller.signal.aborted) {
          syncCampaignProgress(progress);
          const status = progress.status;
          const queued = Number(progress.queued_count || 0);
          const processing = Number(progress.processing_count || 0);
          const deliveryState = getCampaignDeliveryState(progress);

          if (status === 'paused') {
            fetchCampaigns();
            return;
          }
          if (queued > 0) {
            if (!ACTIVE_CAMPAIGN_STATUSES.includes(status)) {
              fetchCampaigns();
              return;
            }
            const batch = await processQueuedCampaignBatch(campaignId, {
              signal: controller.signal,
            });
            progress = batch.campaign || await getCampaignProgress(campaignId, {
              signal: controller.signal,
            });
            syncCampaignProgress(progress);
            if (batch.paused || progress.status === 'paused') {
              fetchCampaigns();
              return;
            }
            if (batch.deferred || batch.processed === false) {
              await waitFor(batch.deferred ? 60000 : 500, controller.signal);
              progress = await getCampaignProgress(campaignId, {
                signal: controller.signal,
              });
            }
            continue;
          }

          if (processing > 0 || !deliveryState.dispatchComplete) {
            await waitFor(CAMPAIGN_PROGRESS_POLL_INTERVAL_MS, controller.signal);
            progress = await getCampaignProgress(campaignId, {
              signal: controller.signal,
            });
            continue;
          }

          if (shouldContinueSettlementPolling(deliveryState)) {
            settlementStartedAt ??= Date.now();
            if (hasSettlementWindowExpired(settlementStartedAt)) {
              setSettlementTimedOutCampaignId(campaignId);
              fetchCampaigns();
              return;
            }
            const remainingWindow = CAMPAIGN_SETTLEMENT_WINDOW_MS - (
              Date.now() - settlementStartedAt
            );
            await waitFor(
              Math.min(CAMPAIGN_PROGRESS_POLL_INTERVAL_MS, remainingWindow),
              controller.signal,
            );
            progress = await getCampaignProgress(campaignId, {
              signal: controller.signal,
            });
            continue;
          }

          if (!progress.eligible_count) {
            fetchCampaigns();
            return;
          }

          setSettlementTimedOutCampaignId(null);
          fetchCampaigns();
          return;
        }
      } catch (error) {
        if (!controller.signal.aborted && error.name !== 'AbortError') {
          showError(error.message || 'Campaign processing stopped unexpectedly.');
        }
      }
    };

    continueCampaign();
    return () => controller.abort();
  }, [activeCampaign?.campaign_id, fetchCampaigns, processingRun, syncCampaignProgress]);

  const handleCampaignSent = (campaign) => {
    if (campaign?.campaign_id) {
      setSettlementTimedOutCampaignId(null);
      setActiveCampaign(campaign);
      setProcessingRun(value => value + 1);
    }
    fetchCampaigns();
  };

  const resumeActiveCampaign = async () => {
    if (!activeCampaign?.campaign_id) return;
    try {
      const response = await apiPost(`/api/campaigns/${activeCampaign.campaign_id}/resume`, {});
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Campaign could not be resumed.');
      setActiveCampaign(data);
      setSettlementTimedOutCampaignId(null);
      setProcessingRun(value => value + 1);
      showSuccess('Campaign resumed and returned to the queue.');
    } catch (error) {
      showError(error.message || 'Campaign could not be resumed.');
    }
  };

  const toggleCampaignIssues = async (campaignId) => {
    if (!campaignId) return;
    if (expandedIssueCampaignId === campaignId) {
      setExpandedIssueCampaignId(null);
      return;
    }
    setExpandedIssueCampaignId(campaignId);
    if (campaignIssues[campaignId]) return;

    try {
      setLoadingIssueCampaignId(campaignId);
      const data = await getCampaignRecipientIssues(campaignId);
      setCampaignIssues(current => ({
        ...current,
        [campaignId]: data.issues || [],
      }));
    } catch (error) {
      setExpandedIssueCampaignId(null);
      showError(error.message || 'Delivery details could not be loaded.');
    } finally {
      setLoadingIssueCampaignId(null);
    }
  };

  const renderCampaignIssues = campaignId => {
    if (expandedIssueCampaignId !== campaignId) return null;
    if (loadingIssueCampaignId === campaignId) {
      return <div className="campaign-issue-loading">Loading delivery details...</div>;
    }
    const issues = campaignIssues[campaignId] || [];
    if (!issues.length) {
      return <div className="campaign-issue-empty">No unresolved delivery issues found.</div>;
    }
    return (
      <div className="campaign-issue-list">
        {issues.map(issue => (
          <div className="campaign-issue-item" key={`${issue.customer_id || issue.mobile}-${issue.status}`}>
            <div>
              <strong>{issue.customer_name || 'Customer'}</strong>
              {issue.mobile && <span>{issue.mobile}</span>}
            </div>
            <p>{issue.message}</p>
            {issue.error_code && <small>Meta reference: {issue.error_code}</small>}
          </div>
        ))}
      </div>
    );
  };

  const activeDeliveryState = activeCampaign
    ? getCampaignDeliveryState(activeCampaign, {
      settlementTimedOut: settlementTimedOutCampaignId === activeCampaign.campaign_id,
    })
    : null;

  return (
    <div className="offer-campaigns-page">
      <Header title="Offer Campaigns" />
      <div className="page-content">
        {/* Tab Navigation */}
        <div className="campaign-tabs">
          <button
            className={`tab-button ${activeTab === 'general' ? 'active' : ''}`}
            onClick={() => setActiveTab('general')}
          >
            General Offer Campaigns
          </button>
          <button
            className={`tab-button ${activeTab === 'birthday' ? 'active' : ''}`}
            onClick={() => setActiveTab('birthday')}
          >
            Birthday Offer Campaigns
          </button>
        </div>

        {/* Tab Content */}
        {activeTab === 'general' && (
          <GeneralCampaign onCampaignSent={handleCampaignSent} />
        )}
        {activeTab === 'birthday' && (
          <BirthdayCampaign onCampaignSent={handleCampaignSent} />
        )}

        {activeCampaign && (
          <section className="campaign-section campaign-progress-panel" aria-live="polite">
            <div className="campaign-progress-header">
              <div>
                <h2>{activeCampaign.name || 'Campaign Progress'}</h2>
                <p>{campaignProgressMessage(activeDeliveryState)}</p>
              </div>
              <div className="campaign-progress-status">
                <span className={`status-badge ${activeDeliveryState.badgeClass}`}>
                  {activeDeliveryState.label}
                </span>
                {(Number(activeCampaign.failed_count || 0) > 0
                  || Number(activeCampaign.unknown_count || 0) > 0) && (
                  <button
                    type="button"
                    className="campaign-issue-toggle"
                    onClick={() => toggleCampaignIssues(activeCampaign.campaign_id)}
                  >
                    {expandedIssueCampaignId === activeCampaign.campaign_id ? 'Hide details' : 'View details'}
                  </button>
                )}
                {activeCampaign.status === 'paused' && (
                  <button type="button" className="btn-primary" onClick={resumeActiveCampaign}>Resume</button>
                )}
              </div>
            </div>
            <div className="campaign-progress-grid">
              {PROGRESS_FIELDS.map(([field, label]) => (
                <div className="campaign-progress-metric" key={field}>
                  <span>{label}</span>
                  <strong>{activeCampaign[field] || 0}</strong>
                </div>
              ))}
            </div>
            {activeCampaign.pause_reason && (
              <div className="campaign-pause-reason">Paused: {activeCampaign.pause_reason}</div>
            )}
            {renderCampaignIssues(activeCampaign.campaign_id)}
          </section>
        )}

        {/* Campaign History */}
        <div className="campaign-section">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px' }}>
            <h2>Campaign History</h2>
            <div style={{ maxWidth: '200px', width: '100%' }}>
              <CompactSelect
                value={campaignTypeFilter}
                onChange={(v) => setCampaignTypeFilter(v)}
                className="filter-select"
                options={CAMPAIGN_TYPE_FILTER_OPTIONS}
                placeholder="All Campaigns"
              />
            </div>
          </div>
          {loadingCampaigns ? (
            <div className="loading-state">Loading campaigns...</div>
          ) : campaigns.length === 0 ? (
            <div className="empty-state">No campaigns sent yet</div>
          ) : (
            <div className="campaigns-table">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Type</th>
                    <th>Filter</th>
                    <th>Requested</th>
                    <th>Eligible</th>
                    <th>No Consent</th>
                    <th>Invalid Phone</th>
                    <th>Queued</th>
                    <th>Processing</th>
                    <th>Accepted</th>
                    <th>Sent</th>
                    <th>Delivered</th>
                    <th>Read</th>
                    <th>Failed</th>
                    <th>Unknown</th>
                    <th>Status</th>
                    <th>Created</th>
                  </tr>
                </thead>
                <tbody>
                  {campaigns.map(campaign => {
                    const deliveryState = getCampaignDeliveryState(campaign, {
                      settlementTimedOut: (
                        settlementTimedOutCampaignId === campaign.id
                        || settlementTimedOutCampaignId === campaign.campaign_id
                      ),
                    });
                    const hasIssues = (
                      Number(campaign.failed_count || 0) > 0
                      || Number(campaign.unknown_count || 0) > 0
                    );
                    return (
                    <React.Fragment key={campaign.id}>
                    <tr>
                      <td>{campaign.name}</td>
                      <td>
                        <span className={`type-badge ${campaign.campaign_type || 'general'}`}>
                          {campaign.campaign_type === 'birthday' ? 'Birthday' : 'General'}
                        </span>
                      </td>
                      <td>{campaign.filter_type}</td>
                      <td>{campaign.requested_count || 0}</td>
                      <td>{campaign.eligible_count || 0}</td>
                      <td>{campaign.excluded_no_consent || 0}</td>
                      <td>{campaign.excluded_invalid_phone || 0}</td>
                      <td>{campaign.queued_count || 0}</td>
                      <td>{campaign.processing_count || 0}</td>
                      <td>{campaign.accepted_count || 0}</td>
                      <td>{campaign.sent_count}</td>
                      <td>{campaign.delivered_count || 0}</td>
                      <td>{campaign.read_count || 0}</td>
                      <td>{campaign.failed_count}</td>
                      <td>{campaign.unknown_count || 0}</td>
                      <td>
                        <span className={`status-badge ${deliveryState.badgeClass}`}>
                          {deliveryState.label}
                        </span>
                        {hasIssues && (
                          <button
                            type="button"
                            className="campaign-issue-toggle table-toggle"
                            onClick={() => toggleCampaignIssues(campaign.id)}
                          >
                            {expandedIssueCampaignId === campaign.id ? 'Hide details' : 'View details'}
                          </button>
                        )}
                      </td>
                      <td>{new Date(campaign.created_at).toLocaleDateString()}</td>
                    </tr>
                    {hasIssues && expandedIssueCampaignId === campaign.id && (
                      <tr className="campaign-issue-row">
                        <td colSpan="17">{renderCampaignIssues(campaign.id)}</td>
                      </tr>
                    )}
                    </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default OfferCampaigns;
