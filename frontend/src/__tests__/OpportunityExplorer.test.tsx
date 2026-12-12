import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import OpportunityExplorer from '../components/OpportunityExplorer'

type Signal = {
  score: number
  symbol: string
  timeframe: string
  side: 'BUY' | 'SELL'
  signals: string[]
  created_at: string
}

function signal(overrides: Partial<Signal> = {}): Signal {
  return {
    score: 82,
    symbol: 'BTCUSD',
    timeframe: '1h',
    side: 'BUY',
    signals: ['rsi', 'macd'],
    created_at: '2026-12-12T10:00:00+00:00',
    ...overrides,
  }
}

function okFetch(signals: Signal[]) {
  return vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ signals }) })
}

describe('OpportunityExplorer panel states (#170)', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', okFetch([signal()]))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('renders the opportunities it fetched', async () => {
    render(<OpportunityExplorer />)

    expect(await screen.findByText('BTCUSD')).toBeTruthy()
    expect(screen.getByText('1 opportunities')).toBeTruthy()
  })

  it('shows the empty state when the backend returns no signals', async () => {
    vi.stubGlobal('fetch', okFetch([]))
    render(<OpportunityExplorer />)

    expect(await screen.findByText('No opportunities found')).toBeTruthy()
  })

  it('distinguishes a filter that matches nothing from an empty dataset', async () => {
    // Only BUY opportunities exist, so the SELL filter is empty while data is not.
    render(<OpportunityExplorer />)
    await screen.findByText('BTCUSD')

    fireEvent.click(screen.getByRole('button', { name: 'SELL' }))

    expect(await screen.findByText('No SELL opportunities match the current filter')).toBeTruthy()
    expect(screen.queryByText('No opportunities found')).toBeNull()
    // The controls stay reachable, otherwise the operator is stuck in the empty filter.
    expect(screen.getByRole('button', { name: 'ALL' })).toBeTruthy()
  })

  it('surfaces a failed fetch instead of an empty table', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 500, json: async () => ({}) }),
    )
    render(<OpportunityExplorer />)

    expect(await screen.findByText('Failed to fetch opportunities: 500')).toBeTruthy()
    expect(screen.queryByText('No opportunities found')).toBeNull()
  })
})
