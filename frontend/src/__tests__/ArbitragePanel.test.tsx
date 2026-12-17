import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import ArbitragePanel from '../components/ArbitragePanel'
import type { ArbitrageOpportunity } from '../hooks/useArbitrage'

const mocks = vi.hoisted(() => ({
  useArbitrage: vi.fn(),
}))

vi.mock('../hooks/useArbitrage', () => ({
  useArbitrage: (options: unknown) => mocks.useArbitrage(options),
}))

function opportunity(overrides: Partial<ArbitrageOpportunity> = {}): ArbitrageOpportunity {
  return {
    symbol: 'BTCUSD',
    buy_exchange: 'bitfinex',
    sell_exchange: 'binance',
    buy_price: 100,
    sell_price: 105,
    spread_pct: 5,
    net_profit: 4.28,
    net_profit_pct: 4.28,
    total_fees: 0.71,
    ...overrides,
  }
}

function loaded(opportunities: ArbitrageOpportunity[] = [opportunity()]) {
  return { data: { opportunities }, isLoading: false, error: null }
}

describe('ArbitragePanel panel states (#170)', () => {
  beforeEach(() => {
    mocks.useArbitrage.mockReset()
  })

  it('renders the spreads it fetched', () => {
    mocks.useArbitrage.mockReturnValue(loaded())

    render(<ArbitragePanel exchanges={['bitfinex', 'binance']} timeframe="1h" />)

    expect(screen.getByText('BTCUSD')).toBeTruthy()
    expect(screen.getByText('Cross-exchange spreads')).toBeTruthy()
  })

  it('shows the empty state when no spread clears the threshold', () => {
    mocks.useArbitrage.mockReturnValue(loaded([]))

    render(<ArbitragePanel exchanges={['bitfinex', 'binance']} timeframe="1h" />)

    expect(screen.getByText('No cross-exchange spreads above threshold.')).toBeTruthy()
  })

  it('surfaces a failed fetch instead of an empty table', () => {
    mocks.useArbitrage.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('Failed to fetch arbitrage opportunities'),
    })

    render(<ArbitragePanel exchanges={['bitfinex', 'binance']} timeframe="1h" />)

    expect(screen.getByText('Failed to fetch arbitrage opportunities')).toBeTruthy()
    expect(screen.queryByText('No cross-exchange spreads above threshold.')).toBeNull()
  })
})
