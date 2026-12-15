import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const readSource = relativePath => readFile(new URL(relativePath, import.meta.url), 'utf8')

test('branch password settings are restricted to the Owner UI', async () => {
  const app = await readSource('../src/App.jsx')
  const settings = await readSource('../src/components/Settings.jsx')

  assert.match(app, /activePage === 'branch-staff-password'/)
  assert.match(app, /<RequireRole roles=\{\['owner'\]\}>[\s\S]*<BranchStaffPasswordSettings/)
  assert.match(settings, /if \(isOwner\)[\s\S]*title: 'Branch Staff Password'/)
})

test('branch password form verifies the Owner and never loads a password value', async () => {
  const source = await readSource('../src/components/BranchStaffPasswordSettings.jsx')

  assert.match(source, /owner_password: form\.ownerPassword/)
  assert.match(source, /confirm_password: form\.confirmPassword/)
  assert.match(source, /staff-login-password-status/)
  assert.match(source, /password_configured/)
  assert.doesNotMatch(source, /staff_login_password_hash/)
  assert.doesNotMatch(source, /value=\{selectedBranch\?\.password/)
})
