export const NOTIFICATION_POLL_INTERVAL_MS = 60000;
export const NOTIFICATION_MAX_BACKOFF_MS = 300000;

export const isNotificationAuthFailure = (status) => status === 401 || status === 403;

export const getNotificationPollDelay = (failureCount = 0) => {
  if (failureCount <= 0) return NOTIFICATION_POLL_INTERVAL_MS;

  return Math.min(
    NOTIFICATION_POLL_INTERVAL_MS * (2 ** failureCount),
    NOTIFICATION_MAX_BACKOFF_MS,
  );
};
