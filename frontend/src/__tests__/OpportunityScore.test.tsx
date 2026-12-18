import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import OpportunityScore from '../components/OpportunityScore'
import type { OpportunitySignal, SignalHistory } from '../api/signals'

const mocks = vi.hoisted(() => ({
  fetchSignal: vi.fn(),
  fetchSignalHistory: vi.fn(),
}))

vi.mock('../api/signals', () => ({
  fetchSignal: (...args: unknown[]) => mocks.fetchSignal(...args),
  fetchSignalHistory: (...args: unknown[]) => mocks.fetchSignalHistory(...args),
}))

const signal: OpportunitySignal = {
  symbol: 'BTCUSD',
  timeframe: '1h',
  score: 72,
  side: 'BUY',
  signals: [{ code: 'RSI', side: 'BUY', strength: 80, value: '28', reason: 'oversold' }],
  created_at: 1766000000000,
}

const history: SignalHistory[] = [{ timestamp: 1766000000000, score: 70, side: 'BUY' }]

describe('OpportunityScore panel states (#170)', () => {
  beforeEach(() => {
    mocks.fetchSignal.mockReset()
    mocks.fetchSignalHistory.mockReset()
  })

  it('renders the signal it fetched', async () => {
    mocks.fetchSignal.mockResolvedValue(signal)
    mocks.fetchSignalHistory.mockResolvedValue(history)

    render(<OpportunityScore symbol="BTCUSD" refreshIntervalMs={60000} />)

    expect(await screen.findByText('Opportunity Score')).toBeTruthy()
    expect(screen.getByText('72')).toBeTruthy()
    expect(screen.getByText('BUY')).toBeTruthy()
    expect(screen.getByText('Score History (24 points)')).toBeTruthy()
  })

  it('shows the empty state when no signal is available', async () => {
    mocks.fetchSignal.mockResolvedValue(null)
    mocks.fetchSignalHistory.mockResolvedValue([])

    render(<OpportunityScore symbol="BTCUSD" refreshIntervalMs={60000} />)

    expect(await screen.findByText('No signal available for BTCUSD')).toBeTruthy()
  })

  it('shows the error from a failed fetch', async () => {
    mocks.fetchSignal.mockRejectedValue(new Error('signal backend down'))
    mocks.fetchSignalHistory.mockResolvedValue([])

    render(<OpportunityScore symbol="BTCUSD" refreshIntervalMs={60000} />)

    expect(await screen.findByText('signal backend down')).toBeTruthy()
    expect(screen.getByText('Error')).toBeTruthy()
  })
})
