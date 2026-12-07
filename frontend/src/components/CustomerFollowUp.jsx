import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  FaCalendarAlt,
  FaCheckCircle,
  FaClock,
  FaCommentDots,
  FaEye,
  FaHistory,
  FaPaperPlane,
  FaSearch,
  FaTimes,
  FaUserCheck,
  FaUsers,
  FaWhatsapp,
} from 'react-icons/fa';
import Header from './Header';
import { apiGet, apiPost } from '../utils/api';
import { getCampaignProgress, processQueuedCampaignBatch } from '../utils/campaignQueue';
import { showError, showSuccess } from '../utils/toast.jsx';
import { useAuth } from '../contexts/AuthContext';
import './CustomerFollowUp.css';

const INACTIVITY_OPTIONS = [7, 15, 30, 60, 90];
const STATUS_OPTIONS = [
  ['not_contacted', 'Not Contacted'],
  ['queued', 'Queued'],
  ['processing', 'Processing'],
  ['accepted', 'Accepted'],
  ['sent', 'Sent'],
  ['delivered', 'Delivered'],
  ['read', 'Read'],
  ['failed', 'Failed'],
  ['unknown', 'Unknown'],
  ['returned', 'Returned'],
];
const REASON_OPTIONS = [
  ['changed_location', 'Changed Location'],
  ['not_satisfied', 'Not Satisfied With Service'],
  ['pricing_concern', 'Pricing Concern'],
  ['busy_schedule', 'Busy Schedule'],
  ['another_salon', 'Visited Another Salon'],
  ['other', 'Other'],
];
const POLL_MS = 5000;
const SETTLEMENT_MS = 3 * 60 * 1000;

const formatDate = value => value
  ? new Date(value).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
  : '-';

const statusLabel = value => (
  STATUS_OPTIONS.find(([key]) => key === value)?.[1] || 'Not Contacted'
);

const CustomerFollowUp = () => {
  const { currentBranch } = useAuth();
  const [customers, setCustomers] = useState([]);
  const [metrics, setMetrics] = useState({});
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState(new Set());
  const [minDays, setMinDays] = useState(30);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [reasonFilter, setReasonFilter] = useState('');
  const [returnedFilter, setReturnedFilter] = useState('');
  const [consentFilter, setConsentFilter] = useState('');
  const [customRange, setCustomRange] = useState({ from: '', to: '' });
  const [templateStatus, setTemplateStatus] = useState({ active: false, message: 'Checking Meta template...' });
  const [reasonCustomer, setReasonCustomer] = useState(null);
  const [reasonForm, setReasonForm] = useState({ reason: '', reason_notes: '' });
  const [historyCustomer, setHistoryCustomer] = useState(null);
  const [history, setHistory] = useState(null);
  const [activeCampaign, setActiveCampaign] = useState(null);
  const [sending, setSending] = useState(false);
  const pollAbort = useRef(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const queryString = useMemo(() => {
    const params = new URLSearchParams({ min_days: String(minDays), per_page: '200' });
    if (debouncedSearch) params.set('search', debouncedSearch);
    if (statusFilter) params.set('followup_status', statusFilter);
    if (reasonFilter) params.set('reason', reasonFilter);
    if (returnedFilter) params.set('returned', returnedFilter);
    if (consentFilter) params.set('consent', consentFilter);
    if (customRange.from) params.set('last_visit_from', customRange.from);
    if (customRange.to) params.set('last_visit_to', customRange.to);
    return params.toString();
  }, [minDays, debouncedSearch, statusFilter, reasonFilter, returnedFilter, consentFilter, customRange]);

  const fetchCustomers = useCallback(async () => {
    try {
      setLoading(true);
      const response = await apiGet(`/api/customer-followups?${queryString}`);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Follow-up customers could not be loaded.');
      setCustomers(data.customers || []);
      setMetrics(data.metrics || {});
      setSelected(current => new Set(
        [...current].filter(id => (data.customers || []).some(row => row.customer_id === id && row.whatsapp_eligible))
      ));
    } catch (error) {
      showError(error.message);
    } finally {
      setLoading(false);
    }
  }, [queryString]);

  const fetchTemplateStatus = useCallback(async () => {
    try {
      const response = await apiGet('/api/customer-followups/template-status');
      const data = await response.json().catch(() => ({}));
      setTemplateStatus(data);
    } catch {
      setTemplateStatus({ active: false, message: 'WhatsApp follow-up template awaiting Meta approval.' });
    }
  }, []);

  useEffect(() => {
    fetchCustomers();
    fetchTemplateStatus();
  }, [fetchCustomers, fetchTemplateStatus, currentBranch]);

  useEffect(() => () => pollAbort.current?.abort(), []);

  const eligibleRows = customers.filter(customer => customer.whatsapp_eligible);
  const selectedRows = customers.filter(customer => selected.has(customer.customer_id));
  const selectedEligible = selectedRows.filter(customer => customer.whatsapp_eligible);
  const selectionCounts = {
    showing: customers.length,
    selected: selected.size,
    consented: selectedRows.filter(row => row.whatsapp_consent).length,
    eligible: selectedEligible.length,
    noConsent: selectedRows.filter(row => !row.whatsapp_consent).length,
    invalidPhone: selectedRows.filter(row => row.whatsapp_consent && !row.valid_whatsapp_phone).length,
  };

  const toggleCustomer = customer => {
    if (!customer.whatsapp_eligible) return;
    setSelected(current => {
      const next = new Set(current);
      if (next.has(customer.customer_id)) next.delete(customer.customer_id);
      else next.add(customer.customer_id);
      return next;
    });
  };

  const toggleAllEligible = () => {
    const allSelected = eligibleRows.length > 0 && eligibleRows.every(row => selected.has(row.customer_id));
    setSelected(allSelected ? new Set() : new Set(eligibleRows.map(row => row.customer_id)));
  };

  const pollCampaign = async campaignId => {
    pollAbort.current?.abort();
    const controller = new AbortController();
    pollAbort.current = controller;
    const startedAt = Date.now();
    try {
      let progress = await getCampaignProgress(campaignId, { signal: controller.signal });
      while (!controller.signal.aborted) {
        setActiveCampaign(progress);
        const queued = Number(progress.queued_count || 0);
        const processing = Number(progress.processing_count || 0);
        const unresolved = Number(progress.accepted_count || 0)
          - Number(progress.delivered_count || 0)
          - Number(progress.failed_count || 0)
          - Number(progress.unknown_count || 0);
        if (progress.status === 'paused') break;
        if (queued > 0) {
          const batch = await processQueuedCampaignBatch(campaignId, { signal: controller.signal });
          progress = batch.campaign || progress;
          continue;
        }
        if (!processing && unresolved <= 0) break;
        if (Date.now() - startedAt >= SETTLEMENT_MS) break;
        await new Promise(resolve => window.setTimeout(resolve, POLL_MS));
        progress = await getCampaignProgress(campaignId, { signal: controller.signal });
      }
      await fetchCustomers();
    } catch (error) {
      if (error.name !== 'AbortError') showError(error.message || 'Follow-up progress could not be updated.');
    }
  };

  const sendFollowups = async () => {
    if (!selectedEligible.length) return;
    if (!templateStatus.active) {
      showError('Customer follow-up WhatsApp template is not active yet.');
      return;
    }
    try {
      setSending(true);
      const requestId = crypto.randomUUID();
      const response = await apiPost('/api/customer-followups/send', {
        request_id: requestId,
        customer_ids: selectedEligible.map(row => row.customer_id),
        channel: 'whatsapp',
      }, { headers: { 'Idempotency-Key': requestId } });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Follow-ups could not be queued.');
      showSuccess('Follow-up messages queued successfully.');
      setActiveCampaign(data);
      setSelected(new Set());
      pollCampaign(data.campaign_id);
    } catch (error) {
      showError(error.message);
    } finally {
      setSending(false);
    }
  };

  const saveReason = async () => {
    if (!reasonCustomer || !reasonForm.reason) return;
    try {
      const response = await apiPost(`/api/customer-followups/customer/${reasonCustomer.customer_id}/reason`, {
        ...reasonForm,
        followup_id: reasonCustomer.follow_up?.id,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Reason could not be saved.');
      showSuccess('Follow-up reason saved.');
      setReasonCustomer(null);
      setReasonForm({ reason: '', reason_notes: '' });
      fetchCustomers();
    } catch (error) {
      showError(error.message);
    }
  };

  const openHistory = async customer => {
    setHistoryCustomer(customer);
    setHistory(null);
    try {
      const response = await apiGet(`/api/customer-followups/customer/${customer.customer_id}`);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Customer history could not be loaded.');
      setHistory(data);
    } catch (error) {
      showError(error.message);
      setHistoryCustomer(null);
    }
  };

  const cards = [
    ['Inactive Customers', metrics.inactive || 0, <FaUsers />],
    ['Follow-Ups Sent', metrics.sent || 0, <FaPaperPlane />],
    ['Delivered', metrics.delivered || 0, <FaCheckCircle />],
    ['Read', metrics.read || 0, <FaEye />],
    ['Returned', metrics.returned || 0, <FaUserCheck />],
    ['Failed', metrics.failed || 0, <FaTimes />],
  ];

  return (
    <div className="customer-followup-page">
      <Header title="Customer Follow-Up" />
      <div className="followup-content">
        <section className="followup-intro-band">
          <div>
            <h2>Customer Follow-Up</h2>
            <p>Reconnect with customers based on their last completed salon visit.</p>
          </div>
          <div className={`template-state ${templateStatus.active ? 'active' : 'pending'}`}>
            <FaWhatsapp />
            <span>{templateStatus.message}</span>
          </div>
        </section>

        <div className="followup-thresholds" aria-label="Inactivity period">
          {INACTIVITY_OPTIONS.map(days => (
            <button key={days} className={minDays === days ? 'active' : ''} onClick={() => setMinDays(days)}>
              {days}+ Days
            </button>
          ))}
        </div>

        <div className="followup-summary-grid">
          {cards.map(([label, value, icon]) => (
            <div className="followup-summary-card" key={label}>
              <span>{icon}</span><small>{label}</small><strong>{value}</strong>
            </div>
          ))}
        </div>
        <div className="followup-rate-strip">
          <span><strong>{metrics.delivery_rate || 0}%</strong> Delivery rate <small>(delivered / sent)</small></span>
          <span><strong>{metrics.read_rate || 0}%</strong> Read rate <small>(read / delivered)</small></span>
          <span><strong>{metrics.return_conversion_rate || 0}%</strong> Return conversion <small>(returned / delivered)</small></span>
        </div>

        <section className="followup-filter-band">
          <label className="followup-search"><FaSearch /><input value={search} onChange={e => setSearch(e.target.value)} placeholder="Search customer name or mobile" /></label>
          <select value={statusFilter} onChange={e => setStatusFilter(e.target.value)}><option value="">All Follow-Up Statuses</option>{STATUS_OPTIONS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select>
          <select value={reasonFilter} onChange={e => setReasonFilter(e.target.value)}><option value="">All Reasons</option>{REASON_OPTIONS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select>
          <select value={returnedFilter} onChange={e => setReturnedFilter(e.target.value)}><option value="">All Return Statuses</option><option value="yes">Returned</option><option value="no">Not Returned</option></select>
          <select value={consentFilter} onChange={e => setConsentFilter(e.target.value)}><option value="">All Consent Statuses</option><option value="true">WhatsApp Consented</option><option value="false">No WhatsApp Consent</option></select>
          <label className="date-filter"><FaCalendarAlt /><input type="date" value={customRange.from} onChange={e => setCustomRange(current => ({ ...current, from: e.target.value }))} aria-label="Last visit from" /></label>
          <label className="date-filter"><FaCalendarAlt /><input type="date" value={customRange.to} onChange={e => setCustomRange(current => ({ ...current, to: e.target.value }))} aria-label="Last visit to" /></label>
        </section>

        <section className="followup-table-section">
          <div className="followup-selection-bar">
            <button className="select-eligible-btn" onClick={toggleAllEligible}>Select All Eligible</button>
            <span>Showing <strong>{selectionCounts.showing}</strong></span>
            <span>Selected <strong>{selectionCounts.selected}</strong></span>
            <span>WhatsApp Consented <strong>{selectionCounts.consented}</strong></span>
            <span className="eligible-count">Eligible <strong>{selectionCounts.eligible}</strong></span>
            <span>No Consent <strong>{selectionCounts.noConsent}</strong></span>
            <span>Invalid Phone <strong>{selectionCounts.invalidPhone}</strong></span>
          </div>
          <div className="followup-table-wrap">
            <table className="followup-table">
              <thead><tr><th aria-label="Select" /><th>Customer</th><th>Last Visit</th><th>Inactive</th><th>Last Services</th><th>Branch</th><th>WhatsApp</th><th>Last Follow-Up</th><th>Status</th><th>Reason</th><th>Returned</th><th>Actions</th></tr></thead>
              <tbody>
                {loading ? <tr><td colSpan="12" className="followup-empty">Loading customers...</td></tr> : customers.length === 0 ? <tr><td colSpan="12" className="followup-empty">No inactive customers match these filters.</td></tr> : customers.map(customer => {
                  const followUp = customer.follow_up;
                  const businessStatus = followUp?.business_status || 'not_contacted';
                  return <tr key={customer.customer_id}>
                    <td><input type="checkbox" checked={selected.has(customer.customer_id)} disabled={!customer.whatsapp_eligible} onChange={() => toggleCustomer(customer)} aria-label={`Select ${customer.customer_name}`} /></td>
                    <td><strong>{customer.customer_name}</strong><small>{customer.mobile}</small></td>
                    <td>{formatDate(customer.last_visit_at)}</td>
                    <td><strong>{customer.days_since_last_visit} days</strong></td>
                    <td>{customer.last_services.length ? customer.last_services.join(', ') : '-'}</td>
                    <td>{customer.last_branch?.name || '-'}</td>
                    <td><span className={`consent-badge ${customer.whatsapp_eligible ? 'eligible' : 'blocked'}`}>{customer.whatsapp_eligible ? 'Eligible' : (customer.whatsapp_consent ? 'Invalid Phone' : 'No WhatsApp Consent')}</span></td>
                    <td>{formatDate(followUp?.sent_at || followUp?.created_at)}</td>
                    <td><span className={`followup-status ${businessStatus}`}>{statusLabel(businessStatus)}</span></td>
                    <td>{followUp?.reason_label || '-'}</td>
                    <td>{followUp?.returned ? <><strong>Yes</strong><small>{formatDate(followUp.returned_at)}</small></> : 'No'}</td>
                    <td><div className="followup-actions"><button title="Record reason" onClick={() => { setReasonCustomer(customer); setReasonForm({ reason: followUp?.reason || '', reason_notes: followUp?.reason_notes || '' }); }}><FaCommentDots /></button><button title="View full history" onClick={() => openHistory(customer)}><FaHistory /></button></div></td>
                  </tr>;
                })}
              </tbody>
            </table>
          </div>
        </section>

        <section className="followup-send-band">
          <div><h3>Ready to Follow Up</h3><p>{selectionCounts.eligible} eligible of {selectionCounts.selected} selected customers will be queued.</p>{activeCampaign && <div className="followup-live-progress"><FaClock /> Queue {activeCampaign.queued_count || 0} · Accepted {activeCampaign.accepted_count || 0} · Delivered {activeCampaign.delivered_count || 0} · Read {activeCampaign.read_count || 0} · Failed {activeCampaign.failed_count || 0}</div>}</div>
          <div className="followup-send-actions"><button className="sms-disabled" disabled title="SMS integration not configured">SMS Not Configured</button><button className="whatsapp-send-btn" disabled={!selectedEligible.length || sending || !templateStatus.active} onClick={sendFollowups}><FaWhatsapp />{sending ? 'Queuing...' : 'Send WhatsApp Follow-Up'}</button></div>
        </section>
      </div>

      {reasonCustomer && <div className="followup-modal-overlay" onClick={() => setReasonCustomer(null)}><div className="followup-modal" onClick={event => event.stopPropagation()}><div className="followup-modal-header"><div><h3>Record Follow-Up Reason</h3><p>{reasonCustomer.customer_name}</p></div><button onClick={() => setReasonCustomer(null)} aria-label="Close"><FaTimes /></button></div><label>Reason<select value={reasonForm.reason} onChange={e => setReasonForm(current => ({ ...current, reason: e.target.value }))}><option value="">Select reason</option>{REASON_OPTIONS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label>Internal notes<textarea value={reasonForm.reason_notes} onChange={e => setReasonForm(current => ({ ...current, reason_notes: e.target.value }))} placeholder="Optional notes for Manager/Owner" maxLength="1000" /></label><small>Internal reasons and notes are never included in WhatsApp messages.</small><button className="modal-save-btn" disabled={!reasonForm.reason} onClick={saveReason}>Save Reason</button></div></div>}

      {historyCustomer && <div className="followup-modal-overlay" onClick={() => setHistoryCustomer(null)}><div className="followup-modal history-modal" onClick={event => event.stopPropagation()}><div className="followup-modal-header"><div><h3>{historyCustomer.customer_name}</h3><p>Visits, follow-ups, delivery, reasons, and returns</p></div><button onClick={() => setHistoryCustomer(null)} aria-label="Close"><FaTimes /></button></div>{!history ? <div className="history-loading">Loading history...</div> : <div className="history-timeline">{history.followups.map(item => <div className="history-event" key={item.id}><span><FaWhatsapp /></span><div><strong>{statusLabel(item.business_status)}</strong><p>{formatDate(item.sent_at || item.created_at)} · {item.reason_label || 'No reason recorded'}</p>{item.returned && <small>Returned {formatDate(item.returned_at)} · {item.return_invoice_number}</small>}</div></div>)}{history.visits.map(visit => <div className="history-event" key={visit.bill_id}><span><FaCheckCircle /></span><div><strong>{visit.invoice_number || visit.bill_number}</strong><p>{formatDate(visit.visited_at)} · {visit.services.join(', ') || 'Completed visit'}</p><small>{visit.branch_name}</small></div></div>)}</div>}</div></div>}
    </div>
  );
};

export default CustomerFollowUp;
