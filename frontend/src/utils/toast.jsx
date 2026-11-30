/**
 * Toast Notification Utilities
 * Centralized wrapper for react-hot-toast
 * Use these instead of alert() for better UX
 */

import toast from 'react-hot-toast'
import { FaExclamationTriangle, FaInfoCircle } from 'react-icons/fa'
import {
  classifyInvoiceWhatsAppResult,
  INVOICE_WHATSAPP_MESSAGES,
  INVOICE_WHATSAPP_TOAST_DURATION_MS,
} from './invoiceWhatsAppStatus'

/**
 * Show success notification
 * @param {string} message - Success message to display
 * @param {object} options - Additional toast options
 */
export const showSuccess = (message, options = {}) => {
  return toast.success(message, {
    ...options,
    style: {
      background: '#f0fdf4',
      color: '#166534',
      border: '1px solid #86efac',
      ...options.style,
    },
  })
}

/**
 * Show error notification
 * @param {string} message - Error message to display
 * @param {object} options - Additional toast options
 */
export const showError = (message, options = {}) => {
  return toast.error(message, {
    ...options,
    style: {
      background: '#fef2f2',
      color: '#991b1b',
      border: '1px solid #fca5a5',
      ...options.style,
    },
  })
}

/**
 * Show warning notification
 * @param {string} message - Warning message to display
 * @param {object} options - Additional toast options
 */
export const showWarning = (message, options = {}) => {
  return toast.custom(
    (t) => (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '12px',
          background: '#fffbeb',
          color: '#92400e',
          border: '1px solid #fcd34d',
          padding: '12px 16px',
          borderRadius: '8px',
          boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)',
          ...options.style,
        }}
      >
        <FaExclamationTriangle size={20} color="#f59e0b" />
        <span>{message}</span>
      </div>
    ),
    {
      duration: options.duration || 4000,
      ...options,
    }
  )
}

/**
 * Show info notification
 * @param {string} message - Info message to display
 * @param {object} options - Additional toast options
 */
export const showInfo = (message, options = {}) => {
  return toast.custom(
    (t) => (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '12px',
          background: '#eff6ff',
          color: '#1e40af',
          border: '1px solid #93c5fd',
          padding: '12px 16px',
          borderRadius: '8px',
          boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)',
          ...options.style,
        }}
      >
        <FaInfoCircle size={20} color="#3b82f6" />
        <span>{message}</span>
      </div>
    ),
    {
      duration: options.duration || 4000,
      ...options,
    }
  )
}

/**
 * Show loading notification
 * @param {string} message - Loading message to display
 * @param {object} options - Additional toast options
 * @returns {string} Toast ID to dismiss later
 */
export const showLoading = (message, options = {}) => {
  return toast.loading(message, options)
}

/**
 * Dismiss a specific toast or all toasts
 * @param {string} toastId - Optional toast ID to dismiss specific toast
 */
export const dismissToast = (toastId) => {
  if (toastId) {
    toast.dismiss(toastId)
  } else {
    toast.dismiss()
  }
}

/**
 * Show promise-based toast (useful for async operations)
 * @param {Promise} promise - Promise to track
 * @param {object} messages - Messages for loading, success, and error states
 * @param {object} options - Additional toast options
 */
export const showPromise = (
  promise,
  messages = {
    loading: 'Loading...',
    success: 'Success!',
    error: 'Error occurred',
  },
  options = {}
) => {
  return toast.promise(promise, messages, options)
}

/**
 * Show confirmation toast with action button
 * @param {string} message - Confirmation message
 * @param {function} onConfirm - Callback when confirmed
 * @param {object} options - Additional toast options
 */
export const showConfirm = (message, onConfirm, options = {}) => {
  return toast(
    (t) => (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
        <span>{message}</span>
        <div style={{ display: 'flex', gap: '8px', justifyContent: 'flex-end' }}>
          <button
            onClick={() => {
              toast.dismiss(t.id)
            }}
            style={{
              padding: '6px 12px',
              border: '1px solid #d1d5db',
              borderRadius: '4px',
              background: '#fff',
              cursor: 'pointer',
            }}
          >
            Cancel
          </button>
          <button
            onClick={() => {
              onConfirm()
              toast.dismiss(t.id)
            }}
            style={{
              padding: '6px 12px',
              border: 'none',
              borderRadius: '4px',
              background: '#3b82f6',
              color: '#fff',
              cursor: 'pointer',
            }}
          >
            Confirm
          </button>
        </div>
      </div>
    ),
    {
      duration: 10000,
      ...options,
    }
  )
}

// Keys of finalization responses already announced in this page session, so a
// remount or repeated handler call for the same finalization never re-toasts.
const announcedInvoiceWhatsApp = new Set()

/**
 * Show the post-finalization WhatsApp feedback for a signature/skip response.
 * @param {object|undefined} whatsappInvoice - `whatsapp_invoice` from the response
 * @param {string} dedupeKey - stable per finalization (bill id + idempotency key)
 */
export const notifyInvoiceWhatsAppResult = (whatsappInvoice, dedupeKey) => {
  const kind = classifyInvoiceWhatsAppResult(whatsappInvoice)
  if (!kind || !dedupeKey || announcedInvoiceWhatsApp.has(dedupeKey)) return
  announcedInvoiceWhatsApp.add(dedupeKey)

  // A fixed toast id also makes react-hot-toast replace rather than stack.
  const options = {
    id: `invoice-whatsapp-${dedupeKey}`,
    duration: INVOICE_WHATSAPP_TOAST_DURATION_MS,
  }
  const copy = INVOICE_WHATSAPP_MESSAGES[kind]
  if (kind === 'success') {
    showSuccess(
      <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
        <strong style={{ fontSize: '14px' }}>{copy.title}</strong>
        <span style={{ fontSize: '13px' }}>{copy.message}</span>
      </div>,
      options
    )
  } else if (kind === 'warning') {
    showWarning(copy.message, options)
  } else {
    showInfo(copy.message, options)
  }
}

// Export the base toast for custom use cases
export default toast

