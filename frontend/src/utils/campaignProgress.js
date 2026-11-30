export const CAMPAIGN_PROGRESS_POLL_INTERVAL_MS = 5000;
export const CAMPAIGN_SETTLEMENT_WINDOW_MS = 3 * 60 * 1000;

const asCount = value => Math.max(0, Number(value) || 0);

export const getCampaignDeliveryState = (campaign, { settlementTimedOut = false } = {}) => {
  const status = String(campaign?.status || '').toLowerCase();
  const eligible = asCount(campaign?.eligible_count);
  const queued = asCount(campaign?.queued_count);
  const processing = asCount(campaign?.processing_count);
  const accepted = asCount(campaign?.accepted_count);
  const delivered = asCount(campaign?.delivered_count);
  const read = asCount(campaign?.read_count);
  const failed = asCount(campaign?.failed_count);
  const unknown = asCount(campaign?.unknown_count);
  const terminal = Math.min(eligible, delivered + failed + unknown);
  const unresolved = Math.max(0, eligible - terminal);
  const submitted = accepted + failed + unknown;
  const dispatchComplete = (
    queued === 0
    && processing === 0
    && (eligible === 0 || submitted >= eligible)
  );

  if (status === 'paused') {
    return {
      phase: 'paused',
      label: 'Paused',
      badgeClass: 'paused',
      dispatchComplete,
      unresolved,
    };
  }

  if (eligible === 0 && status === 'failed') {
    return {
      phase: 'failed',
      label: 'Failed',
      badgeClass: 'failed',
      dispatchComplete: true,
      unresolved: 0,
    };
  }

  if (!dispatchComplete) {
    return {
      phase: 'sending',
      label: 'Sending...',
      badgeClass: 'in_progress',
      dispatchComplete: false,
      unresolved,
    };
  }

  if (unresolved > 0) {
    return {
      phase: settlementTimedOut ? 'delivery_updates_pending' : 'waiting_for_delivery',
      label: settlementTimedOut ? 'Delivery updates pending' : 'Waiting for delivery updates',
      badgeClass: settlementTimedOut ? 'delivery_updates_pending' : 'waiting_for_delivery',
      dispatchComplete: true,
      unresolved,
    };
  }

  if (failed > 0 || unknown > 0) {
    const issueCount = failed + unknown;
    return {
      phase: 'completed_with_issues',
      label: `Completed • ${issueCount} not delivered`,
      badgeClass: 'attention_required',
      dispatchComplete: true,
      unresolved: 0,
    };
  }

  return {
    phase: 'completed',
    label: 'Completed',
    badgeClass: 'completed',
    dispatchComplete: true,
    unresolved: 0,
    read,
  };
};

export const shouldContinueSettlementPolling = deliveryState => (
  deliveryState?.phase === 'waiting_for_delivery'
);

export const hasSettlementWindowExpired = (
  settlementStartedAt,
  now = Date.now(),
  windowMs = CAMPAIGN_SETTLEMENT_WINDOW_MS,
) => (
  Number.isFinite(settlementStartedAt)
  && now - settlementStartedAt >= windowMs
);
