import React from 'react'
import {
  FaGift,
  FaShare,
  FaDownload,
  FaUsers,
  FaKey,
  FaLock,
  FaUserTie,
} from 'react-icons/fa'
import { useAuth } from '../contexts/AuthContext'
import './Settings.css'

const Settings = ({ setActivePage }) => {
  const { user, hasAnyRole } = useAuth()
  const isOwner = user && user.role === 'owner'
  const settingsOptions = [
    {
      id: 2,
      title: 'Referral Program',
      description: 'Set rewards and manage the customer referral program',
      icon: <FaShare />,
    },
    {
      id: 3,
      title: 'Tax',
      description: 'Customize tax groups and taxes that align with business needs',
      icon: <FaDownload />,
      requiresRole: ['owner'],
    },
    {
      id: 4,
      title: 'Manager',
      description: 'Manage your Managers',
      icon: <FaUserTie />,
      requiresRole: ['owner'],
    },
    {
      id: 6,
      title: 'Staff',
      description: 'Manage your Staff members',
      icon: <FaUsers />,
      requiresRole: ['manager', 'owner']
    },
  ]

  // Add Owner Settings option if user is owner
  if (isOwner) {
    settingsOptions.push({
      id: 5,
      title: 'Owner Settings',
      description: 'Update your email address and password',
      icon: <FaKey />,
    })
    settingsOptions.push({
      id: 7,
      title: 'Branch Staff Password',
      description: 'Set the shared Staff login password for a selected branch',
      icon: <FaLock />,
    })
  }

  return (
    <div className="settings-page">
      <div className="settings-container">
        {/* Main Heading */}
        <h2 className="main-heading">Settings</h2>

        {/* Settings Cards Grid */}
        <div className="settings-grid">
          {settingsOptions
            .filter((option) => !option.requiresRole || hasAnyRole(...option.requiresRole))
            .map((option) => (
            <div
              key={option.id}
              className="settings-card"
              onClick={() => {
                if (option.id === 2 && setActivePage) {
                  // Referral Program card clicked
                  setActivePage('referral-program')
                } else if (option.id === 3 && setActivePage) {
                  // Tax card clicked
                  setActivePage('tax')
                } else if (option.id === 4 && setActivePage) {
                  // Manager card clicked
                  setActivePage('manager')
                } else if (option.id === 5 && setActivePage) {
                  // Owner Settings card clicked
                  setActivePage('owner-settings')
                } else if (option.id === 6 && setActivePage) {
                  // Staff card clicked
                  setActivePage('staffs')
                } else if (option.id === 7 && setActivePage) {
                  setActivePage('branch-staff-password')
                }
                // Add other navigation handlers here for other options
              }}
              style={[2, 3, 4, 5, 6, 7].includes(option.id) ? { cursor: 'pointer' } : {}}
            >
              <div className="card-icon">{option.icon}</div>
              <h3 className="card-title">{option.title}</h3>
              <p className="card-description">{option.description}</p>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

export default Settings

