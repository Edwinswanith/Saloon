/**
 * Maps the `whatsapp_invoice` block returned by POST /api/bills/<id>/signature
 * to the CRM feedback to show. Raw reasons / Meta error codes are never surfaced.
 *
 * Returns 'success' | 'warning' | 'info' | null (null = show nothing, e.g. the
 * feature is disabled and the backend omitted the block, or the send is still pending).
 */
const SUCCESS_STATUSES = new Set(['accepted', 'sent', 'delivered', 'read'])

export function classifyInvoiceWhatsAppResult(whatsappInvoice) {
  const status = whatsappInvoice && typeof whatsappInvoice === 'object'
    ? whatsappInvoice.status
    : null
  if (SUCCESS_STATUSES.has(status)) return 'success'
  if (status === 'failed') return 'warning'
  if (status === 'skipped') return 'info'
  return null
}

export const INVOICE_WHATSAPP_MESSAGES = {
  success: {
    title: 'Invoice sent to WhatsApp',
    message: 'The invoice was finalized and sent successfully.',
  },
  warning: { message: 'Invoice finalized, but WhatsApp could not be sent.' },
  info: { message: 'Invoice finalized. WhatsApp was not sent.' },
}

export const INVOICE_WHATSAPP_TOAST_DURATION_MS = 3500
