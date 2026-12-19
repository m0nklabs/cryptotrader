import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { RateLimitPanel } from '../components/RateLimitPanel'

const mocks = vi.hoisted(() => ({
  useRateLimit: vi.fn(),
}))

vi.mock('../hooks/useRateLimit', () => ({
  useRateLimit: () => mocks.useRateLimit(),
}))

const limit = {
  exchange: 'bitfinex',
  endpoint: 'ticker',
  limit: 60,
  used: 12,
  remaining: 48,
  usage_percent: 20,
  reset_at: 0,
  reset_in_seconds: 30,
  status: 'ok',
  window_seconds: 60,
}

describe('RateLimitPanel (#513)', () => {
  beforeEach(() => {
    mocks.useRateLimit.mockReset()
  })

  it('renders the tracked rate limits', () => {
    mocks.useRateLimit.mockReturnValue({
      data: { limits: [limit], count: 1 },
      isLoading: false,
      error: null,
      refetch: vi.fn(),
    })

    render(<RateLimitPanel />)

    expect(screen.getByText('Rate Limits')).toBeTruthy()
    expect(screen.getByText('bitfinex')).toBeTruthy()
    expect(screen.getByText('ticker')).toBeTruthy()
    expect(screen.getByText('12 / 60')).toBeTruthy()
    expect(screen.getByText('1 endpoint tracked')).toBeTruthy()
  })

  it('explains when no rate limit is tracked yet', () => {
    mocks.useRateLimit.mockReturnValue({
      data: { limits: [], count: 0 },
      isLoading: false,
      error: null,
      refetch: vi.fn(),
    })

    render(<RateLimitPanel />)

    expect(
      screen.getByText(
        'No rate limit data available. Rate limits are tracked automatically when making API requests.',
      ),
    ).toBeTruthy()
  })

  it('shows the empty message when no payload has arrived without an error', () => {
    mocks.useRateLimit.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: null,
      refetch: vi.fn(),
    })

    render(<RateLimitPanel />)

    expect(
      screen.getByText(
        'No rate limit data available. Rate limits are tracked automatically when making API requests.',
      ),
    ).toBeTruthy()
  })

  it('shows the shared loading state while rate limits are pending', () => {
    const refetch = vi.fn()
    mocks.useRateLimit.mockReturnValue({
      data: undefined,
      isLoading: true,
      error: null,
      refetch,
    })

    render(<RateLimitPanel />)

    expect(screen.getByText('Rate Limits')).toBeTruthy()
    expect(screen.getByText('Loading...')).toBeTruthy()
    fireEvent.click(screen.getByTitle('Refresh rate limits'))
    expect(refetch).toHaveBeenCalledTimes(1)
  })

  it('shows the error state when the rate limit fetch fails', () => {
    const refetch = vi.fn()
    mocks.useRateLimit.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('rate limit backend down'),
      refetch,
    })

    render(<RateLimitPanel />)

    expect(screen.getByText('Error loading rate limits: rate limit backend down')).toBeTruthy()
    fireEvent.click(screen.getByTitle('Refresh rate limits'))
    expect(refetch).toHaveBeenCalledTimes(1)
  })
})
