import React, { useState, useEffect } from 'react'
import Header from './Header'
import './Dashboard.css'
import { API_BASE_URL } from '../config'
import { useAuth } from '../contexts/AuthContext'
import { apiGet } from '../utils/api'
import DashboardStatsCards from './DashboardStatsCards'
import SalesInsights from './SalesInsights'
import {
  PieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
  ReferenceLine,
} from 'recharts'
import { PageTransition, StaggerContainer, StaggerItem, HoverScale } from './shared/PageTransition'
import { StatSkeleton, ChartSkeleton, TableSkeleton } from './shared/SkeletonLoaders'
import { EmptyTable } from './shared/EmptyStates'
import CompactSelect from './shared/CompactSelect'

const FILTER_OPTIONS = [
  { value: 'today', label: 'Today' },
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'week', label: 'This Week' },
  { value: 'month', label: 'This Month' },
  { value: 'year', label: 'This Year' },
]
import {
  FaCut,
  FaShoppingBag,
  FaBox,
  FaCrown,
  FaCreditCard,
  FaMobileAlt,
  FaMoneyBillWave,
  FaChartBar,
  FaBullseye,
  FaPhone,
  FaCalendar,
  FaCalendarCheck,
  FaCheckCircle,
  FaTimesCircle,
  FaCircle,
  FaInfoCircle,
  FaBell,
  FaStar,
  FaTrophy,
  FaMedal,
  FaDollarSign,
  FaCoins,
  FaHandSparkles,
  FaAward,
  FaClipboardList,
  FaUser,
  FaTimes,
  FaChartLine,
  FaArrowUp,
  FaArrowDown,
  FaMinus,
  FaExclamationCircle
} from 'react-icons/fa'

const ManagerOwnerDashboard = () => {
  const { currentBranch, user } = useAuth()
  const [activeTab, setActiveTab] = useState('staff')
  const [filter, setFilter] = useState('month')
  const [selectedYear, setSelectedYear] = useState(new Date().getFullYear())
  const [selectedMonth, setSelectedMonth] = useState(new Date().getMonth() + 1) // 1-12
  const [loading, setLoading] = useState(true)
  const [stats, setStats] = useState({
    totalTax: 0,
    grossRevenue: 0,
    avgBillValue: 0,
    transactions: 0,
    expenses: 0,
    cardFeeCollected: 0,
    totalCustomers: 0,
    newCustomers: 0,
    deletedBills: 0,
    deletedBillsAmount: 0,
  })
  const [financialOverview, setFinancialOverview] = useState(null)
  const [ownerFinancialDashboard, setOwnerFinancialDashboard] = useState(null)
  const [financeError, setFinanceError] = useState('')
  const [staffPerformance, setStaffPerformance] = useState([])
  const [topPerformer, setTopPerformer] = useState(null)
  const [staffLeaderboard, setStaffLeaderboard] = useState([])
  const [branchComparison, setBranchComparison] = useState([])
  const [revenueBreakdown, setRevenueBreakdown] = useState({
    service: { amount: 0, percentage: 0 },
    product: { amount: 0, percentage: 0 },
    package: { amount: 0, percentage: 0 },
    membership: { amount: 0, percentage: 0 },
  })
  const [paymentDistribution, setPaymentDistribution] = useState([])
  const [clientFunnel, setClientFunnel] = useState({
    newClients: 0,
    returningClients: 0,
    totalLeads: 0,
    contacted: 0,
    followups: 0,
    completed: 0,
    lost: 0,
  })
  const [alerts, setAlerts] = useState([])
  const [showStaffModal, setShowStaffModal] = useState(false)
  const [selectedStaff, setSelectedStaff] = useState(null)
  const [staffBillDetails, setStaffBillDetails] = useState(null)
  const [loadingStaffBills, setLoadingStaffBills] = useState(false)
  const [staffBillError, setStaffBillError] = useState('')
  const [clientSource, setClientSource] = useState([])
  const [showOfferingModal, setShowOfferingModal] = useState(false)
  const [selectedOffering, setSelectedOffering] = useState(null)
  const [offeringClients, setOfferingClients] = useState([])
  const [loadingOfferingClients, setLoadingOfferingClients] = useState(false)

  // Data cache with timestamp and params tracking
  const [dataCache, setDataCache] = useState({
    stats: null,
    sales: null,
    staff: null,
  })

  // Cache expiration time (5 minutes)
  const CACHE_EXPIRY_MS = 5 * 60 * 1000

  // Helper function to check if cache is valid
  const isCacheValid = (cacheEntry, currentParams) => {
    if (!cacheEntry) return false
    
    // Check if cache has expired
    const now = Date.now()
    if (now - cacheEntry.timestamp > CACHE_EXPIRY_MS) {
      return false
    }
    
    // Check if params match
    if (cacheEntry.params) {
      const cacheParams = cacheEntry.params
      const currentParamsStr = JSON.stringify(currentParams)
      const cacheParamsStr = JSON.stringify(cacheParams)
      if (currentParamsStr !== cacheParamsStr) {
        return false
      }
    }
    
    return true
  }

  // Helper function to get cache key params
  const getCacheParams = () => {
    return {
      filter,
      selectedYear,
      selectedMonth,
      branchId: currentBranch?.id || null,
    }
  }

  // Helper function to get local date string (YYYY-MM-DD) in IST/local timezone
  const getLocalDateString = (date) => {
    const year = date.getFullYear()
    const month = String(date.getMonth() + 1).padStart(2, '0')
    const day = String(date.getDate()).padStart(2, '0')
    return `${year}-${month}-${day}`
  }

  // Get date range for current month (used for Top Performer - always shows current month)
  const getCurrentMonthDateRange = () => {
    const today = new Date()
    const currentMonthStart = new Date(today.getFullYear(), today.getMonth(), 1)
    return {
      start_date: getLocalDateString(currentMonthStart),
      end_date: getLocalDateString(today),
    }
  }

  const getDateRange = () => {
    const today = new Date()
    const yesterday = new Date(today)
    yesterday.setDate(yesterday.getDate() - 1)
    const weekStart = new Date(today)
    weekStart.setDate(today.getDate() - today.getDay())
    
    // Use selected year/month for month and year filters
    const monthStart = new Date(selectedYear, selectedMonth - 1, 1)
    const monthEnd = new Date(selectedYear, selectedMonth, 0) // Last day of selected month
    const yearStart = new Date(selectedYear, 0, 1)
    const yearEnd = new Date(selectedYear, 11, 31, 23, 59, 59) // Last day of selected year

    switch (filter) {
      case 'today':
        return {
          start_date: getLocalDateString(today),
          end_date: getLocalDateString(today),
        }
      case 'yesterday':
        return {
          start_date: getLocalDateString(yesterday),
          end_date: getLocalDateString(yesterday),
        }
      case 'week':
        return {
          start_date: getLocalDateString(weekStart),
          end_date: getLocalDateString(today),
        }
      case 'month':
        // If selected month/year is current month/year, use today as end date
        // Otherwise, use the last day of the selected month
        const isCurrentMonth = selectedYear === today.getFullYear() && selectedMonth === today.getMonth() + 1
        return {
          start_date: getLocalDateString(monthStart),
          end_date: isCurrentMonth ? getLocalDateString(today) : getLocalDateString(monthEnd),
        }
      case 'year':
        // If selected year is current year, use today as end date
        // Otherwise, use the last day of the selected year
        const isCurrentYear = selectedYear === today.getFullYear()
        return {
          start_date: getLocalDateString(yearStart),
          end_date: isCurrentYear ? getLocalDateString(today) : getLocalDateString(yearEnd),
        }
      default:
        return {
          start_date: getLocalDateString(yesterday),
          end_date: getLocalDateString(yesterday),
        }
    }
  }

  // Fetch stats data (only needed for sales tab)
  const fetchStatsData = async (params, dateRange) => {
    try {
      // In "All Branches" mode also fetch the per-branch comparison strip in
      // parallel — owner-only endpoint, returns 403 for staff/manager (which
      // shouldn't reach here anyway since BranchSelector is owner-only).
      const wantComparison = !!currentBranch?.isAll
      const requests = [apiGet(`/api/dashboard/stats?${params}`)]
      if (wantComparison) {
        requests.push(apiGet(`/api/dashboard/branch-comparison?${params}`))
      }

      const [statsRes, comparisonRes] = await Promise.all(requests)

      if (!statsRes.ok) {
        throw new Error(`HTTP error! status: ${statsRes.status}`)
      }

      const statsData = await statsRes.json()
      let financialData = null
      let ownerFinancialData = null
      const [financialResult, ownerFinancialResult] = await Promise.allSettled([
        apiGet(`/api/reports/financial-overview?${params}`),
        apiGet(`/api/reports/owner-financial-dashboard?${params}`),
      ])

      if (financialResult.status === 'fulfilled' && financialResult.value.ok) {
        financialData = await financialResult.value.json()
        setFinancialOverview(financialData)
      } else {
        console.warn('Financial overview failed:', financialResult)
        setFinancialOverview(null)
      }

      if (ownerFinancialResult.status === 'fulfilled' && ownerFinancialResult.value.ok) {
        ownerFinancialData = await ownerFinancialResult.value.json()
        setOwnerFinancialDashboard(ownerFinancialData)
        setFinanceError('')
      } else {
        console.warn('Owner financial dashboard failed:', ownerFinancialResult)
        setOwnerFinancialDashboard(null)
        setFinanceError('Unable to load Profit & Loss data. Please refresh and try again.')
      }

      const statsResult = {
        totalTax: statsData.tax?.total || 0,
        grossRevenue: statsData.revenue?.total || 0,
        avgBillValue: statsData.revenue?.average_per_transaction || 0,
        transactions: statsData.transactions?.total || 0,
        expenses: statsData.expenses?.total || 0,
        cardFeeCollected: statsData.card_fee?.total || 0,
        totalCustomers: statsData.customers?.total || 0,
        newCustomers: statsData.customers?.new || 0,
        deletedBills: statsData.deleted_bills?.count || 0,
        deletedBillsAmount: statsData.deleted_bills?.amount || 0,
      }

      setStats(statsResult)

      let branchComparisonData = []
      if (wantComparison && comparisonRes && comparisonRes.ok) {
        const comparisonData = await comparisonRes.json()
        branchComparisonData = comparisonData.branches || []
        setBranchComparison(branchComparisonData)
      } else {
        // Single-branch view — clear the strip so it doesn't linger from a
        // previous All-Branches selection.
        setBranchComparison([])
      }

      // Cache the stats data
      setDataCache(prev => ({
        ...prev,
        stats: {
          data: {
            stats: statsResult,
            financialOverview: financialData,
            ownerFinancialDashboard: ownerFinancialData,
            branchComparison: branchComparisonData,
          },
          timestamp: Date.now(),
          params: getCacheParams(),
        }
      }))

      return statsResult
    } catch (error) {
      console.error('Error fetching stats data:', error)
      throw error
    }
  }

  // Fetch sales data (only when on sales tab)
  // NOTE: topMovingItems, topCustomers, topOfferings are now lazy-loaded via SalesInsights component
  const fetchSalesData = async (params) => {
    try {
      // Fetch only non-lazy-loaded sales data in parallel
      const [
        revenueBreakdownRes,
        paymentDistributionRes,
        clientFunnelRes,
        clientSourceRes,
        alertsRes
      ] = await Promise.allSettled([
        apiGet(`/api/dashboard/revenue-breakdown?${params}`),
        apiGet(`/api/dashboard/payment-distribution?${params}`),
        apiGet(`/api/dashboard/client-funnel?${params}`),
        apiGet(`/api/dashboard/client-source?${params}`),
        apiGet('/api/dashboard/alerts')
      ])

      // Process revenue breakdown
      let revenueBreakdownData = {}
      if (revenueBreakdownRes.status === 'fulfilled' && revenueBreakdownRes.value.ok) {
        const data = await revenueBreakdownRes.value.json()
        revenueBreakdownData = data.breakdown || {}
      }
      setRevenueBreakdown(revenueBreakdownData)

      // Process payment distribution
      let paymentDistributionData = []
      if (paymentDistributionRes.status === 'fulfilled' && paymentDistributionRes.value.ok) {
        const data = await paymentDistributionRes.value.json()
        paymentDistributionData = data.distribution || []
      }
      setPaymentDistribution(paymentDistributionData)

      // Process client funnel
      let clientFunnelData = {
        newClients: 0,
        returningClients: 0,
        totalLeads: 0,
        contacted: 0,
        followups: 0,
        completed: 0,
        lost: 0,
      }
      if (clientFunnelRes.status === 'fulfilled' && clientFunnelRes.value.ok) {
        const data = await clientFunnelRes.value.json()
        clientFunnelData = {
          newClients: data.customers?.new || 0,
          returningClients: data.customers?.returning || 0,
          totalLeads: data.leads?.total || 0,
          contacted: data.leads?.contacted || 0,
          followups: data.leads?.followups || 0,
          completed: data.leads?.completed || 0,
          lost: data.leads?.lost || 0,
        }
      }
      setClientFunnel(clientFunnelData)

      // Process client source
      let clientSourceData = []
      if (clientSourceRes.status === 'fulfilled' && clientSourceRes.value.ok) {
        const data = await clientSourceRes.value.json()
        clientSourceData = data.distribution || []
      }
      setClientSource(clientSourceData)

      // Process alerts
      let alertsData = []
      if (alertsRes.status === 'fulfilled' && alertsRes.value.ok) {
        const data = await alertsRes.value.json()
        alertsData = Array.isArray(data) ? data : []
      }
      setAlerts(alertsData)

      // Cache the sales data (excluding lazy-loaded data)
      setDataCache(prev => ({
        ...prev,
        sales: {
          data: {
            revenueBreakdown: revenueBreakdownData,
            paymentDistribution: paymentDistributionData,
            clientFunnel: clientFunnelData,
            clientSource: clientSourceData,
            alerts: alertsData,
          },
          timestamp: Date.now(),
          params: getCacheParams(),
        }
      }))
    } catch (error) {
      console.error('Error fetching sales data:', error)
      throw error
    }
  }

  // Fetch staff data (only when on staff tab)
  const fetchStaffData = async (params) => {
    try {
      // Fetch staff performance and top performer in parallel
      const currentMonthRange = getCurrentMonthDateRange()
      const topPerformerParams = new URLSearchParams(currentMonthRange)
      topPerformerParams.append('_t', Date.now())

      const [staffRes, topPerformerRes] = await Promise.allSettled([
        apiGet(`/api/dashboard/staff-performance?${params}`),
        apiGet(`/api/dashboard/top-performer?${topPerformerParams}`)
      ])

      // Process staff performance (branch-specific)
      let staffPerformanceData = []
      if (staffRes.status === 'fulfilled' && staffRes.value.ok) {
        staffPerformanceData = await staffRes.value.json() || []
      }
      setStaffPerformance(staffPerformanceData)

      // Process top performer (company-wide for All Branches, otherwise branch-scoped)
      let topPerformerData = null
      let staffLeaderboardData = []
      if (topPerformerRes.status === 'fulfilled' && topPerformerRes.value.ok) {
        const performerData = await topPerformerRes.value.json()
        topPerformerData = performerData.top_performer
        staffLeaderboardData = performerData.leaderboard || []
      }
      setTopPerformer(topPerformerData)
      setStaffLeaderboard(staffLeaderboardData)

      // Cache the staff data
      setDataCache(prev => ({
        ...prev,
        staff: {
          data: {
            staffPerformance: staffPerformanceData,
            topPerformer: topPerformerData,
            staffLeaderboard: staffLeaderboardData,
          },
          timestamp: Date.now(),
          params: getCacheParams(),
        }
      }))
    } catch (error) {
      console.error('Error fetching staff data:', error)
      throw error
    }
  }

  // Load data from cache
  const loadFromCache = (cacheKey, cacheEntry) => {
    if (!cacheEntry || !cacheEntry.data) {
      return false
    }

    if (cacheKey === 'stats') {
      const statsData = cacheEntry.data.stats || cacheEntry.data
      setStats(statsData)
      if (cacheEntry.data.financialOverview !== undefined) {
        setFinancialOverview(cacheEntry.data.financialOverview)
      }
      if (cacheEntry.data.ownerFinancialDashboard !== undefined) {
        setOwnerFinancialDashboard(cacheEntry.data.ownerFinancialDashboard)
      }
      if (cacheEntry.data.branchComparison !== undefined) {
        setBranchComparison(cacheEntry.data.branchComparison)
      }
      return true
    } else if (cacheKey === 'sales') {
      const salesData = cacheEntry.data
      if (salesData.revenueBreakdown !== undefined) setRevenueBreakdown(salesData.revenueBreakdown)
      if (salesData.paymentDistribution !== undefined) setPaymentDistribution(salesData.paymentDistribution)
      if (salesData.clientFunnel !== undefined) setClientFunnel(salesData.clientFunnel)
      if (salesData.clientSource !== undefined) setClientSource(salesData.clientSource)
      if (salesData.alerts !== undefined) setAlerts(salesData.alerts)
      return true
    } else if (cacheKey === 'staff') {
      const staffData = cacheEntry.data
      if (staffData.staffPerformance !== undefined) setStaffPerformance(staffData.staffPerformance)
      if (staffData.topPerformer !== undefined) setTopPerformer(staffData.topPerformer)
      if (staffData.staffLeaderboard !== undefined) setStaffLeaderboard(staffData.staffLeaderboard)
      return true
    }
    return false
  }

  // Effect for sales tab data
  useEffect(() => {
    if (activeTab !== 'sales') return

    const loadSalesData = async () => {
      setLoading(true)
      const dateRange = getDateRange()
      const params = new URLSearchParams(dateRange)
      params.append('_t', Date.now())
      const cacheParams = getCacheParams()

      try {
        // Check cache first
        const cacheEntry = dataCache.sales
        if (isCacheValid(cacheEntry, cacheParams)) {
          console.log('[Dashboard] Using cached sales data')
          loadFromCache('sales', cacheEntry)
          // Also check for cached stats
          const statsCacheEntry = dataCache.stats
          if (isCacheValid(statsCacheEntry, cacheParams)) {
            loadFromCache('stats', statsCacheEntry)
          } else {
            await fetchStatsData(params, dateRange)
          }
          setLoading(false)
          return
        }

        console.log('[Dashboard] Fetching sales data - filter:', filter, 'year:', selectedYear, 'month:', selectedMonth, 'currentBranch:', currentBranch?.id || currentBranch)
        
        // Fetch stats and sales data in parallel
        await Promise.all([
          fetchStatsData(params, dateRange),
          fetchSalesData(params)
        ])
      } catch (error) {
        console.error('Error loading sales data:', error)
        if (error.message && error.message.includes('Failed to fetch')) {
          console.error(`Cannot connect to backend server at ${API_BASE_URL}. Please ensure the server is running.`)
          setAlerts([{
            type: 'server_error',
            severity: 'error',
            message: `Cannot connect to backend server. Please ensure the server is running at ${API_BASE_URL}`,
          }])
        }
      } finally {
        setLoading(false)
      }
    }

    loadSalesData()
  }, [filter, selectedYear, selectedMonth, activeTab, currentBranch])

  // Effect for the owner Profit & Loss tab. Keep finance separate from sales so
  // owners can open a focused board without loading sales charts.
  useEffect(() => {
    if (activeTab !== 'finance') return

    const loadFinanceData = async () => {
      setLoading(true)
      setFinanceError('')
      const dateRange = getDateRange()
      const params = new URLSearchParams(dateRange)
      params.append('_t', Date.now())
      const cacheParams = getCacheParams()

      try {
        const statsCacheEntry = dataCache.stats
        if (isCacheValid(statsCacheEntry, cacheParams)) {
          loadFromCache('stats', statsCacheEntry)
          setLoading(false)
          return
        }

        await fetchStatsData(params, dateRange)
      } catch (error) {
        console.error('Error loading finance data:', error)
        setFinancialOverview(null)
        setOwnerFinancialDashboard(null)
        setFinanceError('Unable to load Profit & Loss data. Please refresh and try again.')
      } finally {
        setLoading(false)
      }
    }

    loadFinanceData()
  }, [filter, selectedYear, selectedMonth, activeTab, currentBranch])

  // Effect for staff tab data
  useEffect(() => {
    if (activeTab !== 'staff') return

    const loadStaffData = async () => {
      setLoading(true)
      const dateRange = getDateRange()
      const params = new URLSearchParams(dateRange)
      params.append('_t', Date.now())
      const cacheParams = getCacheParams()

      try {
        // Check cache first
        const cacheEntry = dataCache.staff
        if (isCacheValid(cacheEntry, cacheParams)) {
          console.log('[Dashboard] Using cached staff data')
          loadFromCache('staff', cacheEntry)
          setLoading(false)
          return
        }

        console.log('[Dashboard] Fetching staff data - filter:', filter, 'year:', selectedYear, 'month:', selectedMonth, 'currentBranch:', currentBranch?.id || currentBranch)
        
        // Only fetch staff data (no stats/bills needed for staff tab)
        await fetchStaffData(params)
      } catch (error) {
        console.error('Error loading staff data:', error)
        if (error.message && error.message.includes('Failed to fetch')) {
          console.error(`Cannot connect to backend server at ${API_BASE_URL}. Please ensure the server is running.`)
        }
      } finally {
        setLoading(false)
      }
    }

    loadStaffData()
  }, [filter, selectedYear, selectedMonth, activeTab, currentBranch])

  // Listen for branch changes - invalidate cache and refetch
  useEffect(() => {
    const handleBranchChange = () => {
      console.log('[Dashboard] Branch changed, invalidating cache and refreshing data...', currentBranch)
      // Invalidate all cache
      setDataCache({
        stats: null,
        sales: null,
        staff: null,
      })
      // Trigger refetch by changing a dependency (activeTab will trigger the appropriate effect)
      // Force a refetch by toggling activeTab temporarily (but this might cause flicker)
      // Instead, we'll let the existing effects handle it since currentBranch is in their deps
    }
    
    window.addEventListener('branchChanged', handleBranchChange)
    return () => window.removeEventListener('branchChanged', handleBranchChange)
  }, [currentBranch])


  const handleViewOfferingClients = async (offering) => {
    setSelectedOffering(offering)
    setShowOfferingModal(true)
    setLoadingOfferingClients(true)
    setOfferingClients([])

    try {
      const dateRange = getDateRange()
      const params = new URLSearchParams({
        name: offering.name,
        type: offering.type,
        start_date: dateRange.start_date,
        end_date: dateRange.end_date
      })
      
      const response = await apiGet(`/api/dashboard/offering-clients?${params}`)
      if (response.ok) {
        const data = await response.json()
        setOfferingClients(data.clients || [])
      } else {
        console.error('Failed to fetch offering clients')
      }
    } catch (error) {
      console.error('Error fetching offering clients:', error)
    } finally {
      setLoadingOfferingClients(false)
    }
  }

  const formatDate = (dateString) => {
    if (!dateString) return 'N/A'
    try {
      const date = new Date(dateString)
      return date.toLocaleDateString('en-IN', {
        day: '2-digit',
        month: 'short',
        year: 'numeric'
      })
    } catch (e) {
      return dateString
    }
  }

  const formatDateTime = (dateString) => {
    if (!dateString) return 'N/A'
    const date = new Date(dateString)
    if (Number.isNaN(date.getTime())) return dateString
    return date.toLocaleString('en-IN', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    })
  }

  const loadStaffBillDetails = async (staff) => {
    setLoadingStaffBills(true)
    setStaffBillError('')
    setStaffBillDetails(null)
    try {
      const params = new URLSearchParams(getDateRange())
      params.append('_t', Date.now())
      const response = await apiGet(
        `/api/dashboard/staff-performance/${staff.staff_id}/bills?${params}`
      )
      if (!response.ok) {
        throw new Error(`Unable to load bill details (${response.status})`)
      }
      setStaffBillDetails(await response.json())
    } catch (error) {
      console.error('Error fetching staff bill details:', error)
      setStaffBillError('Bill details could not be loaded. Please try again.')
    } finally {
      setLoadingStaffBills(false)
    }
  }

  const handleOpenStaffDetails = (staff) => {
    setSelectedStaff(staff)
    setShowStaffModal(true)
    loadStaffBillDetails(staff)
  }

  const handleCloseStaffDetails = () => {
    setShowStaffModal(false)
    setSelectedStaff(null)
    setStaffBillDetails(null)
    setStaffBillError('')
  }

  const formatCurrency = (amount) => {
    return `₹ ${amount.toLocaleString('en-IN', { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`
  }

  const formatCompactCurrency = (amount) => {
    const value = Number(amount || 0)
    const absValue = Math.abs(value)
    if (absValue >= 10000000) return `\u20b9 ${(value / 10000000).toFixed(1)}Cr`
    if (absValue >= 100000) return `\u20b9 ${(value / 100000).toFixed(1)}L`
    if (absValue >= 1000) return `\u20b9 ${(value / 1000).toFixed(0)}K`
    return `\u20b9 ${value}`
  }

  const selectedPeriodLabel = FILTER_OPTIONS.find(option => option.value === filter)?.label || 'Selected Period'

  // Professional color scheme
  const COLORS = {
    primary: '#4F46E5',    // Indigo
    success: '#10B981',    // Green
    warning: '#F59E0B',    // Amber
    danger: '#EF4444',     // Red
    info: '#3B82F6',       // Blue
    purple: '#8B5CF6',     // Purple
    pink: '#EC4899',       // Pink
    teal: '#14B8A6',       // Teal
  }

  // Prepare chart data
  const revenueChartData = [
    { name: 'Service', value: revenueBreakdown.service?.amount || 0, color: COLORS.primary },
    { name: 'Product', value: revenueBreakdown.product?.amount || 0, color: COLORS.success },
    { name: 'Package', value: revenueBreakdown.package?.amount || 0, color: COLORS.warning },
    { name: 'Membership', value: revenueBreakdown.membership?.amount || 0, color: COLORS.purple },
  ].filter(item => item.value > 0)

  // Exclude the synthetic "Unassigned" row from the bar chart so it doesn't
  // dominate when many items lack a staff tag — it's still visible in the table below.
  const staffChartData = staffPerformance
    .filter(staff => staff.staff_id !== 'unassigned')
    .slice(0, 10)
    .map(staff => ({
      name: staff.staff_name.length > 15 ? staff.staff_name.substring(0, 15) + '...' : staff.staff_name,
      revenue: staff.total_revenue,
    }))

  // Prepare top performer bar chart data (normalized to 0-100 for visual consistency, but show actual values in tooltips)
  const topPerformerBarData = topPerformer ? (() => {
    // Normalize against named staff only — the Unassigned row would skew the scale.
    const namedStaff = staffPerformance.filter(s => s.staff_id !== 'unassigned')
    const maxRevenue = Math.max(...namedStaff.map(s => s.total_revenue), topPerformer.revenue) || 1
    const maxServices = Math.max(...namedStaff.map(s => s.total_services), topPerformer.service_count) || 1
    const maxAppointments = Math.max(...namedStaff.map(s => s.completed_appointments || 0), topPerformer.completed_appointments) || 1
    
    return [
      { metric: 'Revenue', value: Math.min((topPerformer.revenue / maxRevenue) * 100, 100), formatted: formatCurrency(topPerformer.revenue), color: '#10b981' },
      { metric: 'Services', value: Math.min((topPerformer.service_count / maxServices) * 100, 100), formatted: topPerformer.service_count, color: '#3b82f6' },
      { metric: 'Rating', value: (topPerformer.avg_rating / 5) * 100, formatted: `${topPerformer.avg_rating}/5`, color: '#d97706' },
      { metric: 'Appointments', value: Math.min((topPerformer.completed_appointments / maxAppointments) * 100, 100), formatted: topPerformer.completed_appointments, color: '#8b5cf6' },
      { metric: 'Score', value: topPerformer.performance_score, formatted: `${topPerformer.performance_score}/100`, color: '#6366f1' },
    ]
  })() : []

  const paymentChartData = paymentDistribution.map(payment => {
    const mode = (payment.payment_mode || 'cash').toLowerCase()
    return {
      name: payment.payment_mode || 'Cash',
      value: payment.amount,
      color: mode === 'cash' ? COLORS.success :
             mode === 'card' ? COLORS.primary :
             mode === 'upi' ? COLORS.info :
             COLORS.teal,
    }
  }).filter(item => item.value > 0)

  const funnelChartData = [
    { name: 'Leads', value: clientFunnel.totalLeads, color: COLORS.info },
    { name: 'Contacted', value: clientFunnel.contacted, color: COLORS.primary },
    { name: 'Completed', value: clientFunnel.completed, color: COLORS.success },
    { name: 'Lost', value: clientFunnel.lost, color: COLORS.danger },
  ].filter(item => item.value > 0)

  const clientSourceChartData = clientSource.map((item, index) => {
    const colors = [
      COLORS.primary,
      COLORS.success,
      COLORS.warning,
      COLORS.info,
      COLORS.purple,
      COLORS.pink,
      COLORS.teal,
      COLORS.danger
    ]
    return {
      name: item.source,
      value: item.count,
      revenue: item.revenue,
      percentage: item.percentage,
      color: colors[index % colors.length]
    }
  }).filter(item => item.value > 0)

  // Custom tooltip for currency formatting
  const CustomTooltip = ({ active, payload }) => {
    if (active && payload && payload.length) {
      return (
        <div style={{
          backgroundColor: 'white',
          padding: '10px',
          border: '1px solid #ccc',
          borderRadius: '4px',
        }}>
          <p style={{ margin: 0, fontWeight: 'bold' }}>{payload[0].name}</p>
          <p style={{ margin: 0, color: payload[0].color }}>
            {formatCurrency(payload[0].value)}
          </p>
        </div>
      )
    }
    return null
  }

  const renderFinanceBoard = () => {
    const financeStatus = ownerFinancialDashboard?.summary?.status || 'break_even'
    const financeStatusLabel = financeStatus.replace('_', ' ')
    const statusExplanationTitle = financeStatus === 'loss'
      ? 'Why it shows Loss'
      : financeStatus === 'profit'
        ? 'Why it shows Profit'
        : 'Why it shows Break Even'
    const summary = ownerFinancialDashboard?.summary || {}
    const branchRows = ownerFinancialDashboard?.branch_summaries || []
    const costTotals = branchRows.reduce((totals, branch) => ({
      expenses: totals.expenses + Number(branch.expenses || 0),
      productCost: totals.productCost + Number(branch.product_cost || 0),
      staffCost: totals.staffCost + Number(branch.staff_salary_cost || 0),
      tax: totals.tax + Number(branch.tax || 0),
    }), { expenses: 0, productCost: 0, staffCost: 0, tax: 0 })
    const financeSummaryChartData = [
      { name: 'Revenue', amount: Number(summary.total_revenue || 0), color: COLORS.primary },
      { name: 'Total Cost', amount: Number(summary.total_cost || 0), color: COLORS.warning },
      {
        name: 'Net Profit / Loss',
        amount: Number(summary.net_profit || 0),
        color: Number(summary.net_profit || 0) >= 0 ? COLORS.success : COLORS.danger,
      },
    ]
    const costBreakdownChartData = [
      { name: 'Expenses', amount: costTotals.expenses, color: COLORS.warning },
      { name: 'Product Cost', amount: costTotals.productCost, color: COLORS.info },
      { name: 'Staff Salary', amount: costTotals.staffCost, color: COLORS.purple },
      { name: 'Tax', amount: costTotals.tax, color: COLORS.danger },
    ].filter(item => item.amount > 0)
    const incomeMixChartData = (ownerFinancialDashboard?.income_analysis?.by_type || [])
      .filter(item => Number(item.amount || 0) > 0)
      .map((item, index) => ({
        name: item.label,
        amount: Number(item.amount || 0),
        percentage: item.percentage || 0,
        color: [COLORS.primary, COLORS.success, COLORS.warning, COLORS.info, COLORS.purple][index % 5],
      }))
    const branchProfitChartData = branchRows
      .map((branch) => ({
        name: branch.branch_name,
        revenue: Number(branch.revenue || 0),
        cost: Number(branch.total_cost || 0),
        netProfit: Number(branch.net_profit || 0),
      }))
      .slice(0, 8)

    return (
    <div className="finance-dashboard-board">
      <div className="finance-board-title">
        <div>
          <h2>Profit & Loss Board</h2>
          <p className="finance-board-subtitle">
            Owner summary for the selected branch and date range.
          </p>
          <span>
            {ownerFinancialDashboard?.period?.start_date || financialOverview?.period?.start_date || '-'} to{' '}
            {ownerFinancialDashboard?.period?.end_date || financialOverview?.period?.end_date || '-'}
          </span>
        </div>
        <strong className={`owner-finance-status finance-overall-status ${financeStatus}`}>
          <small>Overall Status</small>
          {financeStatusLabel}
        </strong>
      </div>

      {loading && !ownerFinancialDashboard ? (
        <ChartSkeleton height={260} />
      ) : !ownerFinancialDashboard ? (
        <div className="owner-finance-empty finance-board-empty" role="alert">
          {financeError || 'Unable to load Profit & Loss data. Please refresh and try again.'}
        </div>
      ) : (
        <>
          <div className="owner-finance-summary-grid finance-board-kpis">
            <div>
              <span>Total Revenue</span>
              <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_revenue || 0)}</strong>
              <small>Money collected from completed bills.</small>
            </div>
            <div>
              <span>Total Cost</span>
              <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_cost || 0)}</strong>
              <small>Expenses + product cost + staff salary + tax.</small>
            </div>
            <div>
              <span>Net Profit / Loss</span>
              <strong>{formatCurrency(ownerFinancialDashboard.summary?.net_profit || 0)}</strong>
              <small>Revenue left after all costs.</small>
            </div>
            <div>
              <span>Profit Margin</span>
              <strong>{ownerFinancialDashboard.summary?.profit_margin || 0}%</strong>
              <small>Profit percentage from revenue.</small>
            </div>
            <div>
              <span>Discounts Given</span>
              <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_discounts || 0)}</strong>
              <small>Total discount value given to customers.</small>
            </div>
            <div>
              <span>Average Bill</span>
              <strong>{formatCurrency(ownerFinancialDashboard.summary?.average_bill || 0)}</strong>
              <small>Average customer bill value.</small>
            </div>
          </div>

          <div className={`finance-board-explainer ${financeStatus}`}>
            <strong>{statusExplanationTitle}</strong>
            <span>
              Net Profit / Loss = Revenue - expenses - product cost - staff salary cost - tax.
              If this number is negative, the selected period is shown as Loss.
            </span>
          </div>

          <div className="finance-visual-grid">
            <div className="finance-chart-panel">
              <div className="finance-chart-heading">
                <h4>P&L Snapshot</h4>
                <span>Revenue, total cost, and final net result.</span>
              </div>
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={financeSummaryChartData} margin={{ top: 10, right: 12, left: 8, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" vertical={false} />
                  <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                  <YAxis tickFormatter={formatCompactCurrency} tick={{ fontSize: 11 }} width={58} />
                  <Tooltip formatter={(value) => [formatCurrency(Number(value || 0)), 'Amount']} />
                  <ReferenceLine y={0} stroke="#64748b" strokeWidth={1} />
                  <Bar dataKey="amount" radius={[6, 6, 0, 0]}>
                    {financeSummaryChartData.map((entry) => (
                      <Cell key={entry.name} fill={entry.color} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="finance-chart-panel">
              <div className="finance-chart-heading">
                <h4>Cost Breakdown</h4>
                <span>Where the total cost is coming from.</span>
              </div>
              {costBreakdownChartData.length === 0 ? (
                <div className="finance-chart-empty">No cost recorded for this period.</div>
              ) : (
                <ResponsiveContainer width="100%" height={240}>
                  <PieChart>
                    <Pie
                      data={costBreakdownChartData}
                      dataKey="amount"
                      nameKey="name"
                      innerRadius={52}
                      outerRadius={84}
                      paddingAngle={2}
                    >
                      {costBreakdownChartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip formatter={(value) => [formatCurrency(Number(value || 0)), 'Cost']} />
                    <Legend verticalAlign="bottom" height={28} />
                  </PieChart>
                </ResponsiveContainer>
              )}
            </div>

            <div className="finance-chart-panel">
              <div className="finance-chart-heading">
                <h4>Income Mix</h4>
                <span>Income split by service, product, package, membership, and card fees.</span>
              </div>
              {incomeMixChartData.length === 0 ? (
                <div className="finance-chart-empty">No income recorded for this period.</div>
              ) : (
                <ResponsiveContainer width="100%" height={240}>
                  <PieChart>
                    <Pie
                      data={incomeMixChartData}
                      dataKey="amount"
                      nameKey="name"
                      outerRadius={84}
                    >
                      {incomeMixChartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip formatter={(value) => [formatCurrency(Number(value || 0)), 'Income']} />
                    <Legend verticalAlign="bottom" height={28} />
                  </PieChart>
                </ResponsiveContainer>
              )}
            </div>

            <div className="finance-chart-panel">
              <div className="finance-chart-heading">
                <h4>Branch Profit Comparison</h4>
                <span>Net profit/loss by branch for the same period.</span>
              </div>
              {branchProfitChartData.length === 0 ? (
                <div className="finance-chart-empty">No branch data available.</div>
              ) : (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={branchProfitChartData} margin={{ top: 10, right: 12, left: 8, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" vertical={false} />
                    <XAxis dataKey="name" tick={{ fontSize: 11 }} interval={0} angle={-15} textAnchor="end" height={52} />
                    <YAxis tickFormatter={formatCompactCurrency} tick={{ fontSize: 11 }} width={58} />
                    <Tooltip formatter={(value, name) => [formatCurrency(Number(value || 0)), name === 'netProfit' ? 'Net Profit / Loss' : name]} />
                    <ReferenceLine y={0} stroke="#64748b" strokeWidth={1} />
                    <Bar dataKey="netProfit" radius={[6, 6, 0, 0]}>
                      {branchProfitChartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.netProfit >= 0 ? COLORS.success : COLORS.danger} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              )}
            </div>
          </div>

          {financialOverview && (
            <div className="financial-overview-panel finance-board-calculation">
              <div className="financial-overview-header">
                <h3>Profit Calculation</h3>
                <span>Simple formula used for the selected branch/date range</span>
              </div>
              <div className="financial-overview-grid">
                <div>
                  <span>Total Revenue</span>
                  <strong>{formatCurrency(financialOverview.income?.total_revenue || 0)}</strong>
                  <small>Bill income during this period.</small>
                </div>
                <div>
                  <span>Expenses</span>
                  <strong>{formatCurrency(financialOverview.outcome?.expense_total || 0)}</strong>
                  <small>Recorded branch expenses.</small>
                </div>
                <div>
                  <span>Product Cost</span>
                  <strong>{formatCurrency(financialOverview.outcome?.product_cost || 0)}</strong>
                  <small>Cost of products used or sold.</small>
                </div>
                <div>
                  <span>Staff Salary Cost</span>
                  <strong>{formatCurrency(financialOverview.outcome?.staff_salary_cost || 0)}</strong>
                  <small>Salary cost counted for selected days.</small>
                </div>
                <div>
                  <span>Net Profit / Loss</span>
                  <strong>{formatCurrency(financialOverview.profit_loss?.net_profit || 0)}</strong>
                  <small>Final profit after subtracting costs.</small>
                </div>
                <div>
                  <span>Discount Rate</span>
                  <strong>{financialOverview.profit_loss?.discount_rate_percent || 0}%</strong>
                  <small>Discount percentage from sales value.</small>
                </div>
              </div>
            </div>
          )}

          {(ownerFinancialDashboard.branch_summaries || []).length > 0 && (
            <div className="owner-finance-section">
              <h4>Branch-wise Profit & Loss</h4>
              <div className="owner-finance-table-wrap">
                <table className="owner-finance-table">
                  <thead>
                    <tr>
                      <th>Branch</th>
                      <th>Revenue</th>
                      <th>Expenses</th>
                      <th>Product Cost</th>
                      <th>Staff Cost</th>
                      <th>Net Profit</th>
                      <th>Margin</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ownerFinancialDashboard.branch_summaries.map((branch) => (
                      <tr key={branch.branch_id}>
                        <td>{branch.branch_name}</td>
                        <td>{formatCurrency(branch.revenue || 0)}</td>
                        <td>{formatCurrency(branch.expenses || 0)}</td>
                        <td>{formatCurrency(branch.product_cost || 0)}</td>
                        <td>{formatCurrency(branch.staff_salary_cost || 0)}</td>
                        <td className={(branch.net_profit || 0) >= 0 ? 'finance-positive' : 'finance-negative'}>
                          {formatCurrency(branch.net_profit || 0)}
                        </td>
                        <td>{branch.profit_margin || 0}%</td>
                        <td>
                          <span className={`finance-status-pill ${branch.status || 'break_even'}`}>
                            {(branch.status || 'break_even').replace('_', ' ')}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="owner-finance-insight-grid">
            <div className="owner-finance-section">
              <h4>Service Performance</h4>
              {(ownerFinancialDashboard.service_performance || []).length === 0 ? (
                <p className="owner-finance-empty">No service sales in this period.</p>
              ) : (
                <div className="owner-finance-mini-list">
                  {ownerFinancialDashboard.service_performance.slice(0, 5).map((service) => (
                    <div key={service.service_name} className="owner-finance-mini-row">
                      <div>
                        <strong>{service.service_name}</strong>
                        <span>{service.quantity} sold - {service.decision}</span>
                      </div>
                      <b>{formatCurrency(service.revenue || 0)}</b>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="owner-finance-section">
              <h4>Offer Performance</h4>
              {(ownerFinancialDashboard.offer_performance || []).length === 0 ? (
                <p className="owner-finance-empty">No offer usage in this period.</p>
              ) : (
                <div className="owner-finance-mini-list">
                  {ownerFinancialDashboard.offer_performance.slice(0, 5).map((offer) => (
                    <div key={offer.offer_id || offer.offer_name} className="owner-finance-mini-row">
                      <div>
                        <strong>{offer.offer_name}</strong>
                        <span>{offer.bills} bills - {offer.discount_rate}% discount - {offer.decision}</span>
                      </div>
                      <b>{formatCurrency(offer.revenue || 0)}</b>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="owner-finance-section">
              <h4>Income Analysis</h4>
              <div className="owner-finance-mini-list">
                {(ownerFinancialDashboard.income_analysis?.by_type || []).map((item) => (
                  <div key={item.label} className="owner-finance-mini-row">
                    <div>
                      <strong>{item.label}</strong>
                      <span>{item.percentage}% of income</span>
                    </div>
                    <b>{formatCurrency(item.amount || 0)}</b>
                  </div>
                ))}
                {(ownerFinancialDashboard.income_analysis?.payment_methods || []).slice(0, 3).map((item) => (
                  <div key={item.payment_mode} className="owner-finance-mini-row muted">
                    <div>
                      <strong>{item.payment_mode}</strong>
                      <span>{item.count} bills - {item.percentage}%</span>
                    </div>
                    <b>{formatCurrency(item.amount || 0)}</b>
                  </div>
                ))}
              </div>
            </div>

            <div className="owner-finance-section">
              <h4>Business Decisions</h4>
              {(ownerFinancialDashboard.recommendations || []).length === 0 ? (
                <p className="owner-finance-empty">No action needed for this period.</p>
              ) : (
                <div className="owner-finance-decision-list">
                  {ownerFinancialDashboard.recommendations.map((item, index) => (
                    <div key={`${item.title}-${index}`} className={`owner-finance-decision ${item.priority || 'medium'}`}>
                      <strong>{item.title}</strong>
                      <span>{item.message}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
  }

  return (
    <PageTransition>
      <div className="dashboard">
        {/* Top Header */}
        <Header title="Dashboard" />

        {/* Tabs and Filter */}
        <div className="tabs-filter-section">
          <div className="tabs">
            <button
              className={`tab ${activeTab === 'sales' ? 'active' : ''}`}
              onClick={() => setActiveTab('sales')}
            >
              Sales
            </button>
            {user?.role === 'owner' && (
              <button
                className={`tab ${activeTab === 'finance' ? 'active' : ''}`}
                onClick={() => setActiveTab('finance')}
              >
                Profit & Loss
              </button>
            )}
            <button
              className={`tab ${activeTab === 'staff' ? 'active' : ''}`}
              onClick={() => setActiveTab('staff')}
            >
              Staff
            </button>
          </div>
          <div className="filter-section">
            <label className="filter-label">Filter:</label>
            <div className="filter-dropdown-wrapper" style={{ minWidth: 150 }}>
              <CompactSelect
                className="dashboard-filter-select"
                value={filter}
                onChange={(v) => setFilter(v)}
                options={FILTER_OPTIONS}
                placeholder="This Month"
              />
            </div>
          </div>
        </div>

      {/* Main Content Area */}
      <div className="dashboard-content">
        {activeTab === 'staff' ? (
          <div className="staff-dashboard">
            {/* Staff Performance Panel */}
            <div className="staff-panel">
              <div className="panel-header">Revenue by Staff</div>
              <div className="panel-content">
                {loading ? (
                  <ChartSkeleton height={400} />
                ) : staffPerformance.length === 0 ? (
                  <div style={{ height: '400px', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                    <p className="no-data-message">No staff performance data available</p>
                  </div>
                ) : (
                  <ResponsiveContainer width="100%" height={500}>
                    <BarChart data={staffChartData.slice(0, 8)} margin={{ top: 20, right: 30, left: 20, bottom: 80 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                      <XAxis 
                        dataKey="name" 
                        angle={-45}
                        textAnchor="end"
                        height={100}
                        tick={{ fontSize: 11, fill: '#6b7280' }}
                        stroke="#9ca3af"
                      />
                      <YAxis 
                        tick={{ fontSize: 11, fill: '#6b7280' }}
                        stroke="#9ca3af"
                        tickFormatter={(value) => value >= 1000 ? `${(value / 1000).toFixed(0)}k` : value}
                      />
                      <Tooltip 
                        contentStyle={{
                          backgroundColor: 'white',
                          border: '1px solid #e5e7eb',
                          borderRadius: '8px',
                          padding: '12px',
                          boxShadow: '0 4px 12px rgba(0, 0, 0, 0.15)'
                        }}
                        formatter={(value, name) => {
                          if (name === 'Revenue') return [formatCurrency(value), name]
                          return [value, name]
                        }}
                        labelStyle={{ fontWeight: 600, marginBottom: '8px' }}
                        cursor={{ fill: 'rgba(0, 0, 0, 0.05)' }}
                      />
                      <Legend 
                        wrapperStyle={{ paddingTop: '20px' }}
                        iconType="square"
                      />
                      <Bar 
                        dataKey="revenue" 
                        fill="#10b981" 
                        name="Revenue"
                        radius={[4, 4, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </div>

            {/* Top Performer Panel */}
            <div className="staff-panel">
              <div className="panel-header">
                Top Performer ({currentBranch?.isAll ? 'Company-Wide' : 'Branch'})
              </div>
              <div className="panel-content">
                {loading ? (
                  <ChartSkeleton height={400} />
                ) : topPerformer ? (
                  <div style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 0,
                    height: '100%'
                  }}>
                    {/* Top Performer Info Header */}
                    <div style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '4px 8px',
                      background: 'linear-gradient(135deg, #f0fdfa 0%, #ffffff 100%)',
                      borderRadius: '12px',
                      border: '1px solid rgba(15, 118, 110, 0.125)',
                      marginTop: '-12px'
                    }}>
                      <div style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '16px',
                        minWidth: 0,
                        flex: 1
                      }}>
                        <div style={{
                          width: '50px',
                          height: '50px',
                          borderRadius: '50%',
                          background: '#0F766E',
                          color: 'white',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          fontSize: '20px',
                          fontWeight: '700',
                          position: 'relative',
                          flexShrink: 0
                        }}>
                          {topPerformer.staff_name.charAt(0)}
                          <div style={{
                            position: 'absolute',
                            top: '-4px',
                            right: '-4px',
                            width: '20px',
                            height: '20px',
                            background: '#0F766E',
                            borderRadius: '50%',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            border: '2px solid white',
                            fontSize: '10px'
                          }}>
                            <FaCrown />
                          </div>
                        </div>
                        <div style={{
                          minWidth: 0,
                          flex: 1
                        }}>
                          <h3 style={{
                            margin: 0,
                            fontSize: '16px',
                            fontWeight: '700',
                            color: '#0f172a',
                            wordWrap: 'break-word',
                            overflowWrap: 'break-word',
                            lineHeight: 1.3
                          }}>
                            {topPerformer.staff_name}
                          </h3>
                          <div style={{
                            display: 'inline-block',
                            padding: '2px 6px',
                            background: '#0F766E',
                            color: 'white',
                            borderRadius: '6px',
                            fontSize: '9px',
                            fontWeight: '600',
                            marginTop: '2px',
                            whiteSpace: 'nowrap'
                          }}>
                            TOP PERFORMER
                          </div>
                        </div>
                      </div>
                      <div style={{
                        textAlign: 'right',
                        flexShrink: 0,
                        marginLeft: '12px'
                      }}>
                        <div style={{
                          fontSize: '20px',
                          fontWeight: '700',
                          color: '#0F766E',
                          lineHeight: 1.2
                        }}>
                          {topPerformer.performance_score}
                        </div>
                        <div style={{
                          fontSize: '11px',
                          color: '#6b7280',
                          lineHeight: 1.2
                        }}>/100 Score</div>
                      </div>
                    </div>

                    {/* Horizontal Bar Chart */}
                    <div style={{
                      flex: 1,
                      minHeight: 0,
                      marginTop: '8px',
                      marginBottom: '12px'
                    }}>
                      <ResponsiveContainer width="100%" height={350}>
                        <BarChart 
                          data={topPerformerBarData} 
                          layout="vertical"
                          margin={{ top: 20, right: 30, bottom: 30, left: 90 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                          <XAxis 
                            type="number" 
                            domain={[0, 100]}
                            tick={{ fontSize: 11, fill: '#6b7280' }} 
                            stroke="#9ca3af"
                            tickFormatter={(value) => `${value}%`}
                          />
                          <YAxis 
                            type="category" 
                            dataKey="metric" 
                            tick={{ fontSize: 12, fill: '#6b7280' }}
                            stroke="#9ca3af"
                            width={80}
                          />
                          <Tooltip 
                            contentStyle={{
                              backgroundColor: 'white',
                              border: '1px solid #e5e7eb',
                              borderRadius: '8px',
                              padding: '12px',
                              boxShadow: '0 4px 12px rgba(0, 0, 0, 0.15)'
                            }}
                            formatter={(value, name, props) => {
                              return [props.payload.formatted, props.payload.metric]
                            }}
                            labelStyle={{ fontWeight: 600, marginBottom: '8px' }}
                            cursor={{ fill: 'rgba(0, 0, 0, 0.05)' }}
                          />
                          <Bar 
                            dataKey="value" 
                            radius={[0, 4, 4, 0]}
                          >
                            {topPerformerBarData.map((entry, index) => (
                              <Cell key={`cell-${index}`} fill={entry.color} />
                            ))}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>

                    {/* Performance Metrics Summary */}
                    <div className="top-performer-stats">
                      <div className="top-performer-stat">
                        <div className="top-performer-stat-value" style={{ color: '#10b981' }}>
                          {formatCurrency(topPerformer.revenue)}
                        </div>
                        <div className="top-performer-stat-label">Revenue</div>
                      </div>
                      <div className="top-performer-stat">
                        <div className="top-performer-stat-value" style={{ color: '#3b82f6' }}>
                          {topPerformer.service_count}
                        </div>
                        <div className="top-performer-stat-label">Services</div>
                      </div>
                      <div className="top-performer-stat">
                        <div className="top-performer-stat-value" style={{ color: '#d97706' }}>
                          {topPerformer.avg_rating}/5
                        </div>
                        <div className="top-performer-stat-label">Rating</div>
                      </div>
                      <div className="top-performer-stat">
                        <div className="top-performer-stat-value" style={{ color: '#8b5cf6' }}>
                          {topPerformer.completed_appointments}
                        </div>
                        <div className="top-performer-stat-label">Appointments</div>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div style={{ height: '400px', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                    <p className="no-data-message">No data available</p>
                  </div>
                )}
              </div>
            </div>

            {/* Employee Performance Table */}
            <div className="staff-panel full-width">
              <div className="panel-header staff-performance-header">
                <span>Staff Performance Details</span>
                <span className="staff-performance-period">{selectedPeriodLabel}</span>
              </div>
              <div className="panel-content">
                <div className="table-container">
                  <table className="employee-table">
                    <thead>
                      <tr>
                        <th>
                          <span className="th-content">
                            <span>#</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Staff Name</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Revenue</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Bills</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Customers</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Services</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Top Services</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Avg. Bill</span>
                          </span>
                        </th>
                        <th>
                          <span className="th-content">
                            <span>Info</span>
                          </span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {loading ? (
                        <tr>
                          <td colSpan="9" className="empty-row">Loading...</td>
                        </tr>
                      ) : staffPerformance.length === 0 ? (
                        <tr>
                          <td colSpan="9" className="empty-row">No data available</td>
                        </tr>
                      ) : (
                        (() => {
                          // Compute display rank ignoring the Unassigned row,
                          // so the top staff still shows as #1.
                          let namedRank = 0
                          return staffPerformance.map((staff) => {
                            const isUnassigned = staff.staff_id === 'unassigned'
                            const isInactive = staff.staff_status === 'inactive'
                            const rank = isUnassigned ? null : ++namedRank
                            const rowClass = isUnassigned
                              ? 'row-unassigned'
                              : rank === 1 ? 'row-gold' : rank === 2 ? 'row-silver' : rank === 3 ? 'row-bronze' : ''
                            return (
                              <tr key={staff.staff_id} className={rowClass}>
                                <td data-label="#">
                                  {isUnassigned ? (
                                    <span className="rank-badge-table" style={{ opacity: 0.4 }}>—</span>
                                  ) : (
                                    <span className="rank-badge-table">{rank}</span>
                                  )}
                                </td>
                                <td data-label="Staff Name">
                                  <div
                                    className="staff-name-cell"
                                    title={isUnassigned ? 'Items in checkouts where no staff was selected. Tag staff at checkout to attribute revenue correctly.' : undefined}
                                    style={isUnassigned ? { fontStyle: 'italic', color: '#6b7280' } : undefined}
                                  >
                                    <FaUser className="staff-icon" />
                                    <span>{staff.staff_name}</span>
                                    {isInactive && (
                                      <span
                                        style={{
                                          marginLeft: 8,
                                          padding: '2px 8px',
                                          fontSize: 10,
                                          fontWeight: 600,
                                          textTransform: 'uppercase',
                                          letterSpacing: 0.5,
                                          background: '#f3f4f6',
                                          color: '#6b7280',
                                          borderRadius: 12,
                                        }}
                                      >
                                        Inactive
                                      </span>
                                    )}
                                  </div>
                                </td>
                                <td className="amount-cell" data-label="Revenue">{formatCurrency(staff.total_revenue)}</td>
                                <td data-label="Bills">{staff.bill_count || 0}</td>
                                <td data-label="Customers">{staff.customer_count || 0}</td>
                                <td data-label="Services">{staff.service_count || 0}</td>
                                <td data-label="Top Services">
                                  <div className="top-services-list">
                                    {(staff.top_services || []).length > 0 ? (
                                      staff.top_services.map(service => (
                                        <span className="top-service-chip" key={`${staff.staff_id}-${service.name}`}>
                                          {service.name} <b>{service.count}</b>
                                        </span>
                                      ))
                                    ) : (
                                      <span className="no-service-data">No services</span>
                                    )}
                                  </div>
                                </td>
                                <td className="amount-cell" data-label="Avg. Bill">
                                  {formatCurrency(staff.total_revenue / (staff.bill_count || 1))}
                                </td>
                                <td data-label="Info">
                                  {isUnassigned ? (
                                    <span style={{ color: '#9ca3af' }}>—</span>
                                  ) : (
                                    <button
                                      className="info-btn"
                                      onClick={() => handleOpenStaffDetails(staff)}
                                    >
                                      <FaInfoCircle className="info-icon" />
                                      <span>Info</span>
                                    </button>
                                  )}
                                </td>
                            </tr>
                            )
                          })
                        })()
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        ) : activeTab === 'finance' ? (
          <div className="dashboard-main finance-dashboard">
            {renderFinanceBoard()}
          </div>
        ) : (
          <>
            <div className="dashboard-main">
            {/* Per-branch comparison strip — visible only in "All Branches" mode
                so the owner can see overall totals AND per-branch contribution.
                Layout is grid-based and shrinks responsively (see Dashboard.css). */}
            {currentBranch?.isAll && branchComparison.length > 0 && (
              <div className="branch-comparison-strip">
                <div className="branch-comparison-title">
                  Branch Breakdown · {branchComparison.length} branches
                </div>
                <div className="branch-comparison-grid">
                  {branchComparison.map((b) => (
                    <div key={b.branch_id || 'unknown'} className="branch-comparison-card">
                      <div className="branch-comparison-card-head">
                        <span className="branch-comparison-card-name">{b.branch_name}</span>
                        <span className="branch-comparison-card-pct">{b.percent_of_total}%</span>
                      </div>
                      <div className="branch-comparison-card-revenue">
                        {formatCurrency(b.total_revenue)}
                      </div>
                      <div className="branch-comparison-card-bar">
                        <div
                          className="branch-comparison-card-bar-fill"
                          style={{ width: `${Math.min(b.percent_of_total, 100)}%` }}
                        />
                      </div>
                      <div className="branch-comparison-card-meta">
                        {b.total_transactions} {b.total_transactions === 1 ? 'transaction' : 'transactions'}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Statistics Cards */}
            <DashboardStatsCards
              stats={stats}
              loading={loading}
              formatCurrency={formatCurrency}
            />

            {false && financialOverview && (
              <div className="financial-overview-panel">
                <div className="financial-overview-header">
                  <h3>Financial Overview</h3>
                  <span>{financialOverview.period?.start_date} to {financialOverview.period?.end_date}</span>
                </div>
                <div className="financial-overview-grid">
                  <div>
                    <span>Total Revenue</span>
                    <strong>{formatCurrency(financialOverview.income?.total_revenue || 0)}</strong>
                  </div>
                  <div>
                    <span>Total Discount</span>
                    <strong>{formatCurrency(financialOverview.outcome?.discount_total || 0)}</strong>
                  </div>
                  <div>
                    <span>Expenses</span>
                    <strong>{formatCurrency(financialOverview.outcome?.expense_total || 0)}</strong>
                  </div>
                  <div>
                    <span>Product Cost</span>
                    <strong>{formatCurrency(financialOverview.outcome?.product_cost || 0)}</strong>
                  </div>
                  <div>
                    <span>Staff Salary Cost</span>
                    <strong>{formatCurrency(financialOverview.outcome?.staff_salary_cost || 0)}</strong>
                  </div>
                  <div>
                    <span>Net Profit</span>
                    <strong>{formatCurrency(financialOverview.profit_loss?.net_profit || 0)}</strong>
                  </div>
                  <div>
                    <span>Profit Margin</span>
                    <strong>{financialOverview.profit_loss?.profit_margin_percent || 0}%</strong>
                  </div>
                  <div>
                    <span>Discount Rate</span>
                    <strong>{financialOverview.profit_loss?.discount_rate_percent || 0}%</strong>
                  </div>
                </div>
              </div>
            )}

            {false && ownerFinancialDashboard && (
              <div className="owner-finance-panel">
                <div className="owner-finance-header">
                  <div>
                    <h3>Owner Financial Overview / Profit & Loss</h3>
                    <span>{ownerFinancialDashboard.period?.start_date} to {ownerFinancialDashboard.period?.end_date}</span>
                  </div>
                  <strong className={`owner-finance-status ${ownerFinancialDashboard.summary?.status || 'break_even'}`}>
                    {(ownerFinancialDashboard.summary?.status || 'break_even').replace('_', ' ')}
                  </strong>
                </div>

                <div className="owner-finance-summary-grid">
                  <div>
                    <span>Total Revenue</span>
                    <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_revenue || 0)}</strong>
                  </div>
                  <div>
                    <span>Total Cost</span>
                    <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_cost || 0)}</strong>
                  </div>
                  <div>
                    <span>Net Profit / Loss</span>
                    <strong>{formatCurrency(ownerFinancialDashboard.summary?.net_profit || 0)}</strong>
                  </div>
                  <div>
                    <span>Profit Margin</span>
                    <strong>{ownerFinancialDashboard.summary?.profit_margin || 0}%</strong>
                  </div>
                  <div>
                    <span>Discounts Given</span>
                    <strong>{formatCurrency(ownerFinancialDashboard.summary?.total_discounts || 0)}</strong>
                  </div>
                  <div>
                    <span>Average Bill</span>
                    <strong>{formatCurrency(ownerFinancialDashboard.summary?.average_bill || 0)}</strong>
                  </div>
                </div>

                {(ownerFinancialDashboard.branch_summaries || []).length > 0 && (
                  <div className="owner-finance-section">
                    <h4>Branch-wise Profit & Loss</h4>
                    <div className="owner-finance-table-wrap">
                      <table className="owner-finance-table">
                        <thead>
                          <tr>
                            <th>Branch</th>
                            <th>Revenue</th>
                            <th>Expenses</th>
                            <th>Product Cost</th>
                            <th>Staff Cost</th>
                            <th>Net Profit</th>
                            <th>Margin</th>
                            <th>Status</th>
                          </tr>
                        </thead>
                        <tbody>
                          {ownerFinancialDashboard.branch_summaries.map((branch) => (
                            <tr key={branch.branch_id}>
                              <td>{branch.branch_name}</td>
                              <td>{formatCurrency(branch.revenue || 0)}</td>
                              <td>{formatCurrency(branch.expenses || 0)}</td>
                              <td>{formatCurrency(branch.product_cost || 0)}</td>
                              <td>{formatCurrency(branch.staff_salary_cost || 0)}</td>
                              <td className={(branch.net_profit || 0) >= 0 ? 'finance-positive' : 'finance-negative'}>
                                {formatCurrency(branch.net_profit || 0)}
                              </td>
                              <td>{branch.profit_margin || 0}%</td>
                              <td>
                                <span className={`finance-status-pill ${branch.status || 'break_even'}`}>
                                  {(branch.status || 'break_even').replace('_', ' ')}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                <div className="owner-finance-insight-grid">
                  <div className="owner-finance-section">
                    <h4>Service Performance</h4>
                    {(ownerFinancialDashboard.service_performance || []).length === 0 ? (
                      <p className="owner-finance-empty">No service sales in this period.</p>
                    ) : (
                      <div className="owner-finance-mini-list">
                        {ownerFinancialDashboard.service_performance.slice(0, 5).map((service) => (
                          <div key={service.service_name} className="owner-finance-mini-row">
                            <div>
                              <strong>{service.service_name}</strong>
                              <span>{service.quantity} sold · {service.decision}</span>
                            </div>
                            <b>{formatCurrency(service.revenue || 0)}</b>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="owner-finance-section">
                    <h4>Offer Performance</h4>
                    {(ownerFinancialDashboard.offer_performance || []).length === 0 ? (
                      <p className="owner-finance-empty">No offer usage in this period.</p>
                    ) : (
                      <div className="owner-finance-mini-list">
                        {ownerFinancialDashboard.offer_performance.slice(0, 5).map((offer) => (
                          <div key={offer.offer_id || offer.offer_name} className="owner-finance-mini-row">
                            <div>
                              <strong>{offer.offer_name}</strong>
                              <span>{offer.bills} bills · {offer.discount_rate}% discount · {offer.decision}</span>
                            </div>
                            <b>{formatCurrency(offer.revenue || 0)}</b>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="owner-finance-section">
                    <h4>Income Analysis</h4>
                    <div className="owner-finance-mini-list">
                      {(ownerFinancialDashboard.income_analysis?.by_type || []).map((item) => (
                        <div key={item.label} className="owner-finance-mini-row">
                          <div>
                            <strong>{item.label}</strong>
                            <span>{item.percentage}% of income</span>
                          </div>
                          <b>{formatCurrency(item.amount || 0)}</b>
                        </div>
                      ))}
                      {(ownerFinancialDashboard.income_analysis?.payment_methods || []).slice(0, 3).map((item) => (
                        <div key={item.payment_mode} className="owner-finance-mini-row muted">
                          <div>
                            <strong>{item.payment_mode}</strong>
                            <span>{item.count} bills · {item.percentage}%</span>
                          </div>
                          <b>{formatCurrency(item.amount || 0)}</b>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="owner-finance-section">
                    <h4>Business Decisions</h4>
                    {(ownerFinancialDashboard.recommendations || []).length === 0 ? (
                      <p className="owner-finance-empty">No action needed for this period.</p>
                    ) : (
                      <div className="owner-finance-decision-list">
                        {ownerFinancialDashboard.recommendations.map((item, index) => (
                          <div key={`${item.title}-${index}`} className={`owner-finance-decision ${item.priority || 'medium'}`}>
                            <strong>{item.title}</strong>
                            <span>{item.message}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Sales Insights - Tab-based lazy loading */}
            <SalesInsights
              dateRange={getDateRange()}
              formatCurrency={formatCurrency}
            />

          {/* Professional Charts Section */}
          <div className="charts-grid" style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(400px, 1fr))',
            gap: '20px',
            margin: '20px 0',
          }}>
            {/* Revenue Breakdown Pie Chart */}
            <div className="chart-card" style={{
              backgroundColor: 'white',
              padding: '20px',
              borderRadius: '12px',
              boxShadow: '0 2px 4px rgba(0,0,0,0.1)',
            }}>
              <h3 style={{ marginTop: 0, marginBottom: '15px', fontSize: '16px', fontWeight: '600' }}>
                Revenue Breakdown
              </h3>
              {loading ? (
                <ChartSkeleton height={300} />
              ) : revenueChartData.length === 0 ? (
                <EmptyTable title="No Revenue Data" message="Revenue data will appear here once you have transactions." />
              ) : (
                <ResponsiveContainer width="100%" height={300}>
                  <PieChart>
                    <Pie
                      data={revenueChartData}
                      cx="50%"
                      cy="50%"
                      labelLine={false}
                      label={({ name, percent }) => `${name}: ${(percent * 100).toFixed(0)}%`}
                      outerRadius={80}
                      fill="#8884d8"
                      dataKey="value"
                    >
                      {revenueChartData.map((entry, index) => (
                        <Cell key={`cell-${index}`} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip content={<CustomTooltip />} />
                    <Legend />
                  </PieChart>
                </ResponsiveContainer>
              )}
            </div>

            {/* Payment Distribution */}
            <div className="payment-distribution-card">
              <h3 className="payment-distribution-title">
                Payment Distribution
              </h3>
              {loading ? (
                <div className="payment-distribution-loading">Loading...</div>
              ) : paymentDistribution.length === 0 ? (
                <div className="payment-distribution-empty">No payment data available</div>
              ) : (
                <div className="payment-distribution-list">
                  {paymentDistribution.map((payment, index) => {
                    const paymentIcons = {
                      'upi': <FaMobileAlt size={20} />,
                      'card': <FaCreditCard size={20} />,
                      'cash': <FaMoneyBillWave size={20} />
                    }
                    const paymentColors = {
                      'upi': '#6366f1',
                      'card': '#3b82f6',
                      'cash': '#10b981'
                    }
                    const mode = payment.payment_mode?.toLowerCase() || 'cash'
                    const icon = paymentIcons[mode] || <FaCreditCard size={20} />
                    const color = paymentColors[mode] || '#3b82f6'
                    
                    return (
                      <div key={index} className="payment-distribution-item" style={{ borderColor: `${color}20` }}>
                        <div className="payment-distribution-info">
                          <span className="payment-distribution-icon">{icon}</span>
                          <span className="payment-distribution-mode">{payment.payment_mode}</span>
                        </div>
                        <span className="payment-distribution-amount" style={{ color: color }}>
                          {formatCurrency(payment.amount)}
                        </span>
                      </div>
                    )
                  })}
                </div>
              )}
          </div>

            </div>
            </div>

            {/* Right Sidebar */}
            <aside className="dashboard-sidebar">
              {/* Revenue & Payments */}
              <div className="sidebar-card" style={{
                background: 'white',
                borderRadius: '12px',
                padding: '24px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.08)',
                marginBottom: '20px'
              }}>
                <h3 className="sidebar-title" style={{
                  fontSize: '18px',
                  fontWeight: '600',
                  marginBottom: '20px',
                  color: '#1f2937',
                  borderBottom: '2px solid #e5e7eb',
                  paddingBottom: '12px'
                }}>Revenue & Payments</h3>

                {/* Revenue Sources */}
                <div className="revenue-section" style={{ marginBottom: '24px' }}>
                  <h4 style={{
                    fontSize: '12px',
                    fontWeight: '600',
                    color: '#6b7280',
                    textTransform: 'uppercase',
                    letterSpacing: '0.5px',
                    marginBottom: '16px',
                    marginTop: 0
                  }}>Revenue Sources</h4>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                    {[
                      { label: 'Service Revenue', value: revenueBreakdown.service?.amount || 0, icon: <FaCut size={20} />, color: '#3b82f6' },
                      { label: 'Retail Product Sales', value: revenueBreakdown.product?.amount || 0, icon: <FaShoppingBag size={20} />, color: '#10b981' },
                      { label: 'Package Sales', value: revenueBreakdown.package?.amount || 0, icon: <FaBox size={20} />, color: '#f59e0b' },
                      { label: 'Membership Sales', value: revenueBreakdown.membership?.amount || 0, icon: <FaCrown size={20} />, color: '#8b5cf6' }
                    ].map((item, index) => (
                      <div key={index} style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '12px 16px',
                        background: item.value > 0 ? '#f9fafb' : '#ffffff',
                        borderRadius: '8px',
                        border: item.value > 0 ? `1px solid ${item.color}20` : '1px solid #e5e7eb',
                        transition: 'all 0.2s'
                      }}
                      onMouseEnter={(e) => {
                        if (item.value > 0) {
                          e.currentTarget.style.background = `${item.color}08`
                          e.currentTarget.style.transform = 'translateX(4px)'
                        }
                      }}
                      onMouseLeave={(e) => {
                        if (item.value > 0) {
                          e.currentTarget.style.background = '#f9fafb'
                          e.currentTarget.style.transform = 'translateX(0)'
                        }
                      }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                          {item.icon}
                          <span style={{
                            fontSize: '14px',
                            color: item.value > 0 ? '#374151' : '#9ca3af',
                            fontWeight: '500'
                          }}>{item.label}</span>
                        </div>
                        <span style={{
                          fontSize: '15px',
                          fontWeight: '600',
                          color: item.value > 0 ? item.color : '#9ca3af'
                        }}>
                          {loading ? '...' : formatCurrency(item.value)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Client Source */}
              <div className="sidebar-card" style={{
                background: 'white',
                borderRadius: '12px',
                padding: '24px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.08)',
                marginBottom: '20px'
              }}>
                <h3 className="sidebar-title" style={{
                  fontSize: '18px',
                  fontWeight: '600',
                  marginBottom: '20px',
                  color: '#1f2937',
                  borderBottom: '2px solid #e5e7eb',
                  paddingBottom: '12px'
                }}>Client Source</h3>
                {loading ? (
                  <ChartSkeleton height={300} />
                ) : clientSourceChartData.length === 0 ? (
                  <div style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '40px 20px',
                    textAlign: 'center'
                  }}>
                    <div style={{
                      width: '64px',
                      height: '64px',
                      borderRadius: '50%',
                      background: 'linear-gradient(135deg, #f3f4f6 0%, #e5e7eb 100%)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      marginBottom: '16px'
                    }}>
                      <FaChartBar size={32} color="#9ca3af" />
                    </div>
                    <p style={{
                      fontSize: '14px',
                      color: '#6b7280',
                      margin: 0,
                      fontWeight: '500'
                    }}>No data available</p>
                    <p style={{
                      fontSize: '12px',
                      color: '#9ca3af',
                      margin: '8px 0 0 0'
                    }}>Client source data will appear here</p>
                  </div>
                ) : (
                  <div>
                    {/* Summary Stats */}
                    <div style={{
                      display: 'grid',
                      gridTemplateColumns: '1fr 1fr',
                      gap: '12px',
                      marginBottom: '20px',
                      paddingBottom: '16px',
                      borderBottom: '1px solid #e5e7eb'
                    }}>
                      <div style={{
                        padding: '12px',
                        background: 'linear-gradient(135deg, #eff6ff 0%, #dbeafe 100%)',
                        borderRadius: '8px',
                        border: '1px solid #3b82f620'
                      }}>
                        <div style={{
                          fontSize: '11px',
                          color: '#3b82f6',
                          fontWeight: '600',
                          textTransform: 'uppercase',
                          letterSpacing: '0.5px',
                          marginBottom: '4px'
                        }}>Total Clients</div>
                        <div style={{
                          fontSize: '20px',
                          fontWeight: '700',
                          color: '#1e40af'
                        }}>
                          {clientSourceChartData.reduce((sum, item) => sum + item.value, 0).toLocaleString()}
                        </div>
                      </div>
                      <div style={{
                        padding: '12px',
                        background: 'linear-gradient(135deg, #f0fdf4 0%, #dcfce7 100%)',
                        borderRadius: '8px',
                        border: '1px solid #10b98120'
                      }}>
                        <div style={{
                          fontSize: '11px',
                          color: '#10b981',
                          fontWeight: '600',
                          textTransform: 'uppercase',
                          letterSpacing: '0.5px',
                          marginBottom: '4px'
                        }}>Total Revenue</div>
                        <div style={{
                          fontSize: '20px',
                          fontWeight: '700',
                          color: '#047857'
                        }}>
                          {formatCurrency(clientSourceChartData.reduce((sum, item) => sum + (item.revenue || 0), 0))}
                        </div>
                      </div>
                    </div>

                    {/* Source Icons Mapping */}
                    {(() => {
                      const getSourceIcon = (sourceName) => {
                        const source = (sourceName || '').toLowerCase()
                        if (source.includes('walk') || source.includes('walk-in')) return <FaUser size={16} />
                        if (source.includes('phone') || source.includes('call')) return <FaPhone size={16} />
                        if (source.includes('referral') || source.includes('refer')) return <FaHandSparkles size={16} />
                        if (source.includes('online') || source.includes('website') || source.includes('web')) return <FaMobileAlt size={16} />
                        if (source.includes('instagram') || source.includes('facebook') || source.includes('social')) return <FaMobileAlt size={16} />
                        if (source.includes('google') || source.includes('search')) return <FaMobileAlt size={16} />
                        if (source.includes('member') || source.includes('membership')) return <FaCrown size={16} />
                        return <FaCircle size={16} />
                      }

                      const getSourceColor = (sourceName, index) => {
                        const source = (sourceName || '').toLowerCase()
                        if (source.includes('walk') || source.includes('walk-in')) return COLORS.primary
                        if (source.includes('phone') || source.includes('call')) return COLORS.info
                        if (source.includes('referral') || source.includes('refer')) return COLORS.success
                        if (source.includes('online') || source.includes('website') || source.includes('web')) return COLORS.purple
                        if (source.includes('instagram') || source.includes('facebook') || source.includes('social')) return COLORS.pink
                        if (source.includes('google') || source.includes('search')) return COLORS.warning
                        if (source.includes('member') || source.includes('membership')) return COLORS.teal
                        return [COLORS.primary, COLORS.success, COLORS.warning, COLORS.info, COLORS.purple, COLORS.pink, COLORS.teal, COLORS.danger][index % 8]
                      }

                      // Sort by count descending for better visualization
                      const sortedData = [...clientSourceChartData].sort((a, b) => b.value - a.value)
                      const maxCount = Math.max(...sortedData.map(d => d.value), 1)

                      return (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                          {sortedData.map((item, index) => {
                            const sourceColor = getSourceColor(item.name, index)
                            const percentageWidth = (item.value / maxCount) * 100
                            
                            return (
                              <div
                                key={index}
                                style={{
                                  padding: '12px',
                                  background: '#f9fafb',
                                  borderRadius: '8px',
                                  border: `1px solid ${sourceColor}20`,
                                  transition: 'all 0.2s',
                                  cursor: 'pointer'
                                }}
                                onMouseEnter={(e) => {
                                  e.currentTarget.style.background = `${sourceColor}08`
                                  e.currentTarget.style.transform = 'translateX(4px)'
                                  e.currentTarget.style.boxShadow = `0 2px 8px ${sourceColor}20`
                                }}
                                onMouseLeave={(e) => {
                                  e.currentTarget.style.background = '#f9fafb'
                                  e.currentTarget.style.transform = 'translateX(0)'
                                  e.currentTarget.style.boxShadow = 'none'
                                }}
                              >
                                {/* Source Header */}
                                <div style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  justifyContent: 'space-between',
                                  marginBottom: '8px'
                                }}>
                                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: 1 }}>
                                    <div style={{
                                      width: '32px',
                                      height: '32px',
                                      borderRadius: '8px',
                                      background: `${sourceColor}15`,
                                      display: 'flex',
                                      alignItems: 'center',
                                      justifyContent: 'center',
                                      color: sourceColor
                                    }}>
                                      {getSourceIcon(item.name)}
                                    </div>
                                    <div style={{ flex: 1, minWidth: 0 }}>
                                      <div style={{
                                        fontSize: '14px',
                                        fontWeight: '600',
                                        color: '#1f2937',
                                        marginBottom: '2px'
                                      }}>
                                        {item.name || 'Unknown'}
                                      </div>
                                      <div style={{
                                        fontSize: '11px',
                                        color: '#6b7280'
                                      }}>
                                        {item.percentage.toFixed(1)}% of total
                                      </div>
                                    </div>
                                  </div>
                                  <div style={{ textAlign: 'right' }}>
                                    <div style={{
                                      fontSize: '16px',
                                      fontWeight: '700',
                                      color: sourceColor,
                                      marginBottom: '2px'
                                    }}>
                                      {item.value.toLocaleString()}
                                    </div>
                                    <div style={{
                                      fontSize: '11px',
                                      color: '#6b7280',
                                      fontWeight: '500'
                                    }}>
                                      clients
                                    </div>
                                  </div>
                                </div>

                                {/* Progress Bar */}
                                <div style={{
                                  width: '100%',
                                  height: '6px',
                                  background: '#e5e7eb',
                                  borderRadius: '3px',
                                  overflow: 'hidden',
                                  marginBottom: '6px'
                                }}>
                                  <div style={{
                                    width: `${percentageWidth}%`,
                                    height: '100%',
                                    background: `linear-gradient(90deg, ${sourceColor} 0%, ${sourceColor}dd 100%)`,
                                    borderRadius: '3px',
                                    transition: 'width 0.3s ease'
                                  }} />
                                </div>

                                {/* Revenue Info */}
                                {item.revenue > 0 && (
                                  <div style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'space-between',
                                    paddingTop: '6px',
                                    borderTop: '1px solid #e5e7eb'
                                  }}>
                                    <div style={{
                                      fontSize: '11px',
                                      color: '#6b7280',
                                      textTransform: 'uppercase',
                                      letterSpacing: '0.5px',
                                      fontWeight: '600'
                                    }}>
                                      Revenue
                                    </div>
                                    <div style={{
                                      fontSize: '13px',
                                      fontWeight: '700',
                                      color: '#10b981'
                                    }}>
                                      {formatCurrency(item.revenue)}
                                    </div>
                                  </div>
                                )}
                              </div>
                            )
                          })}
                        </div>
                      )
                    })()}
                  </div>
                )}
              </div>

              {/* Client & Lead Funnel */}
              <div className="sidebar-card" style={{
                background: 'white',
                borderRadius: '12px',
                padding: '24px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.08)',
                marginBottom: '20px'
              }}>
                <h3 className="sidebar-title" style={{
                  fontSize: '18px',
                  fontWeight: '600',
                  marginBottom: '20px',
                  color: '#1f2937',
                  borderBottom: '2px solid #e5e7eb',
                  paddingBottom: '12px'
                }}>Client & Lead Funnel</h3>
                
                {/* Client Metrics */}
                <div style={{
                  display: 'grid',
                  gridTemplateColumns: '1fr 1fr',
                  gap: '12px',
                  marginBottom: '24px'
                }}>
                  <div style={{
                    padding: '16px',
                    background: 'linear-gradient(135deg, #dbeafe 0%, #bfdbfe 100%)',
                    borderRadius: '10px',
                    border: '1px solid #3b82f620',
                    textAlign: 'center',
                    transition: 'all 0.2s'
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.transform = 'translateY(-2px)'
                    e.currentTarget.style.boxShadow = '0 4px 12px rgba(59, 130, 246, 0.15)'
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.transform = 'translateY(0)'
                    e.currentTarget.style.boxShadow = 'none'
                  }}
                  >
                    <div style={{
                      fontSize: '28px',
                      fontWeight: '700',
                      color: '#1e40af',
                      marginBottom: '4px'
                    }}>
                      {loading ? '...' : clientFunnel.newClients}
                    </div>
                    <div style={{
                      fontSize: '12px',
                      color: '#1e40af',
                      fontWeight: '600',
                      textTransform: 'uppercase',
                      letterSpacing: '0.5px'
                    }}>New Clients</div>
                  </div>
                  
                  <div style={{
                    padding: '16px',
                    background: 'linear-gradient(135deg, #dcfce7 0%, #bbf7d0 100%)',
                    borderRadius: '10px',
                    border: '1px solid #10b98120',
                    textAlign: 'center',
                    transition: 'all 0.2s'
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.transform = 'translateY(-2px)'
                    e.currentTarget.style.boxShadow = '0 4px 12px rgba(16, 185, 129, 0.15)'
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.transform = 'translateY(0)'
                    e.currentTarget.style.boxShadow = 'none'
                  }}
                  >
                    <div style={{
                      fontSize: '28px',
                      fontWeight: '700',
                      color: '#047857',
                      marginBottom: '4px'
                    }}>
                      {loading ? '...' : clientFunnel.returningClients}
                    </div>
                    <div style={{
                      fontSize: '12px',
                      color: '#047857',
                      fontWeight: '600',
                      textTransform: 'uppercase',
                      letterSpacing: '0.5px'
                    }}>Returning Clients</div>
                  </div>
                </div>

                {/* Divider */}
                <div style={{
                  height: '1px',
                  background: 'linear-gradient(90deg, transparent, #e5e7eb, transparent)',
                  margin: '20px 0'
                }}></div>

                {/* Today's Lead Funnel */}
                <div>
                  <h4 style={{
                    fontSize: '12px',
                    fontWeight: '600',
                    color: '#6b7280',
                    textTransform: 'uppercase',
                    letterSpacing: '0.5px',
                    marginBottom: '16px',
                    marginTop: 0
                  }}>Today's Lead Funnel</h4>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                    {[
                      { label: 'Total Leads Generated', value: clientFunnel.totalLeads, icon: <FaBullseye size={18} />, color: '#3b82f6' },
                      { label: 'Contacted', value: clientFunnel.contacted, icon: <FaPhone size={18} />, color: '#6366f1' },
                      { label: 'Follow-ups Scheduled', value: clientFunnel.followups, icon: <FaCalendar size={18} />, color: '#8b5cf6' },
                      { label: 'Completed', value: clientFunnel.completed, icon: <FaCheckCircle size={18} />, color: '#10b981' },
                      { label: 'Lost', value: clientFunnel.lost, icon: <FaTimesCircle size={18} />, color: '#ef4444' }
                    ].map((item, index) => (
                      <div key={index} style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '12px 14px',
                        background: '#f9fafb',
                        borderRadius: '8px',
                        border: `1px solid ${item.color}20`,
                        transition: 'all 0.2s'
                      }}
                      onMouseEnter={(e) => {
                        e.currentTarget.style.background = `${item.color}08`
                        e.currentTarget.style.transform = 'translateX(4px)'
                      }}
                      onMouseLeave={(e) => {
                        e.currentTarget.style.background = '#f9fafb'
                        e.currentTarget.style.transform = 'translateX(0)'
                      }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                          {item.icon}
                          <span style={{
                            fontSize: '13px',
                            color: '#374151',
                            fontWeight: '500'
                          }}>{item.label}</span>
                        </div>
                        <span style={{
                          fontSize: '15px',
                          fontWeight: '700',
                          color: item.color,
                          minWidth: '40px',
                          textAlign: 'right'
                        }}>
                          {loading ? '...' : item.value}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* Operational Alerts */}
              <div className="sidebar-card" style={{
                background: 'white',
                borderRadius: '12px',
                padding: '24px',
                boxShadow: '0 2px 8px rgba(0,0,0,0.08)',
                marginBottom: '20px'
              }}>
                <h3 className="sidebar-title" style={{
                  fontSize: '18px',
                  fontWeight: '600',
                  marginBottom: '20px',
                  color: '#1f2937',
                  borderBottom: '2px solid #e5e7eb',
                  paddingBottom: '12px'
                }}>Operational Alerts</h3>
                {loading ? (
                  <div style={{
                    padding: '20px',
                    textAlign: 'center',
                    color: '#9ca3af',
                    fontSize: '14px'
                  }}>Loading alerts...</div>
                ) : alerts.length === 0 ? (
                  <div style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '30px 20px',
                    textAlign: 'center'
                  }}>
                    <div style={{
                      width: '56px',
                      height: '56px',
                      borderRadius: '50%',
                      background: 'linear-gradient(135deg, #fef3c7 0%, #fde68a 100%)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      marginBottom: '12px'
                    }}>
                      <FaBell size={28} color="#f59e0b" />
                    </div>
                    <p style={{
                      fontSize: '14px',
                      color: '#6b7280',
                      margin: 0,
                      fontWeight: '500'
                    }}>No alerts</p>
                    <p style={{
                      fontSize: '12px',
                      color: '#9ca3af',
                      margin: '6px 0 0 0'
                    }}>All systems operational</p>
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                    {alerts.map((alert, index) => {
                      const severityColors = {
                        'high': { bg: '#fee2e2', border: '#ef4444', text: '#dc2626', icon: <FaCircle size={18} color="#dc2626" /> },
                        'medium': { bg: '#fef3c7', border: '#f59e0b', text: '#d97706', icon: <FaCircle size={18} color="#d97706" /> },
                        'low': { bg: '#dbeafe', border: '#3b82f6', text: '#2563eb', icon: <FaCircle size={18} color="#2563eb" /> },
                        'info': { bg: '#f3f4f6', border: '#6b7280', text: '#4b5563', icon: <FaInfoCircle size={18} color="#4b5563" /> }
                      }
                      const severity = alert.severity?.toLowerCase() || 'info'
                      const colors = severityColors[severity] || severityColors.info
                      
                      return (
                        <div key={index} style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          padding: '14px 16px',
                          background: colors.bg,
                          borderRadius: '8px',
                          border: `1px solid ${colors.border}40`,
                          transition: 'all 0.2s'
                        }}
                        onMouseEnter={(e) => {
                          e.currentTarget.style.transform = 'translateX(4px)'
                          e.currentTarget.style.boxShadow = `0 2px 8px ${colors.border}20`
                        }}
                        onMouseLeave={(e) => {
                          e.currentTarget.style.transform = 'translateX(0)'
                          e.currentTarget.style.boxShadow = 'none'
                        }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                            {colors.icon}
                            <span style={{
                              fontSize: '13px',
                              color: colors.text,
                              fontWeight: '500'
                            }}>{alert.message}</span>
                          </div>
                          <span style={{
                            fontSize: '16px',
                            fontWeight: '700',
                            color: colors.text,
                            background: 'white',
                            padding: '4px 10px',
                            borderRadius: '12px',
                            minWidth: '32px',
                            textAlign: 'center'
                          }}>
                            {alert.count}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </aside>
          </>
        )}
      </div>
    </div>

    {/* Staff Detail Modal */}
    {showStaffModal && selectedStaff && (
      <div className="staff-modal-overlay" onClick={handleCloseStaffDetails}>
        <div className="staff-modal-content" onClick={(e) => e.stopPropagation()}>
          <div className="staff-modal-heading">
            <div>
              <h2>{selectedStaff.staff_name} - Performance Details</h2>
              <span>{selectedPeriodLabel}</span>
            </div>
            <button className="staff-modal-close" onClick={handleCloseStaffDetails} title="Close">
              <FaTimes />
            </button>
          </div>
          <div className="staff-modal-body">
            <div className="staff-modal-grid">
              <div className="staff-modal-card">
                <div className="staff-modal-card-header">
                  <FaDollarSign className="staff-modal-card-icon" />
                  <h3>Revenue</h3>
                </div>
                <div className="staff-modal-card-value">
                  {formatCurrency(selectedStaff.total_revenue)}
                </div>
                {selectedStaff.commission_earned && (
                  <div className="staff-modal-card-subvalue">
                    Commission: {formatCurrency(selectedStaff.commission_earned)}
                  </div>
                )}
              </div>

              <div className="staff-modal-card">
                <div className="staff-modal-card-header">
                  <FaClipboardList className="staff-modal-card-icon" />
                  <h3>Bills</h3>
                </div>
                <div className="staff-modal-card-value">
                  {staffBillDetails?.bill_count ?? selectedStaff.bill_count ?? 0}
                </div>
                <div className="staff-modal-card-subvalue">
                  In selected period
                </div>
              </div>

              <div className="staff-modal-card">
                <div className="staff-modal-card-header">
                  <FaUser className="staff-modal-card-icon" />
                  <h3>Customers</h3>
                </div>
                <div className="staff-modal-card-value">
                  {selectedStaff.customer_count || 0}
                </div>
                <div className="staff-modal-card-subvalue">
                  Unique customers attended
                </div>
              </div>

              <div className="staff-modal-card">
                <div className="staff-modal-card-header">
                  <FaChartLine className="staff-modal-card-icon" />
                  <h3>Average Bill</h3>
                </div>
                <div className="staff-modal-card-value">
                  {formatCurrency(selectedStaff.total_revenue / (selectedStaff.bill_count || 1))}
                </div>
                <div className="staff-modal-card-subvalue">
                  Revenue per bill
                </div>
              </div>
            </div>

            <div className="staff-modal-section">
              <h3 className="staff-modal-section-title">Performance Summary</h3>
              <div className="staff-modal-summary">
                <div className="staff-modal-summary-item">
                  <span className="summary-label">Staff ID:</span>
                  <span className="summary-value">{selectedStaff.staff_id}</span>
                </div>
                <div className="staff-modal-summary-item">
                  <span className="summary-label">Total Revenue:</span>
                  <span className="summary-value">{formatCurrency(selectedStaff.total_revenue)}</span>
                </div>
                <div className="staff-modal-summary-item">
                  <span className="summary-label">Services Performed:</span>
                  <span className="summary-value">{selectedStaff.service_count || 0}</span>
                </div>
                <div className="staff-modal-summary-item">
                  <span className="summary-label">Completed Appointments:</span>
                  <span className="summary-value">{selectedStaff.completed_appointments || 0}</span>
                </div>
                {selectedStaff.commission_earned && (
                  <div className="staff-modal-summary-item">
                    <span className="summary-label">Commission Earned:</span>
                    <span className="summary-value">{formatCurrency(selectedStaff.commission_earned)}</span>
                  </div>
                )}
              </div>
            </div>

            <div className="staff-modal-section">
              <h3 className="staff-modal-section-title">Most Performed Services</h3>
              <div className="staff-modal-service-list">
                {(selectedStaff.top_services || []).length > 0 ? (
                  selectedStaff.top_services.map((service, index) => (
                    <div className="staff-modal-service-row" key={service.name}>
                      <span className="staff-modal-service-rank">{index + 1}</span>
                      <span className="staff-modal-service-name">{service.name}</span>
                      <strong>{service.count} services</strong>
                    </div>
                  ))
                ) : (
                  <span className="no-service-data">No services recorded for this period.</span>
                )}
              </div>
            </div>

            <div className="staff-modal-section">
              <div className="staff-bills-heading">
                <div>
                  <h3 className="staff-modal-section-title">Bills and Services</h3>
                  <p>Every bill containing work assigned to this staff member.</p>
                </div>
                <strong>{staffBillDetails?.bill_count ?? selectedStaff.bill_count ?? 0} bills</strong>
              </div>

              {loadingStaffBills ? (
                <div className="staff-bills-state">Loading bill details...</div>
              ) : staffBillError ? (
                <div className="staff-bills-state staff-bills-error">
                  <span>{staffBillError}</span>
                  <button onClick={() => loadStaffBillDetails(selectedStaff)}>Retry</button>
                </div>
              ) : !staffBillDetails?.bills?.length ? (
                <div className="staff-bills-state">No bills found for this period.</div>
              ) : (
                <div className="staff-bill-list">
                  {staffBillDetails.bills.map((bill) => (
                    <div className="staff-bill-row" key={bill.bill_id}>
                      <div className="staff-bill-main">
                        <div className="staff-bill-identity">
                          <strong>{bill.bill_number}</strong>
                          <span>{formatDateTime(bill.bill_date)}</span>
                        </div>
                        <div className="staff-bill-customer">
                          <span>Customer</span>
                          <strong>{bill.customer_name}</strong>
                        </div>
                        <div className="staff-bill-payment">
                          <span>{bill.payment_mode}</span>
                        </div>
                        <div className="staff-bill-amount">
                          <span>Staff revenue</span>
                          <strong>{formatCurrency(bill.staff_revenue || 0)}</strong>
                          <small>Bill total {formatCurrency(bill.bill_total || 0)}</small>
                        </div>
                      </div>
                      <div className="staff-bill-items">
                        {(bill.items || []).map((item, index) => (
                          <span className="staff-bill-item" key={`${bill.bill_id}-${index}`}>
                            <b>{item.name}</b>
                            <span>{item.quantity > 1 ? `x${item.quantity}` : item.type}</span>
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    )}

    {/* Offering Clients Modal */}
    {showOfferingModal && selectedOffering && (
      <div className="customer-modal-overlay" onClick={() => setShowOfferingModal(false)}>
        <div className="customer-modal-content" onClick={(e) => e.stopPropagation()}>
          <div className="customer-modal-header">
            <h2>Clients for {selectedOffering.name}</h2>
            <button className="customer-modal-close" onClick={() => setShowOfferingModal(false)}>
              <FaTimes />
            </button>
          </div>

          <div className="customer-modal-body">
            {loadingOfferingClients ? (
              <div className="customer-modal-loading">Loading client details...</div>
            ) : offeringClients.length === 0 ? (
              <div className="customer-modal-error">No clients found for this offering</div>
            ) : (
              <>
                {/* Offering Statistics */}
                <div className="customer-details-section">
                  <h3>Offering Information</h3>
                  <div className="customer-details-grid">
                    <div className="customer-detail-item">
                      <span className="detail-label">Name:</span>
                      <span className="detail-value">{selectedOffering.name}</span>
                    </div>
                    <div className="customer-detail-item">
                      <span className="detail-label">Type:</span>
                      <span className="detail-value" style={{ textTransform: 'capitalize' }}>
                        {selectedOffering.type}
                      </span>
                    </div>
                    <div className="customer-detail-item">
                      <span className="detail-label">Total Quantity Sold:</span>
                      <span className="detail-value">{selectedOffering.quantity}</span>
                    </div>
                    <div className="customer-detail-item">
                      <span className="detail-label">Total Revenue:</span>
                      <span className="detail-value" style={{ color: '#10b981', fontWeight: '600' }}>
                        {formatCurrency(selectedOffering.revenue)}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Top Statistics */}
                <div className="customer-details-section">
                  <h3>Client Statistics</h3>
                  <div className="customer-stats-grid">
                    <div className="customer-stat-card">
                      <div className="stat-label">Total Clients</div>
                      <div className="stat-value">
                        {offeringClients.length}
                      </div>
                      <div className="stat-description">Customers who purchased</div>
                    </div>
                    <div className="customer-stat-card">
                      <div className="stat-label">Total Purchases</div>
                      <div className="stat-value">
                        {offeringClients.reduce((sum, client) => sum + (client.purchase_count || 0), 0)}
                      </div>
                      <div className="stat-description">Total times purchased</div>
                    </div>
                    <div className="customer-stat-card">
                      <div className="stat-label">Average per Client</div>
                      <div className="stat-value revenue-stat">
                        {formatCurrency(
                          offeringClients.length > 0
                            ? offeringClients.reduce((sum, client) => sum + (client.total_spent || 0), 0) / offeringClients.length
                            : 0
                        )}
                      </div>
                      <div className="stat-description">Average spending per client</div>
                    </div>
                  </div>
                </div>

                {/* Clients List */}
                <div className="customer-details-section">
                  <h3>Clients List ({offeringClients.length})</h3>
                  <div className="table-container" style={{ marginTop: '1rem' }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th className="text-left col-number">#</th>
                          <th className="text-left">Customer Name</th>
                          <th className="text-left">Mobile</th>
                          <th className="text-left col-count">Purchases</th>
                          <th className="text-left col-revenue">Total Spent</th>
                          <th className="text-left">Last Purchase</th>
                        </tr>
                      </thead>
                      <tbody>
                        {offeringClients.map((client, index) => (
                          <tr key={client.customer_id || index}>
                            <td className="text-left col-number">{index + 1}</td>
                            <td className="text-left">{client.customer_name || '-'}</td>
                            <td className="text-left">{client.mobile || '-'}</td>
                            <td className="text-left col-count">{client.purchase_count || 0}</td>
                            <td className="text-left col-revenue">
                              {formatCurrency(client.total_spent || 0)}
                            </td>
                            <td className="text-left">{formatDate(client.last_purchase_date)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    )}
    </PageTransition>
  )
}

// Staff only see their own weekly sales - never the shop-wide stats,
// staff leaderboard, or other people's revenue that ManagerOwnerDashboard
// shows. Resets weekly for the same reason as the backend: it's a fresh
// Mon-Sun query every load, not a stored counter.
const StaffWeekSalesView = () => {
  const [myWeekSales, setMyWeekSales] = useState(null)
  const [myIncentive, setMyIncentive] = useState(null)
  const [loadingSales, setLoadingSales] = useState(true)
  const [loadingIncentive, setLoadingIncentive] = useState(true)
  const [salesError, setSalesError] = useState(false)
  const [incentiveError, setIncentiveError] = useState(false)

  useEffect(() => {
    let cancelled = false
    const fetchSelfDashboard = async () => {
      setLoadingSales(true)
      setLoadingIncentive(true)
      setSalesError(false)
      setIncentiveError(false)
      try {
        const [salesResponse, incentiveResponse] = await Promise.all([
          apiGet('/api/dashboard/my-week-sales'),
          apiGet('/api/reports/my-incentive'),
        ])

        if (!salesResponse.ok) throw new Error('Failed to fetch weekly sales')
        const salesData = await salesResponse.json()
        if (!cancelled) setMyWeekSales(salesData)

        if (!incentiveResponse.ok) throw new Error('Failed to fetch incentive progress')
        const incentiveData = await incentiveResponse.json()
        if (!cancelled) setMyIncentive(incentiveData)
      } catch (err) {
        console.error('Error fetching staff self dashboard:', err)
        if (!cancelled) {
          setSalesError(true)
          setIncentiveError(true)
        }
      } finally {
        if (!cancelled) {
          setLoadingSales(false)
          setLoadingIncentive(false)
        }
      }
    }
    fetchSelfDashboard()
    return () => { cancelled = true }
  }, [])

  const formatMoney = (amount) => (
    `\u20B9${Number(amount || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
  )

  const formatPeriod = (period) => {
    if (!period?.start_date || !period?.end_date) return 'This month'
    return `${period.start_date} to ${period.end_date}`
  }

  const performance = myIncentive?.performance || {}
  const earnings = myIncentive?.earnings || {}
  const progress = Math.min(Number(earnings.target_progress_percent || 0), 100)
  const incentiveStatusLabel = earnings.incentive_status === 'earned'
    ? 'Target Achieved'
    : earnings.incentive_status === 'target_not_met'
      ? 'In Progress'
      : 'Not Configured'

  return (
    <PageTransition>
      <div className="dashboard">
        <Header title="Dashboard" />
        <div className="staff-self-dashboard">
          <div className="my-week-sales-card">
          {loadingSales ? (
            <StatSkeleton count={1} />
          ) : salesError ? (
            <div className="my-week-sales-error">Unable to load this week's sales</div>
          ) : (
            <>
              <div className="my-week-sales-label">Your Sales This Week</div>
              <div className="my-week-sales-value">
                ₹{(myWeekSales?.total_revenue ?? 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
              </div>
            </>
          )}
        </div>
          <div className="my-incentive-card">
            {loadingIncentive ? (
              <StatSkeleton count={3} />
            ) : incentiveError ? (
              <div className="my-week-sales-error">Unable to load your incentive progress</div>
            ) : (
              <>
                <div className="my-incentive-header">
                  <div>
                    <div className="my-week-sales-label">My Incentive Progress</div>
                    <div className="my-incentive-period">{formatPeriod(myIncentive?.period)}</div>
                  </div>
                  <span className={`my-incentive-status ${earnings.incentive_status || 'not_configured'}`}>
                    {incentiveStatusLabel}
                  </span>
                </div>

                <div className="my-incentive-primary">
                  <div>
                    <span>Performance Revenue</span>
                    <strong>{formatMoney(performance.total_revenue)}</strong>
                  </div>
                  <div>
                    <span>Target</span>
                    <strong>
                      {earnings.incentive_status === 'not_configured' ? 'Plan not set' : formatMoney(earnings.incentive_threshold)}
                    </strong>
                  </div>
                  <div>
                    <span>Need To Start Incentive</span>
                    <strong>
                      {earnings.incentive_status === 'not_configured' ? 'Plan not set' : formatMoney(earnings.revenue_to_target)}
                    </strong>
                  </div>
                </div>

                <div className="my-incentive-progress-row">
                  <div className="my-incentive-progress-top">
                    <span>Target Progress</span>
                    <strong>{Number(earnings.target_progress_percent || 0).toFixed(2)}%</strong>
                  </div>
                  <div className="my-incentive-progress-track">
                    <span style={{ width: `${progress}%` }}></span>
                  </div>
                </div>

                <div className="my-incentive-metrics">
                  <div>
                    <span>Commission</span>
                    <strong>{formatMoney(earnings.commission_earned)}</strong>
                    <small>{Number(earnings.commission_rate || 0).toFixed(2)}% of revenue</small>
                  </div>
                  <div>
                    <span>Incentive Bonus</span>
                    <strong>{formatMoney(earnings.incentive_amount)}</strong>
                    <small>{Number(earnings.incentive_rate || 0).toFixed(2)}% above target</small>
                  </div>
                  <div>
                    <span>Estimated Extra Earning</span>
                    <strong>{formatMoney(earnings.variable_pay)}</strong>
                    <small>Commission + incentive</small>
                  </div>
                  <div>
                    <span>Bills Served</span>
                    <strong>{performance.bill_count || 0}</strong>
                    <small>{performance.item_count || 0} items</small>
                  </div>
                </div>

                <div className="my-incentive-guidance">
                  {earnings.guidance || myIncentive?.calculation_note}
                </div>
              </>
            )}
          </div>
      </div>
      </div>
    </PageTransition>
  )
}

const Dashboard = () => {
  const { user } = useAuth()
  if (user?.role === 'staff') {
    return <StaffWeekSalesView />
  }
  return <ManagerOwnerDashboard />
}

export default Dashboard

