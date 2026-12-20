import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { SystemPanel } from '../components/SystemPanel'

const mocks = vi.hoisted(() => ({
  useHealthCheck: vi.fn(),
}))

vi.mock('../hooks/useHealthCheck', () => ({
  useHealthCheck: () => mocks.useHealthCheck(),
}))

const loadedHealth = {
  overall: { status: 'ok' },
  api: { status: 'ok', uptime_seconds: 7200, message: 'API running' },
  database: {
    status: 'ok',
    message: 'Database connected',
    latency_ms: 12.3,
    details: { candle_count: 1234 },
  },
  ingestion: { status: 'ok', message: 'Ingestion active' },
}

describe('SystemPanel (#513)', () => {
  beforeEach(() => {
    mocks.useHealthCheck.mockReset()
  })

  it('renders the health it fetched', () => {
    mocks.useHealthCheck.mockReturnValue({ data: loadedHealth, isLoading: false, error: null })

    render(<SystemPanel />)

    expect(screen.getByText('System Health')).toBeTruthy()
    expect(screen.getByText('2h 0m')).toBeTruthy()
    expect(screen.getByText('12.3ms')).toBeTruthy()
    expect(screen.getByText('Ingestion')).toBeTruthy()
    expect(screen.getByText('Candles: 1,234')).toBeTruthy()
  })

  it('shows the loading state while health is pending', () => {
    mocks.useHealthCheck.mockReturnValue({ data: undefined, isLoading: true, error: null })

    render(<SystemPanel />)

    expect(screen.getByText('Loading...')).toBeTruthy()
  })

  it('shows the empty state when no health data is available without an error', () => {
    mocks.useHealthCheck.mockReturnValue({ data: undefined, isLoading: false, error: null })

    render(<SystemPanel />)

    expect(screen.getByText('System Health')).toBeTruthy()
    expect(screen.getByText('No health data available')).toBeTruthy()
  })

  it('treats a payload without overall as empty instead of crashing', () => {
    mocks.useHealthCheck.mockReturnValue({ data: {}, isLoading: false, error: null })

    render(<SystemPanel />)

    expect(screen.getByText('System Health')).toBeTruthy()
    expect(screen.getByText('No health data available')).toBeTruthy()
  })

  it('shows the error state when the health check fails', () => {
    mocks.useHealthCheck.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('health backend down'),
    })

    render(<SystemPanel />)

    expect(screen.getByText('Unable to fetch health status: health backend down')).toBeTruthy()
  })
})
