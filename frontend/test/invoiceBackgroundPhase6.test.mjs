import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const src = path.resolve(here, '..', 'src')

const signatureSource = fs.readFileSync(
  path.join(src, 'components', 'SignatureSection.jsx'),
  'utf8',
)
const statusSource = fs.readFileSync(
  path.join(src, 'utils', 'invoiceWhatsAppStatus.js'),
  'utf8',
)

test('invoice finalization automatically hands pending work to the authenticated processor', () => {
  assert.match(signatureSource, /\/whatsapp-invoice\/process/)
  assert.match(signatureSource, /\['pending', 'processing'\]/)
  assert.match(signatureSource, /void processQueuedInvoice/)
})

test('no invoice worker secret is exposed to browser code', () => {
  assert.doesNotMatch(signatureSource, /WORKER_SECRET|worker_secret|CRON_SECRET/)
  assert.doesNotMatch(signatureSource, /Authorization:\s*['"]Bearer/)
})

test('ambiguous invoice delivery state is presented as an issue, not success', () => {
  assert.match(statusSource, /status === 'failed' \|\| status === 'unknown'/)
  assert.match(statusSource, /status === 'pending' \|\| status === 'processing'/)
})
