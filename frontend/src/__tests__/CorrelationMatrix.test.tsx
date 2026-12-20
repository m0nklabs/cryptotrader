import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import CorrelationMatrix from '../components/CorrelationMatrix'

const mocks = vi.hoisted(() => ({
  useCorrelation: vi.fn(),
}))

vi.mock('../hooks/useCorrelation', () => ({
  useCorrelation: (...args: unknown[]) => mocks.useCorrelation(...args),
}))

const symbols = ['BTCUSD', 'ETHUSD']

const correlation = {
  symbols,
  matrix: [
    [1, 0.8],
    [0.8, 1],
  ],
  lookback_days: 30,
  data_points: 120,
  start_time: '2026-01-01T00:00:00Z',
  end_time: '2026-02-01T00:00:00Z',
}

describe('CorrelationMatrix (#170)', () => {
  beforeEach(() => {
    mocks.useCorrelation.mockReset()
  })

  it('requires at least two symbols before requesting correlation', () => {
    mocks.useCorrelation.mockReturnValue({ data: null, loading: false, error: null })

    render(<CorrelationMatrix symbols={['BTCUSD']} />)

    expect(screen.getByText('Select at least 2 symbols to view correlation')).toBeTruthy()
  })

  it('rejects more than fifteen symbols', () => {
    mocks.useCorrelation.mockReturnValue({ data: null, loading: false, error: null })

    render(<CorrelationMatrix symbols={Array.from({ length: 16 }, (_, i) => `S${i}`)} />)

    expect(screen.getByText(/Too many symbols selected \(16\)/)).toBeTruthy()
  })

  it('shows the shared loading state', () => {
    mocks.useCorrelation.mockReturnValue({ data: null, loading: true, error: null })

    render(<CorrelationMatrix symbols={symbols} />)

    expect(screen.getByText('Loading...')).toBeTruthy()
  })

  it('shows the hook error', () => {
    mocks.useCorrelation.mockReturnValue({
      data: null,
      loading: false,
      error: 'Server error (500)',
    })

    render(<CorrelationMatrix symbols={symbols} />)

    expect(screen.getByText('Server error (500)')).toBeTruthy()
  })

  it('shows the empty state without data', () => {
    mocks.useCorrelation.mockReturnValue({ data: null, loading: false, error: null })

    render(<CorrelationMatrix symbols={symbols} />)

    expect(screen.getByText('No correlation data available')).toBeTruthy()
  })

  it('shows the empty state when the matrix is empty', () => {
    mocks.useCorrelation.mockReturnValue({
      data: { ...correlation, matrix: [] },
      loading: false,
      error: null,
    })

    render(<CorrelationMatrix symbols={symbols} />)

    expect(screen.getByText('No correlation data available')).toBeTruthy()
  })

  it('renders the matrix and refetches when the lookback changes', () => {
    mocks.useCorrelation.mockReturnValue({ data: correlation, loading: false, error: null })

    render(<CorrelationMatrix symbols={symbols} />)

    expect(screen.getByText('Lookback:')).toBeTruthy()
    expect(screen.getByText('120 data points')).toBeTruthy()
    expect(screen.getAllByText('BTCUSD').length).toBeGreaterThan(0)
    expect(screen.getAllByText('1.000').length).toBe(2)
    expect(screen.getAllByText('0.800').length).toBe(2)

    fireEvent.click(screen.getByRole('button', { name: '90d' }))

    expect(mocks.useCorrelation).toHaveBeenLastCalledWith(symbols, 'bitfinex', '1d', 90)
  })
})
