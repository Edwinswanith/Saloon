import React, { useEffect, useState } from 'react'
import { FaBuilding, FaCheckCircle, FaKey } from 'react-icons/fa'
import { apiGet, apiPut } from '../utils/api'
import { showError, showSuccess } from '../utils/toast.jsx'
import PasswordInput from './shared/PasswordInput'
import './BranchStaffPasswordSettings.css'

const EMPTY_FORM = {
  branchId: '',
  ownerPassword: '',
  password: '',
  confirmPassword: '',
}

const BranchStaffPasswordSettings = () => {
  const [branches, setBranches] = useState([])
  const [form, setForm] = useState(EMPTY_FORM)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let active = true

    const loadBranches = async () => {
      try {
        const response = await apiGet('/api/branches/staff-login-password-status')
        const data = await response.json()
        if (!response.ok) {
          throw new Error(data.error || 'Unable to load branch password settings')
        }
        if (active) {
          setBranches(Array.isArray(data.branches) ? data.branches : [])
        }
      } catch (error) {
        if (active) showError(error.message)
      } finally {
        if (active) setLoading(false)
      }
    }

    loadBranches()
    return () => { active = false }
  }, [])

  const selectedBranch = branches.find(branch => branch.id === form.branchId)

  const updateField = (event) => {
    const { name, value } = event.target
    setForm(current => ({ ...current, [name]: value }))
  }

  const handleSubmit = async (event) => {
    event.preventDefault()
    if (!form.branchId) {
      showError('Select a branch')
      return
    }
    if (form.password.length < 8) {
      showError('New password must be at least 8 characters long')
      return
    }
    if (form.password !== form.confirmPassword) {
      showError('New passwords do not match')
      return
    }

    setSaving(true)
    try {
      const response = await apiPut(
        `/api/branches/${form.branchId}/staff-login-password`,
        {
          owner_password: form.ownerPassword,
          password: form.password,
          confirm_password: form.confirmPassword,
        },
      )
      const data = await response.json()
      if (!response.ok) {
        throw new Error(data.error || 'Unable to update the branch password')
      }

      setBranches(current => current.map(branch => (
        branch.id === form.branchId
          ? { ...branch, password_configured: true }
          : branch
      )))
      setForm(current => ({
        ...EMPTY_FORM,
        branchId: current.branchId,
      }))
      showSuccess(`${data.branch.name} Staff login password updated`)
    } catch (error) {
      showError(error.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="branch-password-page">
      <div className="branch-password-header">
        <FaKey aria-hidden="true" />
        <div>
          <h1>Branch Staff Password</h1>
          <p>Owner access</p>
        </div>
      </div>

      <form className="branch-password-form" onSubmit={handleSubmit}>
        <div className="branch-password-field">
          <label htmlFor="branch-password-branch">Branch</label>
          <div className="branch-password-select-wrap">
            <FaBuilding aria-hidden="true" />
            <select
              id="branch-password-branch"
              name="branchId"
              value={form.branchId}
              onChange={updateField}
              disabled={loading || saving}
              required
            >
              <option value="">{loading ? 'Loading branches...' : 'Select branch'}</option>
              {branches.map(branch => (
                <option key={branch.id} value={branch.id}>{branch.name}</option>
              ))}
            </select>
          </div>
          {selectedBranch && (
            <span className="branch-password-status">
              <FaCheckCircle aria-hidden="true" />
              {selectedBranch.password_configured
                ? 'Shared Staff password configured'
                : 'Uses individual Staff passwords'}
            </span>
          )}
        </div>

        <div className="branch-password-field">
          <label htmlFor="owner-password">Current Owner password</label>
          <PasswordInput
            id="owner-password"
            name="ownerPassword"
            value={form.ownerPassword}
            onChange={updateField}
            className="branch-password-input"
            autoComplete="current-password"
            disabled={saving}
            required
          />
        </div>

        <div className="branch-password-grid">
          <div className="branch-password-field">
            <label htmlFor="new-branch-password">New Staff password</label>
            <PasswordInput
              id="new-branch-password"
              name="password"
              value={form.password}
              onChange={updateField}
              className="branch-password-input"
              autoComplete="new-password"
              minLength={8}
              maxLength={64}
              disabled={saving}
              required
            />
          </div>

          <div className="branch-password-field">
            <label htmlFor="confirm-branch-password">Confirm Staff password</label>
            <PasswordInput
              id="confirm-branch-password"
              name="confirmPassword"
              value={form.confirmPassword}
              onChange={updateField}
              className="branch-password-input"
              autoComplete="new-password"
              minLength={8}
              maxLength={64}
              disabled={saving}
              required
            />
          </div>
        </div>

        <button
          type="submit"
          className="branch-password-submit"
          disabled={loading || saving || !form.branchId}
        >
          <FaKey aria-hidden="true" />
          {saving ? 'Updating...' : 'Update Staff Password'}
        </button>
      </form>
    </div>
  )
}

export default BranchStaffPasswordSettings
