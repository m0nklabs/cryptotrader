import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import AlertManager from '../components/AlertManager'
import type { Alert } from '../api/alerts'

const mocks = vi.hoisted(() => ({
  useAlerts: vi.fn(),
}))

vi.mock('../hooks/useAlerts', () => ({
  useAlerts: (params: unknown) => mocks.useAlerts(params),
  useCreateAlert: () => ({ mutateAsync: vi.fn() }),
  useUpdateAlert: () => ({ mutateAsync: vi.fn() }),
  useDeleteAlert: () => ({ mutateAsync: vi.fn() }),
}))

vi.mock('../lib/notifications', () => ({
  requestNotificationPermission: vi.fn().mockResolvedValue('default'),
}))

function alert(overrides: Partial<Alert> = {}): Alert {
  return {
    id: 1,
    symbol: 'BTCUSD',
    exchange: 'bitfinex',
    timeframe: '1h',
    condition_type: 'price_above',
    operator: 'crosses_above',
    threshold_value: 60000,
    indicator_params: null,
    enabled: true,
    created_at: '2026-12-16T10:00:00+00:00',
    triggered_at: null,
    trigger_count: 0,
    ...overrides,
  }
}

function loaded(alerts: Alert[] = [alert()]) {
  return { data: { alerts, count: alerts.length }, isLoading: false, error: null }
}

describe('AlertManager panel states (#170)', () => {
  beforeEach(() => {
    mocks.useAlerts.mockReset()
  })

  it('renders the alerts it fetched', () => {
    mocks.useAlerts.mockReturnValue(loaded())

    render(<AlertManager />)

    expect(screen.getByText('BTCUSD / bitfinex')).toBeTruthy()
    expect(screen.getByText('1 alert total')).toBeTruthy()
  })

  it('shows the empty state when the operator has no alerts', () => {
    mocks.useAlerts.mockReturnValue(loaded([]))

    render(<AlertManager />)

    expect(
      screen.getByText('No alerts found. Create your first alert to get started!'),
    ).toBeTruthy()
  })

  it('distinguishes an empty filter result from an empty alert list', () => {
    // The filter is applied server-side. When it excludes everything the operator
    // must not be told to create their first alert: the list is not empty, the
    // filter is.
    mocks.useAlerts.mockImplementation((params?: { symbol?: string }) =>
      params?.symbol ? loaded([]) : loaded(),
    )

    render(<AlertManager />)
    fireEvent.change(screen.getByPlaceholderText('Filter by symbol...'), {
      target: { value: 'ETHUSD' },
    })

    expect(screen.getByText('No alerts match the current filter')).toBeTruthy()
    expect(
      screen.queryByText('No alerts found. Create your first alert to get started!'),
    ).toBeNull()
    // The controls stay reachable, otherwise the operator is stuck in the empty filter.
    expect(screen.getByPlaceholderText('Filter by symbol...')).toBeTruthy()
  })

  it('surfaces a failed fetch instead of an empty list', () => {
    mocks.useAlerts.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('Failed to fetch alerts'),
    })

    render(<AlertManager />)

    expect(screen.getByText('Failed to fetch alerts')).toBeTruthy()
    expect(screen.queryByText(/No alerts found/)).toBeNull()
  })
})
