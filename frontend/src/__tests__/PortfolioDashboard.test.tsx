import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PortfolioDashboard } from '../components/PortfolioDashboard'
import type { Position } from '../api/trading'

const mocks = vi.hoisted(() => ({
  listPositions: vi.fn(),
}))

vi.mock('../api/trading', () => ({
  listPositions: mocks.listPositions,
}))

vi.mock('../hooks/usePortfolio', () => ({
  useLatestPortfolioSnapshot: () => ({
    data: {
      total_equity: '10000',
      total_pnl: '250',
      unrealized_pnl: '50',
      realized_pnl: '200',
      quote_currency: 'USD',
    },
    isLoading: false,
  }),
  usePortfolioSnapshots: () => ({ data: [], isLoading: false }),
}))

vi.mock('../stores/portfolioStore', () => ({
  usePortfolioStore: () => ({ timeRange: '1M', setTimeRange: () => undefined }),
}))

function position(overrides: Partial<Position> = {}): Position {
  return {
    symbol: 'ETHUSD',
    qty: '2',
    avg_entry: '1800',
    current_price: '1900',
    unrealized_pnl: '200',
    realized_pnl: '0',
    ...overrides,
  } as Position
}

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <PortfolioDashboard />
    </QueryClientProvider>,
  )
}

describe('PortfolioDashboard panel states (#170)', () => {
  beforeEach(() => {
    mocks.listPositions.mockReset()
  })

  it('renders the open positions once the query resolves', async () => {
    mocks.listPositions.mockResolvedValue([position()])
    renderView()

    expect(await screen.findByText('ETHUSD')).toBeTruthy()
    expect(screen.getByText('Open Positions (1)')).toBeTruthy()
    expect(screen.getByText('Total Equity')).toBeTruthy()
  })

  it('shows the empty state when there are no open positions', async () => {
    mocks.listPositions.mockResolvedValue([])
    renderView()

    expect(await screen.findByText('No open positions')).toBeTruthy()
  })

  it('surfaces a failed fetch instead of reporting no positions', async () => {
    // A dead backend must not read as "flat": that would hide an outage from the operator.
    mocks.listPositions.mockRejectedValue(new Error('positions unavailable'))
    renderView()

    expect(await screen.findByText('positions unavailable')).toBeTruthy()
    expect(screen.queryByText('No open positions')).toBeNull()
  })
})
