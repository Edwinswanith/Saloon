import React, { useState, useEffect, useRef } from 'react'
import { FaBan, FaCheckSquare, FaClipboard, FaEdit, FaTrash, FaTimes } from 'react-icons/fa'
import './CustomerList.css'
import { API_BASE_URL } from '../config'
import { useAuth } from '../contexts/AuthContext'
import { apiGet, apiPost, apiPut, apiDelete } from '../utils/api'
import { showSuccess, showError, showWarning } from '../utils/toast.jsx'
import DatePicker from 'react-datepicker'
import 'react-datepicker/dist/react-datepicker.css'
import { PageTransition } from './shared/PageTransition'
import { TableSkeleton } from './shared/SkeletonLoaders'
import { EmptyCustomers, EmptySearch } from './shared/EmptyStates'
import CompactSelect from './shared/CompactSelect'

const SOURCE_OPTIONS = [
  { value: 'Walk-in', label: 'Walk-in' },
  { value: 'Facebook', label: 'Facebook' },
  { value: 'Instagram', label: 'Instagram' },
  { value: 'Referral', label: 'Referral' },
  { value: 'Google', label: 'Google' },
  { value: 'Website', label: 'Website' },
  { value: 'Other', label: 'Other' },
]
const GENDER_OPTIONS = [
  { value: 'Male', label: 'Male' },
  { value: 'Female', label: 'Female' },
  { value: 'Other', label: 'Other' },
]
const DOB_RANGE_OPTIONS = [
  { value: 'Young', label: 'Young' },
  { value: 'Mid', label: 'Mid' },
  { value: 'Old', label: 'Old' },
]
const VISIT_RANGE_OPTIONS = [
  { value: 'last_week', label: 'Last Week' },
  { value: 'last_month', label: 'Last Month' },
  { value: 'last_year', label: 'Last Year' },
]
const CUSTOMER_SEGMENT_OPTIONS = [
  { value: 'top_revenue', label: 'Top 10 Customers' },
  { value: 'top_visits', label: 'Top Visit Customers' },
  { value: 'inactive_60', label: 'Inactive 60+ Days' },
]
const WHATSAPP_CONSENT_SOURCE_OPTIONS = [
  { value: 'in_store_verbal', label: 'In-store verbal consent' },
  { value: 'written_form', label: 'Written consent form' },
  { value: 'website_form', label: 'Website form' },
  { value: 'whatsapp_opt_in', label: 'WhatsApp opt-in' },
  { value: 'historical_documented_consent', label: 'Historical documented consent' },
  { value: 'other', label: 'Other documented source' },
]

const CustomerList = () => {
  const { currentBranch, user } = useAuth()
  const branchKey = currentBranch?.isAll ? 'all' : (currentBranch?.id || '')
  const previousBranchKeyRef = useRef(branchKey)
  const [searchQuery, setSearchQuery] = useState('')
  const [debouncedSearchQuery, setDebouncedSearchQuery] = useState('')
  const [currentPage, setCurrentPage] = useState(1)
  const [customers, setCustomers] = useState([])
  const [loading, setLoading] = useState(true)
  const [totalPages, setTotalPages] = useState(1)
  const [totalCustomers, setTotalCustomers] = useState(0)
  const [showCustomerModal, setShowCustomerModal] = useState(false)
  const [showSourcesModal, setShowSourcesModal] = useState(false)
  const [showImportModal, setShowImportModal] = useState(false)
  const [editingCustomer, setEditingCustomer] = useState(null)
  const [viewingCustomer, setViewingCustomer] = useState(null)
  const [customerDetails, setCustomerDetails] = useState(null)
  const [showCustomerDetailsModal, setShowCustomerDetailsModal] = useState(false)
  const [mergeMode, setMergeMode] = useState(false)
  const [selectedForMerge, setSelectedForMerge] = useState([])
  const [mergePreview, setMergePreview] = useState(null)
  const [showMergePreviewModal, setShowMergePreviewModal] = useState(false)
  const [mergeLoading, setMergeLoading] = useState(false)
  const [selectedCustomerIds, setSelectedCustomerIds] = useState(new Set())
  const [showBulkConsentModal, setShowBulkConsentModal] = useState(false)
  const [bulkConsentValue, setBulkConsentValue] = useState(true)
  const [bulkConsentSaving, setBulkConsentSaving] = useState(false)
  const [bulkConsentForm, setBulkConsentForm] = useState({
    source: '',
    note: '',
    confirmed: false,
  })
  const [filters, setFilters] = useState({
    source: '',
    gender: '',
    dobRange: '',
    visitRange: '',
    segment: '',
  })
  const [customerFormData, setCustomerFormData] = useState({
    mobile: '',
    firstName: '',
    lastName: '',
    email: '',
    source: 'Walk-in',
    gender: '',
    dob: '',
    dobRange: '',
    whatsappConsent: false,
  })

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      setCurrentPage(1)
      setDebouncedSearchQuery(searchQuery.trim())
    }, 350)

    return () => window.clearTimeout(timeoutId)
  }, [searchQuery])

  useEffect(() => {
    const branchChanged = previousBranchKeyRef.current !== branchKey
    previousBranchKeyRef.current = branchKey

    if (branchChanged) {
      setSelectedCustomerIds(new Set())
      if (currentPage !== 1) {
        setCurrentPage(1)
        return
      }
    }

    fetchCustomers()
  }, [currentPage, debouncedSearchQuery, branchKey, filters])

  const fetchCustomers = async () => {
    try {
      setLoading(true)
      const params = new URLSearchParams({
        page: currentPage.toString(),
        per_page: '10',
      })
      if (debouncedSearchQuery) {
        params.append('search', debouncedSearchQuery)
      }
      if (filters.source) {
        params.append('source', filters.source)
      }
      if (filters.gender) {
        params.append('gender', filters.gender)
      }
      if (filters.dobRange) {
        params.append('dob_range', filters.dobRange)
      }
      if (filters.visitRange) {
        params.append('visit_range', filters.visitRange)
      }
      if (filters.segment) {
        params.append('segment', filters.segment)
      }
      const response = await apiGet(`/api/customers?${params}`)
      const data = await response.json()
      // Map customer data to match expected format
      const mappedCustomers = (data.customers || []).map(customer => ({
        id: customer.id,
        mobile: customer.mobile || '',
        firstName: customer.firstName || customer.first_name || '',
        lastName: customer.lastName || customer.last_name || '',
        email: customer.email || '',
        source: customer.source || 'Walk-in',
        gender: customer.gender || '',
        dob: customer.dob || '',
        dobRange: customer.dobRange || customer.dob_range || '',
        referralCode: customer.referralCode || customer.referral_code || '',
        whatsappConsent: customer.whatsappConsent === true || customer.whatsapp_consent === true,
        whatsappConsentAt: customer.whatsappConsentAt || customer.whatsapp_consent_at || null,
        whatsappConsentSource: customer.whatsappConsentSource || customer.whatsapp_consent_source || null,
        whatsappConsentRevokedAt: customer.whatsappConsentRevokedAt || customer.whatsapp_consent_revoked_at || null,
        totalVisits: customer.totalVisits || customer.total_visits || 0,
        totalRevenue: customer.totalRevenue || customer.total_revenue || 0,
        lastVisit: customer.lastVisit || customer.last_visit || ''
      }))
      setCustomers(mappedCustomers)
      setTotalPages(data.pages || 1)
      setTotalCustomers(data.total || 0)
    } catch (error) {
      console.error('Error fetching customers:', error)
    } finally {
      setLoading(false)
    }
  }

  const handleSearch = (e) => {
    setSearchQuery(e.target.value)
  }

  const canManageWhatsappConsent = user?.role === 'owner' || user?.role === 'manager'
  const visibleCustomerIds = customers.map(customer => customer.id)
  const allVisibleCustomersSelected = visibleCustomerIds.length > 0
    && visibleCustomerIds.every(customerId => selectedCustomerIds.has(customerId))

  const toggleBulkCustomer = (customerId) => {
    setSelectedCustomerIds(current => {
      const next = new Set(current)
      if (next.has(customerId)) next.delete(customerId)
      else next.add(customerId)
      return next
    })
  }

  const toggleVisibleCustomers = () => {
    setSelectedCustomerIds(current => {
      const next = new Set(current)
      visibleCustomerIds.forEach(customerId => {
        if (allVisibleCustomersSelected) next.delete(customerId)
        else next.add(customerId)
      })
      return next
    })
  }

  const openBulkConsentModal = (consent) => {
    if (!canManageWhatsappConsent || selectedCustomerIds.size === 0) return
    setBulkConsentValue(consent)
    setBulkConsentForm({ source: '', note: '', confirmed: false })
    setShowBulkConsentModal(true)
  }

  const submitBulkConsent = async () => {
    if (!bulkConsentForm.confirmed || !bulkConsentForm.source) return
    setBulkConsentSaving(true)
    try {
      const response = await apiPost('/api/customers/whatsapp-consent/bulk', {
        customer_ids: Array.from(selectedCustomerIds),
        consent: bulkConsentValue,
        source: bulkConsentForm.source,
        note: bulkConsentForm.note.trim(),
        confirmed: true,
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || 'WhatsApp consent could not be updated.')
      showSuccess(
        `${data.updated_count || 0} updated, ${data.skipped_count || 0} skipped, ${data.failed_count || 0} failed.`
      )
      setShowBulkConsentModal(false)
      setSelectedCustomerIds(new Set())
      await fetchCustomers()
    } catch (error) {
      showError(error.message || 'WhatsApp consent could not be updated.')
    } finally {
      setBulkConsentSaving(false)
    }
  }

  const copyReferralCode = (code) => {
    navigator.clipboard.writeText(code)
    showSuccess('Referral code copied to clipboard!')
  }

  const handleDownloadClients = () => {
    // Create CSV content
    const csvContent = [
      ['No.', 'Mobile', 'First Name', 'Last Name', 'Source', 'Gender', 'DOB Range', 'Referral Code'],
      ...customers.map((customer, index) => [
        (currentPage - 1) * 10 + index + 1,
        `+91 ${customer.mobile}`,
        customer.firstName || '',
        customer.lastName || '',
        customer.source || 'Walk-in',
        customer.gender || '',
        customer.dobRange || '',
        customer.referralCode || ''
      ])
    ].map(row => row.join(',')).join('\n')
    
    // Download CSV
    const blob = new Blob([csvContent], { type: 'text/csv' })
    const url = window.URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `customers-${new Date().toISOString().split('T')[0]}.csv`
    a.click()
    window.URL.revokeObjectURL(url)
  }

  const handleManageSources = () => {
    setShowSourcesModal(true)
  }

  const getActiveFilterCount = () => {
    let count = 0
    if (filters.source) count++
    if (filters.gender) count++
    if (filters.dobRange) count++
    if (filters.visitRange) count++
    if (filters.segment) count++
    return count
  }

  const handleApplyFilters = () => {
    setCurrentPage(1) // Reset to first page when filters change
    setShowSourcesModal(false)
  }

  const handleClearFilters = () => {
    setFilters({
      source: '',
      gender: '',
      dobRange: '',
      visitRange: '',
      segment: '',
    })
    setCurrentPage(1) // Reset to first page when filters are cleared
    setShowSourcesModal(false)
  }

  const handleImportCustomer = () => {
    setShowImportModal(true)
  }

  const handleAddCustomer = () => {
    setEditingCustomer(null)
    setCustomerFormData({
      mobile: '',
      firstName: '',
      lastName: '',
      email: '',
      source: 'Walk-in',
      gender: '',
      dob: '',
      dobRange: '',
      whatsappConsent: false,
    })
    setShowCustomerModal(true)
  }

  const handleEditCustomer = (customer) => {
    setEditingCustomer(customer)
    setCustomerFormData({
      mobile: customer.mobile || '',
      firstName: customer.firstName || customer.first_name || '',
      lastName: customer.lastName || customer.last_name || '',
      email: customer.email || '',
      source: customer.source || 'Walk-in',
      gender: customer.gender || '',
      dob: customer.dob || '',
      dobRange: customer.dobRange || customer.dob_range || '',
      whatsappConsent: customer.whatsappConsent === true || customer.whatsapp_consent === true,
    })
    setShowCustomerModal(true)
  }

  const handleViewCustomer = async (customer) => {
    try {
      setViewingCustomer(customer)
      setCustomerDetails(null)
      setShowCustomerDetailsModal(true)
      const response = await apiGet(`/api/customers/${customer.id}/history`)
      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`)
      }
      const data = await response.json()
      setCustomerDetails(data)
    } catch (error) {
      console.error('Error fetching customer history:', error)
      showError(`Error fetching customer history: ${error.message}`)
      setShowCustomerDetailsModal(false)
    }
  }

  const handleSaveCustomer = async () => {
    if (!customerFormData.mobile || !customerFormData.firstName) {
      showWarning('Mobile and First Name are required')
      return
    }

    try {
      // Normalize mobile: strip spaces and a leading "+", then strip a leading
      // "91" only when the total length is exactly 12 (the country-code form).
      // This preserves real 10-digit numbers that happen to start with 91.
      let cleanMobile = customerFormData.mobile.toString().trim().replace(/\s+/g, '')
      cleanMobile = cleanMobile.replace(/^\+/, '')
      if (cleanMobile.length === 12 && cleanMobile.startsWith('91')) {
        cleanMobile = cleanMobile.slice(2)
      }

      if (!/^\d{10}$/.test(cleanMobile)) {
        showWarning('Please enter a valid 10-digit mobile number')
        return
      }

      const url = editingCustomer 
        ? `${API_BASE_URL}/api/customers/${editingCustomer.id}`
        : `${API_BASE_URL}/api/customers`
      const method = editingCustomer ? 'PUT' : 'POST'

      const requestBody = {
        mobile: cleanMobile,
        firstName: customerFormData.firstName.trim(),
        lastName: (customerFormData.lastName || '').trim(),
        email: (customerFormData.email || '').trim(),
        source: customerFormData.source || 'Walk-in',
        gender: customerFormData.gender || '',
        dobRange: customerFormData.dobRange || '',
        whatsappConsent: customerFormData.whatsappConsent === true,
      }

      // Only include dob if it's provided and not empty
      // Ensure date is in YYYY-MM-DD format
      if (customerFormData.dob) {
        // If date is in DD-MM-YYYY format, convert it
        let dobValue = customerFormData.dob
        if (dobValue.includes('-') && dobValue.split('-')[0].length === 2) {
          // Assume DD-MM-YYYY format, convert to YYYY-MM-DD
          const parts = dobValue.split('-')
          if (parts.length === 3) {
            dobValue = `${parts[2]}-${parts[1]}-${parts[0]}`
          }
        }
        requestBody.dob = dobValue
      }

      console.log('Sending request to:', url)
      console.log('Request method:', method)
      console.log('Request body:', requestBody)

      const response = editingCustomer 
        ? await apiPut(url.replace(API_BASE_URL, ''), requestBody)
        : await apiPost(url.replace(API_BASE_URL, ''), requestBody)

      console.log('Response status:', response.status)
      console.log('Response ok:', response.ok)

      if (response.ok) {
        const data = await response.json()
        const isEdit = !!editingCustomer
        fetchCustomers()
        setShowCustomerModal(false)
        setEditingCustomer(null)
        setCustomerFormData({
          mobile: '',
          firstName: '',
          lastName: '',
          email: '',
          source: 'Walk-in',
          gender: '',
          dob: '',
          dobRange: '',
          whatsappConsent: false,
        })
        if (!isEdit && data.created === false) {
          showWarning(`Customer already exists — ${data.customerName || data.message}`)
        } else {
          showSuccess(data.message || (isEdit ? 'Customer updated successfully!' : 'Customer added successfully!'))
        }
      } else {
        let errorData
        try {
          errorData = await response.json()
        } catch (e) {
          errorData = { error: `HTTP ${response.status}: ${response.statusText}` }
        }
        console.error('Error response:', errorData)
        showError(errorData.error || `Failed to save customer (Status: ${response.status})`)
      }
    } catch (error) {
      console.error('Error saving customer:', error)
      console.error('Error details:', {
        name: error.name,
        message: error.message,
        stack: error.stack
      })
      showError(`Error saving customer: ${error.message}. Please check if the backend server is running.`)
    }
  }

  const handleImportFile = (e) => {
    const file = e.target.files[0]
    if (!file) return

    const reader = new FileReader()
    reader.onload = async (event) => {
      try {
        const text = event.target.result
        const lines = text.split('\n')
        const headers = lines[0].split(',').map(h => h.trim())
        
        // Skip header row and process data
        for (let i = 1; i < lines.length; i++) {
          if (!lines[i].trim()) continue
          const values = lines[i].split(',').map(v => v.trim())
          const customerData = {
            mobile: values[0] || '',
            first_name: values[1] || '',
            last_name: values[2] || '',
            email: values[3] || '',
            source: values[4] || 'Walk-in',
            gender: values[5] || '',
            dob_range: values[6] || '',
          }

          if (customerData.mobile && customerData.first_name) {
            try {
              await apiPost('/api/customers', customerData)
            } catch (err) {
              console.error(`Error importing customer ${i}:`, err)
            }
          }
        }
        
        showSuccess('Customers imported successfully!')
        setShowImportModal(false)
        fetchCustomers()
      } catch (error) {
        console.error('Error processing import file:', error)
        showError('Error processing import file. Please check the format and try again.')
      }
    }
    reader.readAsText(file)
  }

  const handleDelete = async (customerId) => {
    if (!window.confirm('Are you sure you want to delete this customer?')) {
      return
    }
    try {
      const response = await apiDelete(`/api/customers/${customerId}`)
      
      if (response.ok) {
        const data = await response.json()
        showSuccess(data.message || 'Customer deleted successfully')
        fetchCustomers() // Refresh the list
      } else {
        const errorData = await response.json().catch(() => ({ error: 'Unknown error' }))
        showError(errorData.error || `Failed to delete customer (Status: ${response.status})`)
      }
    } catch (error) {
      console.error('Error deleting customer:', error)
      showError(`Error deleting customer: ${error.message}. Please check if the backend server is running.`)
    }
  }

  const handleMergeToggle = (customerId) => {
    setSelectedForMerge(prev => {
      if (prev.includes(customerId)) {
        return prev.filter(id => id !== customerId)
      }
      if (prev.length >= 2) return prev
      return [...prev, customerId]
    })
  }

  const handleMergePreview = async () => {
    if (selectedForMerge.length !== 2) return
    setMergeLoading(true)
    try {
      const response = await apiPost('/api/customers/merge/preview', {
        primary_id: selectedForMerge[0],
        secondary_id: selectedForMerge[1]
      })
      if (response.ok) {
        const data = await response.json()
        setMergePreview(data)
        setShowMergePreviewModal(true)
      } else {
        const err = await response.json()
        showError(err.error || 'Failed to preview merge')
      }
    } catch (error) {
      showError('Error previewing merge: ' + error.message)
    } finally {
      setMergeLoading(false)
    }
  }

  const handleSwapMerge = () => {
    if (!mergePreview) return
    setMergePreview({
      ...mergePreview,
      primary: mergePreview.secondary,
      secondary: mergePreview.primary,
      primaryRecords: mergePreview.secondaryRecords,
      secondaryRecords: mergePreview.primaryRecords,
    })
  }

  const handleExecuteMerge = async () => {
    if (!mergePreview) return
    if (!window.confirm('This merge cannot be undone. All records from the secondary customer will be moved to the primary customer. Continue?')) {
      return
    }
    setMergeLoading(true)
    try {
      const response = await apiPost('/api/customers/merge/execute', {
        primary_id: mergePreview.primary.id,
        secondary_id: mergePreview.secondary.id
      })
      if (response.ok) {
        const data = await response.json()
        showSuccess(data.message || 'Customers merged successfully')
        setShowMergePreviewModal(false)
        setMergeMode(false)
        setSelectedForMerge([])
        setMergePreview(null)
        fetchCustomers()
      } else {
        const err = await response.json()
        showError(err.error || 'Failed to merge customers')
      }
    } catch (error) {
      showError('Error merging customers: ' + error.message)
    } finally {
      setMergeLoading(false)
    }
  }

  return (
    <PageTransition>
      <div className="customer-list-page">
      <div className="customer-list-container">
        {/* Customer List Card */}
        <div className="customer-list-card">
          <h2 className="card-title">Customer List</h2>

          {/* Action Buttons */}
          <div className="action-buttons">
            <button className="action-btn download-btn" onClick={handleDownloadClients}>
              Download Clients
            </button>
            <button className="action-btn manage-btn" onClick={handleManageSources}>
              Filter Customers
              {getActiveFilterCount() > 0 && (
                <span className="filter-badge">({getActiveFilterCount()})</span>
              )}
            </button>
            <button className="action-btn import-btn" onClick={handleImportCustomer}>Import Customer</button>
            <button className="action-btn add-btn" onClick={handleAddCustomer}>Add Customer</button>
            {(user?.role === 'owner' || user?.role === 'manager') && (
              <button
                className={`action-btn ${mergeMode ? 'merge-active-btn' : 'merge-btn'}`}
                onClick={() => {
                  setMergeMode(!mergeMode)
                  setSelectedForMerge([])
                  setSelectedCustomerIds(new Set())
                }}
              >
                {mergeMode ? 'Cancel Merge' : 'Merge Customers'}
              </button>
            )}
          </div>

          {/* Merge Action Bar */}
          {mergeMode && selectedForMerge.length === 2 && (
            <div className="merge-action-bar">
              <span>2 customers selected for merge</span>
              <button className="btn-save" onClick={handleMergePreview} disabled={mergeLoading}>
                {mergeLoading ? 'Loading...' : 'Preview Merge'}
              </button>
            </div>
          )}
          {mergeMode && selectedForMerge.length < 2 && (
            <div className="merge-action-bar merge-hint">
              <span>Select 2 customers to merge ({selectedForMerge.length}/2 selected)</span>
            </div>
          )}

          {!mergeMode && selectedCustomerIds.size > 0 && (
            <div className="bulk-consent-action-bar">
              <div>
                <strong>{selectedCustomerIds.size} selected</strong>
                <span>Consent changes apply only to the currently selected branch.</span>
              </div>
              {canManageWhatsappConsent ? (
                <div className="bulk-consent-actions">
                  <button
                    type="button"
                    className="bulk-consent-btn grant"
                    onClick={() => openBulkConsentModal(true)}
                  >
                    <FaCheckSquare /> Mark WhatsApp Consent
                  </button>
                  <button
                    type="button"
                    className="bulk-consent-btn revoke"
                    onClick={() => openBulkConsentModal(false)}
                  >
                    <FaBan /> Revoke Consent
                  </button>
                </div>
              ) : (
                <span className="bulk-consent-restricted">Manager or owner approval is required.</span>
              )}
            </div>
          )}

          {/* Search Bar */}
          <div className="search-section">
            <input
              type="text"
              className="search-input"
              placeholder="Search customer"
              value={searchQuery}
              onChange={handleSearch}
            />
          </div>

          {/* Customer Table */}
          <div className="table-wrapper">
            <table className="customer-table">
              <thead>
                <tr>
                  <th className="customer-select-column">
                    {mergeMode ? 'Select' : (
                      <input
                        type="checkbox"
                        checked={allVisibleCustomersSelected}
                        onChange={toggleVisibleCustomers}
                        aria-label="Select all customers on this page"
                      />
                    )}
                  </th>
                  <th>No.</th>
                  <th>Mobile</th>
                  <th>First Name</th>
                  <th>Last Name</th>
                  <th>Source</th>
                  <th>Gender</th>
                <th>DOB Range</th>
                <th>Visits</th>
                <th>Total Spent</th>
                <th>Last Visit</th>
                <th>Referral Code</th>
                <th>WhatsApp</th>
                <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr>
                    <td colSpan={14} style={{ padding: 0, border: 'none' }}>
                      <TableSkeleton rows={10} columns={14} />
                    </td>
                  </tr>
                ) : customers.length === 0 ? (
                  <tr>
                    <td colSpan={14} style={{ padding: 0, border: 'none' }}>
                      {searchQuery ? (
                        <EmptySearch searchQuery={searchQuery} message="Try adjusting your search query." />
                      ) : (
                        <EmptyCustomers onAddCustomer={handleAddCustomer} />
                      )}
                    </td>
                  </tr>
                ) : (
                  customers.map((customer, index) => (
                    <tr
                      key={customer.id}
                      className={`${selectedForMerge.includes(customer.id) ? 'merge-selected-row' : ''} ${selectedCustomerIds.has(customer.id) ? 'bulk-selected-row' : ''}`.trim()}
                    >
                      <td className="customer-select-column">
                        {mergeMode ? (
                          <input
                            type="checkbox"
                            checked={selectedForMerge.includes(customer.id)}
                            disabled={selectedForMerge.length >= 2 && !selectedForMerge.includes(customer.id)}
                            onChange={() => handleMergeToggle(customer.id)}
                          />
                        ) : (
                          <input
                            type="checkbox"
                            checked={selectedCustomerIds.has(customer.id)}
                            onChange={() => toggleBulkCustomer(customer.id)}
                            aria-label={`Select ${customer.firstName || 'customer'}`}
                          />
                        )}
                      </td>
                      <td>{(currentPage - 1) * 10 + index + 1}</td>
                      <td>+91 {customer.mobile}</td>
                      <td>{customer.firstName}</td>
                      <td>{customer.lastName || '-'}</td>
                      <td>
                        <span className="source-badge">{customer.source || 'Walk-in'}</span>
                      </td>
                      <td>{customer.gender || '-'}</td>
                      <td>{customer.dobRange || '-'}</td>
                      <td>{customer.totalVisits || 0}</td>
                      <td>₹{parseFloat(customer.totalRevenue || 0).toLocaleString('en-IN')}</td>
                      <td>{customer.lastVisit ? new Date(customer.lastVisit).toLocaleDateString('en-IN') : '-'}</td>
                      <td>
                        <div className="referral-code-cell">
                          <span>{customer.referralCode || '-'}</span>
                          {customer.referralCode && (
                            <button
                              className="copy-btn"
                              onClick={() => copyReferralCode(customer.referralCode)}
                            >
                              Copy
                            </button>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className={`consent-status ${customer.whatsappConsent ? 'consented' : 'not-consented'}`}>
                          {customer.whatsappConsent ? 'Opted in' : 'Not opted in'}
                        </span>
                      </td>
                      <td>
                        <div className="action-icons">
                          <button 
                            className="icon-btn view-btn" 
                            title="View"
                            onClick={() => handleViewCustomer(customer)}
                          >
                            <FaClipboard />
                          </button>
                          <button 
                            className="icon-btn edit-btn" 
                            title="Edit"
                            onClick={() => handleEditCustomer(customer)}
                          >
                            <FaEdit />
                          </button>
                          <button
                            className="icon-btn delete-btn"
                            title="Delete"
                            onClick={() => handleDelete(customer.id)}
                          >
                            <FaTrash />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="pagination">
            <button
              className="page-btn"
              onClick={() => setCurrentPage(1)}
              disabled={currentPage === 1 || loading}
            >
              First
            </button>
            <button
              className="page-btn"
              onClick={() => setCurrentPage((prev) => Math.max(1, prev - 1))}
              disabled={currentPage === 1 || loading}
            >
              Previous
            </button>
            <button className="page-btn active">
              Page {currentPage} of {totalPages} ({totalCustomers} total)
            </button>
            <button
              className="page-btn"
              onClick={() => setCurrentPage((prev) => Math.min(totalPages, prev + 1))}
              disabled={currentPage >= totalPages || loading}
            >
              Next
            </button>
            <button
              className="page-btn"
              onClick={() => setCurrentPage(totalPages)}
              disabled={currentPage >= totalPages || loading}
            >
              Last
            </button>
          </div>
        </div>
      </div>

      {showBulkConsentModal && (
        <div className="modal-overlay" onClick={() => !bulkConsentSaving && setShowBulkConsentModal(false)}>
          <div className="modal-content bulk-consent-modal" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>{bulkConsentValue ? 'Mark WhatsApp Consent' : 'Revoke WhatsApp Consent'}</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowBulkConsentModal(false)}
                disabled={bulkConsentSaving}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>

            <div className="bulk-consent-warning">
              Only mark customers who have explicitly agreed to receive WhatsApp messages from Priyanka Nature Cure.
            </div>
            <p className="bulk-consent-selection-count">
              This change will be requested for <strong>{selectedCustomerIds.size}</strong> selected customers.
            </p>

            <div className="form-group">
              <label>Consent source *</label>
              <CompactSelect
                className="form-select"
                value={bulkConsentForm.source}
                onChange={(value) => setBulkConsentForm(current => ({ ...current, source: value }))}
                options={WHATSAPP_CONSENT_SOURCE_OPTIONS}
                placeholder="Select documented source"
              />
            </div>

            <div className="form-group">
              <label>Audit note (Optional)</label>
              <textarea
                value={bulkConsentForm.note}
                maxLength={500}
                rows={3}
                onChange={(event) => setBulkConsentForm(current => ({
                  ...current,
                  note: event.target.value,
                }))}
                placeholder="Add where or when this consent was confirmed"
              />
              <small>{bulkConsentForm.note.length}/500</small>
            </div>

            <label className="bulk-consent-confirmation">
              <input
                type="checkbox"
                checked={bulkConsentForm.confirmed}
                onChange={(event) => setBulkConsentForm(current => ({
                  ...current,
                  confirmed: event.target.checked,
                }))}
              />
              <span>
                {bulkConsentValue
                  ? 'I confirm each selected customer explicitly agreed to receive WhatsApp messages.'
                  : 'I confirm each selected customer has withdrawn or no longer has WhatsApp consent.'}
              </span>
            </label>

            <div className="modal-actions">
              <button
                type="button"
                className="btn-cancel"
                onClick={() => setShowBulkConsentModal(false)}
                disabled={bulkConsentSaving}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn-save"
                onClick={submitBulkConsent}
                disabled={bulkConsentSaving || !bulkConsentForm.confirmed || !bulkConsentForm.source}
              >
                {bulkConsentSaving
                  ? 'Saving...'
                  : bulkConsentValue ? 'Confirm Consent' : 'Confirm Revocation'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Add/Edit Customer Modal */}
      {showCustomerModal && (
        <div className="modal-overlay" onClick={() => setShowCustomerModal(false)}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>{editingCustomer ? 'Edit Customer' : 'Add Customer'}</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowCustomerModal(false)}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>
            <div className="form-group">
              <label>Mobile *</label>
              <input
                type="text"
                value={customerFormData.mobile}
                onChange={(e) => setCustomerFormData({ ...customerFormData, mobile: e.target.value })}
                placeholder="9876543210"
                required
              />
            </div>
            <div className="form-group">
              <label>First Name *</label>
              <input
                type="text"
                value={customerFormData.firstName}
                onChange={(e) => setCustomerFormData({ ...customerFormData, firstName: e.target.value })}
                required
              />
            </div>
            <div className="form-group">
              <label>Last Name</label>
              <input
                type="text"
                value={customerFormData.lastName}
                onChange={(e) => setCustomerFormData({ ...customerFormData, lastName: e.target.value })}
              />
            </div>
            <div className="form-group">
              <label>Email</label>
              <input
                type="email"
                value={customerFormData.email}
                onChange={(e) => setCustomerFormData({ ...customerFormData, email: e.target.value })}
              />
            </div>
            <div className="form-group">
              <label>Source</label>
              <CompactSelect
                className="form-select"
                value={customerFormData.source}
                onChange={(v) => setCustomerFormData({ ...customerFormData, source: v })}
                options={SOURCE_OPTIONS.filter(o => o.value !== 'Website')}
                placeholder="Select source"
              />
            </div>
            <div className="form-group">
              <label>Gender</label>
              <CompactSelect
                className="form-select"
                value={customerFormData.gender}
                onChange={(v) => setCustomerFormData({ ...customerFormData, gender: v })}
                options={GENDER_OPTIONS}
                placeholder="Select Gender"
              />
            </div>
            <div className="form-group">
              <label>DOB Range</label>
              <CompactSelect
                className="form-select"
                value={customerFormData.dobRange}
                onChange={(v) => setCustomerFormData({ ...customerFormData, dobRange: v })}
                options={DOB_RANGE_OPTIONS}
                placeholder="Select Range"
              />
            </div>
            <div className="form-group">
              <label>Date of Birth</label>
              <DatePicker
                selected={customerFormData.dob ? new Date(customerFormData.dob) : null}
                onChange={(date) => setCustomerFormData({ ...customerFormData, dob: date ? date.toISOString().split('T')[0] : '' })}
                dateFormat="dd/MM/yyyy"
                placeholderText="Select date of birth"
                showYearDropdown
                scrollableYearDropdown
                yearDropdownItemNumber={100}
                maxDate={new Date()}
              />
            </div>
            <div className="form-group customer-consent-field">
              <label className="customer-consent-control">
                <input
                  type="checkbox"
                  checked={customerFormData.whatsappConsent === true}
                  onChange={(e) => setCustomerFormData({
                    ...customerFormData,
                    whatsappConsent: e.target.checked,
                  })}
                />
                <span>Customer agrees to receive WhatsApp messages from Priyanka Nature Cure</span>
              </label>
              <p>Only select this after the customer has explicitly agreed.</p>
            </div>
            <div className="modal-actions">
              <button className="btn-cancel" onClick={() => setShowCustomerModal(false)}>Cancel</button>
              <button className="btn-save" onClick={handleSaveCustomer}>Save</button>
            </div>
          </div>
        </div>
      )}

      {/* Filter Customers Modal */}
      {showSourcesModal && (
        <div className="modal-overlay" onClick={() => setShowSourcesModal(false)}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>Filter Customers</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowSourcesModal(false)}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>
            <div className="filter-form">
              <div className="form-group">
                <label>Source</label>
                <CompactSelect
                  className="form-select"
                  value={filters.source}
                  onChange={(v) => setFilters({ ...filters, source: v })}
                  options={[{ value: '', label: 'All Sources' }, ...SOURCE_OPTIONS]}
                  placeholder="All Sources"
                />
              </div>
              <div className="form-group">
                <label>Gender</label>
                <CompactSelect
                  className="form-select"
                  value={filters.gender}
                  onChange={(v) => setFilters({ ...filters, gender: v })}
                  options={[{ value: '', label: 'All Genders' }, ...GENDER_OPTIONS]}
                  placeholder="All Genders"
                />
              </div>
              <div className="form-group">
                <label>Date of Birth Range</label>
                <CompactSelect
                  className="form-select"
                  value={filters.dobRange}
                  onChange={(v) => setFilters({ ...filters, dobRange: v })}
                  options={[{ value: '', label: 'All Ranges' }, ...DOB_RANGE_OPTIONS]}
                  placeholder="All Ranges"
                />
              </div>
              <div className="form-group">
                <label>Visit Timeframe</label>
                <CompactSelect
                  className="form-select"
                  value={filters.visitRange}
                  onChange={(v) => setFilters({ ...filters, visitRange: v })}
                  options={[{ value: '', label: 'All Timeframes' }, ...VISIT_RANGE_OPTIONS]}
                  placeholder="All Timeframes"
                />
              </div>
              <div className="form-group">
                <label>Customer Segment</label>
                <CompactSelect
                  className="form-select"
                  value={filters.segment}
                  onChange={(v) => setFilters({ ...filters, segment: v })}
                  options={[{ value: '', label: 'All Customers' }, ...CUSTOMER_SEGMENT_OPTIONS]}
                  placeholder="All Customers"
                />
              </div>
            </div>
            <div className="modal-actions">
              <button className="btn-cancel" onClick={handleClearFilters}>Clear Filters</button>
              <button className="btn-save" onClick={handleApplyFilters}>Apply Filters</button>
            </div>
          </div>
        </div>
      )}

      {/* Import Customer Modal */}
      {showImportModal && (
        <div className="modal-overlay" onClick={() => setShowImportModal(false)}>
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>Import Customers</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowImportModal(false)}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>
            <div className="import-instructions">
              <p>Upload a CSV file with the following columns:</p>
              <ul>
                <li>Mobile (required)</li>
                <li>First Name (required)</li>
                <li>Last Name</li>
                <li>Email</li>
                <li>Source</li>
                <li>Gender</li>
                <li>DOB Range</li>
              </ul>
            </div>
            <div className="form-group">
              <label>Select CSV File</label>
              <input
                type="file"
                accept=".csv"
                onChange={handleImportFile}
              />
            </div>
            <div className="modal-actions">
              <button className="btn-cancel" onClick={() => setShowImportModal(false)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {/* Customer Details Modal */}
      {showCustomerDetailsModal && viewingCustomer && (
        <div className="modal-overlay" onClick={() => setShowCustomerDetailsModal(false)}>
          <div className="modal-content customer-history-modal" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>Customer History</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowCustomerDetailsModal(false)}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>
            {!customerDetails ? (
              <div className="empty-message">Loading history...</div>
            ) : (
              <>
                <div className="customer-history-summary">
                  <div>
                    <span>Customer</span>
                    <strong>{customerDetails.customer?.name || `${viewingCustomer.firstName} ${viewingCustomer.lastName}`}</strong>
                  </div>
                  <div>
                    <span>Visits</span>
                    <strong>{customerDetails.summary?.visit_count || 0}</strong>
                  </div>
                  <div>
                    <span>Total Spent</span>
                    <strong>₹{parseFloat(customerDetails.summary?.total_revenue || 0).toLocaleString('en-IN')}</strong>
                  </div>
                  <div>
                    <span>Services Used</span>
                    <strong>{customerDetails.summary?.service_count || 0}</strong>
                  </div>
                  <div>
                    <span>WhatsApp Consent</span>
                    <strong className={
                      (customerDetails.customer?.whatsappConsent ?? viewingCustomer.whatsappConsent)
                        ? 'consent-text-enabled'
                        : 'consent-text-disabled'
                    }>
                      {(customerDetails.customer?.whatsappConsent ?? viewingCustomer.whatsappConsent)
                        ? 'Opted in'
                        : 'Not opted in'}
                    </strong>
                  </div>
                </div>

                <div className="customer-history-section">
                  <h3>Service Preferences & Recommendations</h3>
                  <div className="customer-preference-cards">
                    <div>
                      <span>Preferred Service</span>
                      <strong>{customerDetails.preferences?.preferred_service?.name || '-'}</strong>
                    </div>
                    <div>
                      <span>Preferred Category</span>
                      <strong>{customerDetails.preferences?.preferred_category?.name || '-'}</strong>
                    </div>
                    <div>
                      <span>Visit Pattern</span>
                      <strong>
                        {customerDetails.preferences?.average_visit_gap_days
                          ? `${customerDetails.preferences.average_visit_gap_days} days avg`
                          : `${customerDetails.summary?.visit_count || 0} visits`}
                      </strong>
                    </div>
                  </div>

                  <div className="customer-recommendation-list">
                    {(customerDetails.recommendations || []).map((recommendation, index) => (
                      <div className={`customer-recommendation-row priority-${recommendation.priority || 'medium'}`} key={`${recommendation.title}-${index}`}>
                        <div>
                          <span>{recommendation.category || recommendation.type || 'Preference'}</span>
                          <strong>{recommendation.title}</strong>
                          <p>{recommendation.reason}</p>
                        </div>
                        <em>{recommendation.confidence || 0}% match</em>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="customer-history-section">
                  <h3>Services Used</h3>
                  {(customerDetails.services || []).length === 0 ? (
                    <p className="empty-message">No service history yet.</p>
                  ) : (
                    <div className="service-history-list">
                      {customerDetails.services.map(service => (
                        <div className="service-history-row" key={service.name}>
                          <span>{service.name}</span>
                          <strong>{service.count} visits - ₹{parseFloat(service.revenue || 0).toLocaleString('en-IN')}</strong>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="customer-history-section">
                  <h3>Visit History</h3>
                  <div className="table-wrapper">
                    <table className="customer-table">
                      <thead>
                        <tr>
                          <th>Date</th>
                          <th>Bill</th>
                          <th>Items</th>
                          <th>Payment</th>
                          <th>Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(customerDetails.visits || []).length === 0 ? (
                          <tr>
                            <td colSpan="5" className="empty-message">No visits recorded.</td>
                          </tr>
                        ) : (
                          customerDetails.visits.map(visit => (
                            <tr key={visit.bill_id}>
                              <td>{visit.bill_date ? new Date(visit.bill_date).toLocaleDateString('en-IN') : '-'}</td>
                              <td>{visit.bill_number}</td>
                              <td>{(visit.items || []).map(item => item.name).join(', ') || '-'}</td>
                              <td>{visit.payment_mode || '-'}</td>
                              <td>₹{parseFloat(visit.final_amount || 0).toLocaleString('en-IN')}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}
            <div className="modal-actions">
              <button className="btn-cancel" onClick={() => setShowCustomerDetailsModal(false)}>Close</button>
            </div>
          </div>
        </div>
      )}

      {/* Merge Preview Modal */}
      {showMergePreviewModal && mergePreview && (
        <div className="modal-overlay" onClick={() => setShowMergePreviewModal(false)}>
          <div className="modal-content merge-preview-modal" onClick={(e) => e.stopPropagation()}>
            <div className="std-modal-header">
              <h2>Merge Customers Preview</h2>
              <button
                type="button"
                className="modal-close-btn"
                onClick={() => setShowMergePreviewModal(false)}
                aria-label="Close"
              >
                <FaTimes />
              </button>
            </div>

            <div className="merge-comparison">
              <div className="merge-card merge-primary">
                <h3>Primary (Keep)</h3>
                <div className="merge-card-details">
                  <p><strong>Name:</strong> {mergePreview.primary.firstName} {mergePreview.primary.lastName}</p>
                  <p><strong>Mobile:</strong> +91 {mergePreview.primary.mobile}</p>
                  <p><strong>Email:</strong> {mergePreview.primary.email || '-'}</p>
                  <p><strong>Visits:</strong> {mergePreview.primary.totalVisits}</p>
                  <p><strong>Total Spent:</strong> ₹{mergePreview.primary.totalSpent?.toLocaleString('en-IN')}</p>
                  <p><strong>Records:</strong> {Object.values(mergePreview.primaryRecords).reduce((a, b) => a + b, 0)}</p>
                </div>
              </div>

              <button className="merge-swap-btn" onClick={handleSwapMerge} title="Swap primary and secondary">
                ⇄
              </button>

              <div className="merge-card merge-secondary">
                <h3>Secondary (Merge Into Primary)</h3>
                <div className="merge-card-details">
                  <p><strong>Name:</strong> {mergePreview.secondary.firstName} {mergePreview.secondary.lastName}</p>
                  <p><strong>Mobile:</strong> +91 {mergePreview.secondary.mobile}</p>
                  <p><strong>Email:</strong> {mergePreview.secondary.email || '-'}</p>
                  <p><strong>Visits:</strong> {mergePreview.secondary.totalVisits}</p>
                  <p><strong>Total Spent:</strong> ₹{mergePreview.secondary.totalSpent?.toLocaleString('en-IN')}</p>
                  <p><strong>Records:</strong> {Object.values(mergePreview.secondaryRecords).reduce((a, b) => a + b, 0)}</p>
                </div>
              </div>
            </div>

            <div className="merge-records-summary">
              <h4>Records to move from secondary to primary:</h4>
              <table className="merge-stats-table">
                <tbody>
                  {Object.entries(mergePreview.secondaryRecords).map(([key, count]) => (
                    count > 0 && (
                      <tr key={key}>
                        <td>{key.replace(/([A-Z])/g, ' $1').replace(/^./, s => s.toUpperCase())}</td>
                        <td>{count}</td>
                      </tr>
                    )
                  ))}
                  {Object.values(mergePreview.secondaryRecords).every(v => v === 0) && (
                    <tr><td colSpan="2">No records to move</td></tr>
                  )}
                </tbody>
              </table>
            </div>

            <div className="merge-warning">
              This action cannot be undone. The secondary customer's mobile ({mergePreview.secondary.mobile}) will be saved as a secondary mobile on the primary customer. All records will be moved to the primary customer.
            </div>

            <div className="modal-actions">
              <button className="btn-cancel" onClick={() => setShowMergePreviewModal(false)}>Cancel</button>
              <button className="btn-save merge-confirm-btn" onClick={handleExecuteMerge} disabled={mergeLoading}>
                {mergeLoading ? 'Merging...' : 'Confirm Merge'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
    </PageTransition>
  )
}

export default CustomerList

