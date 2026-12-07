import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { apiGet } from '../utils/api';
import {
  CAMPAIGN_CUSTOMER_PAGE_SIZE,
  summarizeCampaignSelection,
} from '../utils/campaignQueue';

const EMPTY_AUDIENCE = Object.freeze({
  total_count: 0,
  consented_count: 0,
  eligible_count: 0,
  no_consent_count: 0,
  invalid_phone_count: 0,
});

const EMPTY_PAGINATION = Object.freeze({
  page: 1,
  pages: 1,
  per_page: CAMPAIGN_CUSTOMER_PAGE_SIZE,
  total: 0,
  from: 0,
  to: 0,
});

const useCampaignAudience = ({ sourceKey, buildEndpoint }) => {
  const [activeSourceKey, setActiveSourceKey] = useState(sourceKey);
  const [customerSearch, setCustomerSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [page, setPage] = useState(1);
  const [customers, setCustomers] = useState([]);
  const [audience, setAudience] = useState(EMPTY_AUDIENCE);
  const [pagination, setPagination] = useState(EMPTY_PAGINATION);
  const [loadingCustomers, setLoadingCustomers] = useState(false);
  const [audienceError, setAudienceError] = useState('');
  const [selectAllConsented, setSelectAllConsented] = useState(false);
  const [selectedCustomers, setSelectedCustomers] = useState(new Map());
  const [excludedCustomers, setExcludedCustomers] = useState(new Map());
  const summaryKeyRef = useRef('');

  const resetSelection = useCallback(() => {
    setSelectAllConsented(false);
    setSelectedCustomers(new Map());
    setExcludedCustomers(new Map());
  }, []);

  useEffect(() => {
    setCustomerSearch('');
    setDebouncedSearch('');
    setPage(1);
    setCustomers([]);
    setAudience(EMPTY_AUDIENCE);
    setPagination(EMPTY_PAGINATION);
    summaryKeyRef.current = '';
    resetSelection();
    setActiveSourceKey(sourceKey);
  }, [resetSelection, sourceKey]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(customerSearch.trim());
      setPage(1);
      setExcludedCustomers(new Map());
    }, 350);
    return () => window.clearTimeout(timer);
  }, [customerSearch]);

  useEffect(() => {
    if (!sourceKey || activeSourceKey !== sourceKey) return undefined;
    const controller = new AbortController();
    const summaryKey = `${sourceKey}|${debouncedSearch}`;
    const includeSummary = summaryKeyRef.current !== summaryKey;

    const fetchCustomers = async () => {
      setLoadingCustomers(true);
      setAudienceError('');
      try {
        const response = await apiGet(buildEndpoint({
          page,
          perPage: CAMPAIGN_CUSTOMER_PAGE_SIZE,
          search: debouncedSearch,
          includeSummary,
        }), { signal: controller.signal });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(data.error || 'Failed to load campaign customers.');
        }
        if (controller.signal.aborted) return;
        setCustomers(data.customers || []);
        setPagination(data.pagination || EMPTY_PAGINATION);
        if (data.summary) {
          setAudience(data.summary);
          summaryKeyRef.current = summaryKey;
        }
        if (data.pagination?.pages && page > data.pagination.pages) {
          setPage(data.pagination.pages);
        }
      } catch (error) {
        if (error.name !== 'AbortError' && !controller.signal.aborted) {
          setAudienceError(error.message || 'Failed to load campaign customers.');
        }
      } finally {
        if (!controller.signal.aborted) setLoadingCustomers(false);
      }
    };

    fetchCustomers();
    return () => controller.abort();
  }, [activeSourceKey, buildEndpoint, debouncedSearch, page, sourceKey]);

  const toggleCustomer = useCallback(customer => {
    if (selectAllConsented) {
      if (customer.whatsapp_consent !== true) return;
      setExcludedCustomers(current => {
        const next = new Map(current);
        if (next.has(customer.id)) next.delete(customer.id);
        else next.set(customer.id, customer);
        return next;
      });
      return;
    }
    setSelectedCustomers(current => {
      const next = new Map(current);
      if (next.has(customer.id)) next.delete(customer.id);
      else next.set(customer.id, customer);
      return next;
    });
  }, [selectAllConsented]);

  const isCustomerSelected = useCallback(customer => (
    selectAllConsented
      ? customer.whatsapp_consent === true && !excludedCustomers.has(customer.id)
      : selectedCustomers.has(customer.id)
  ), [excludedCustomers, selectAllConsented, selectedCustomers]);

  const toggleSelectAll = useCallback(() => {
    if (selectAllConsented) {
      resetSelection();
      return;
    }
    setSelectAllConsented(true);
    setSelectedCustomers(new Map());
    setExcludedCustomers(new Map());
  }, [resetSelection, selectAllConsented]);

  const selection = useMemo(() => summarizeCampaignSelection({
    audience,
    selectAllConsented,
    selectedCustomers,
    excludedCustomers,
  }), [audience, excludedCustomers, selectAllConsented, selectedCustomers]);

  return {
    audience,
    audienceError,
    customerSearch,
    customers,
    debouncedSearch,
    excludedCustomerIds: Array.from(excludedCustomers.keys()),
    isCustomerSelected,
    loadingCustomers,
    page,
    pagination,
    resetSelection,
    selectedCustomerIds: Array.from(selectedCustomers.keys()),
    selection,
    selectionMode: selectAllConsented ? 'all_consented' : 'explicit',
    selectAllConsented,
    setCustomerSearch,
    setPage,
    toggleCustomer,
    toggleSelectAll,
  };
};

export default useCampaignAudience;
