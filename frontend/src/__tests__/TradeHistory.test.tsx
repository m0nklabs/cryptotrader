import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TradeHistory } from '../components/TradeHistory'
import type { Trade } from '../api/tradeHistory'

const mocks = vi.hoisted(() => ({
  listTrades: vi.fn(),
  getOrderAuditLog: vi.fn(),
}))

vi.mock('../api/tradeHistory', () => ({
  listTrades: mocks.listTrades,
  getOrderAuditLog: mocks.getOrderAuditLog,
}))

function trade(overrides: Partial<Trade> = {}): Trade {
  return {
    id: 1,
    symbol: 'BTCUSD',
    exchange: 'bitfinex',
    side: 'BUY',
    execution_time: '2026-12-08T10:00:00+00:00',
    quantity: '0.5',
    price: '48000',
    quote_qty: '24000',
    fee: '12',
    trade_type: 'market',
    ...overrides,
  } as Trade
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TradeHistory />
    </QueryClientProvider>,
  )
}

describe('TradeHistory panel states (#170)', () => {
  beforeEach(() => {
    mocks.listTrades.mockReset()
    mocks.getOrderAuditLog.mockReset()
  })

  it('renders the trades once the query resolves', async () => {
    mocks.listTrades.mockResolvedValue([trade()])
    renderView()

    expect(await screen.findByText('BTCUSD')).toBeTruthy()
    expect(screen.getByText('Executed Trades')).toBeTruthy()
  })

  it('shows the empty state when the query succeeds with no rows', async () => {
    mocks.listTrades.mockResolvedValue([])
    renderView()

    expect(await screen.findByText('No trades found')).toBeTruthy()
  })

  it('surfaces a failed fetch instead of reporting an empty history', async () => {
    // An unreachable backend is not "no trades": reporting empty would hide an outage.
    mocks.listTrades.mockRejectedValue(new Error('backend unreachable'))
    renderView()

    expect(await screen.findByText('backend unreachable')).toBeTruthy()
    expect(screen.queryByText('No trades found')).toBeNull()
  })
})
