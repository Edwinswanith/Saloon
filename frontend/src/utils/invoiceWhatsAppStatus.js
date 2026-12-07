/**
 * Maps the `whatsapp_invoice` block returned by POST /api/bills/<id>/signature
 * to the CRM feedback to show. Raw reasons / Meta error codes are never surfaced.
 *
 * Returns 'success' | 'warning' | 'info' | null.
 */
const SUCCESS_STATUSES = new Set(['accepted', 'sent', 'delivered', 'read'])

export function classifyInvoiceWhatsAppResult(whatsappInvoice) {
  const status = whatsappInvoice && typeof whatsappInvoice === 'object'
    ? whatsappInvoice.status
    : null
  if (SUCCESS_STATUSES.has(status)) return 'success'
  if (status === 'failed' || status === 'unknown') return 'warning'
  if (status === 'pending' || status === 'processing') return 'info'
  if (status === 'skipped') return 'info'
  return null
}

export const INVOICE_WHATSAPP_MESSAGES = {
  success: {
    title: 'Invoice sent to WhatsApp',
    message: 'The invoice was finalized and sent successfully.',
  },
  warning: { message: 'Invoice finalized, but WhatsApp could not be sent.' },
  info: { message: 'Invoice finalized. WhatsApp delivery is being processed.' },
}

export const INVOICE_WHATSAPP_TOAST_DURATION_MS = 3500
