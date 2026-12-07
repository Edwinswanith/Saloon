import React, { useEffect, useMemo, useRef, useState } from 'react';
import { FaChevronLeft, FaChevronRight } from 'react-icons/fa';

import { normalizeCampaignPhone } from '../utils/campaignQueue';

const VIEWPORT_HEIGHT = 400;
const OVERSCAN_ROWS = 3;

const CampaignCustomerList = ({
  customers,
  emptyMessage,
  isCustomerSelected,
  loading,
  onPageChange,
  onToggleCustomer,
  onToggleSelectAll,
  pagination,
  renderExtra,
  rowHeight = 104,
  selectAllConsented,
}) => {
  const viewportRef = useRef(null);
  const [scrollTop, setScrollTop] = useState(0);

  useEffect(() => {
    setScrollTop(0);
    if (viewportRef.current) viewportRef.current.scrollTop = 0;
  }, [customers]);

  const range = useMemo(() => {
    const start = Math.max(0, Math.floor(scrollTop / rowHeight) - OVERSCAN_ROWS);
    const visibleCount = Math.ceil(VIEWPORT_HEIGHT / rowHeight) + (OVERSCAN_ROWS * 2);
    return {
      start,
      end: Math.min(customers.length, start + visibleCount),
    };
  }, [customers.length, rowHeight, scrollTop]);

  const visibleCustomers = customers.slice(range.start, range.end);
  const page = Number(pagination.page || 1);
  const pages = Number(pagination.pages || 1);

  if (loading) return <div className="loading-state">Loading customers...</div>;

  return (
    <div className="customers-list-container">
      <div className="customers-list-header">
        <button type="button" onClick={onToggleSelectAll} className="select-all-btn">
          {selectAllConsented ? 'Clear Audience Selection' : 'Select All Consented'}
        </button>
        <span className="campaign-audience-scope">
          {selectAllConsented ? 'Selected across all matching pages' : 'Select customers individually'}
        </span>
      </div>
      {customers.length === 0 ? (
        <div className="campaign-customer-search-empty">{emptyMessage}</div>
      ) : (
        <div
          className="customers-list campaign-customer-virtual-list"
          ref={viewportRef}
          onScroll={event => setScrollTop(event.currentTarget.scrollTop)}
          style={{ height: Math.min(VIEWPORT_HEIGHT, customers.length * rowHeight) }}
        >
          <div
            className="campaign-customer-virtual-spacer"
            style={{ height: customers.length * rowHeight }}
          >
            {visibleCustomers.map((customer, offset) => {
              const index = range.start + offset;
              const selected = isCustomerSelected(customer);
              const phoneValid = Boolean(normalizeCampaignPhone(customer.mobile));
              const selectionLocked = selectAllConsented
                && customer.whatsapp_consent !== true;
              return (
                <div
                  key={customer.id}
                  className={`customer-item ${selected ? 'selected' : ''}`}
                  onClick={() => onToggleCustomer(customer)}
                  style={{
                    height: rowHeight,
                    transform: `translateY(${index * rowHeight}px)`,
                  }}
                >
                  <input
                    type="checkbox"
                    checked={selected}
                    disabled={selectionLocked}
                    onClick={event => event.stopPropagation()}
                    onChange={() => onToggleCustomer(customer)}
                    aria-label={`Select ${customer.name || 'customer'}`}
                  />
                  <div className="customer-info">
                    <div className="customer-name">{customer.name}</div>
                    <div className="customer-mobile">{customer.mobile}</div>
                    {renderExtra?.(customer)}
                    {!customer.whatsapp_consent && (
                      <span className="no-consent-badge">Excluded: No WhatsApp Consent</span>
                    )}
                    {customer.whatsapp_consent && !phoneValid && (
                      <span className="invalid-phone-badge">Excluded: Invalid Phone</span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
      <div className="campaign-pagination" aria-label="Customer pages">
        <button
          type="button"
          className="campaign-page-button"
          onClick={() => onPageChange(page - 1)}
          disabled={page <= 1 || loading}
          title="Previous customer page"
        >
          <FaChevronLeft aria-hidden="true" />
        </button>
        <span>
          Page {page} of {pages}
          {pagination.total ? ` · ${pagination.from}-${pagination.to} of ${pagination.total}` : ''}
        </span>
        <button
          type="button"
          className="campaign-page-button"
          onClick={() => onPageChange(page + 1)}
          disabled={page >= pages || loading}
          title="Next customer page"
        >
          <FaChevronRight aria-hidden="true" />
        </button>
      </div>
    </div>
  );
};

export default CampaignCustomerList;
