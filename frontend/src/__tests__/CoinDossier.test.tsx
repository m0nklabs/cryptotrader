import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import CoinDossier from '../components/CoinDossier'

const entry = {
  id: 1,
  exchange: 'bitfinex',
  symbol: 'BTCUSD',
  entry_date: '2026-12-18',
  price: 90000,
  change_24h: 1.5,
  change_7d: 2.0,
  volume_24h: 1000,
  rsi: 55,
  macd_signal: 'bullish',
  ema_trend: 'up',
  support_level: 88000,
  resistance_level: 92000,
  signal_score: 3,
  stats_summary: 'Steady uptrend',
  predicted_direction: 'up',
  predicted_target: 95000,
  predicted_timeframe: '1d',
  prediction_correct: null,
  model_used: 'test',
  tokens_used: 100,
  generation_time_ms: 1000,
  created_at: null,
}

function jsonResponse(body: unknown, ok = true, status = 200) {
  return Promise.resolve({ ok, status, json: async () => body } as Response)
}

function mockFetch({ latest }: { latest: () => Promise<Response> }) {
  const fetchMock = vi.fn((url: string) => {
    if (url.startsWith('/dossier/latest')) {
      return latest()
    }
    return jsonResponse({ state: 'idle' })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('CoinDossier panel states (#170)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows the shared loading state while the latest dossiers are pending', () => {
    mockFetch({ latest: () => new Promise<Response>(() => {}) })

    render(<CoinDossier exchange="bitfinex" />)

    expect(screen.getByText('Loading...')).toBeTruthy()
    expect(screen.queryByText('No Dossiers Yet')).toBeNull()
  })

  it('shows the fetch error instead of the empty state when the latest fetch fails', async () => {
    mockFetch({ latest: () => jsonResponse({}, false, 500) })

    render(<CoinDossier exchange="bitfinex" />)

    expect(await screen.findByText('Failed to fetch: 500')).toBeTruthy()
    expect(screen.queryByText('No Dossiers Yet')).toBeNull()
  })

  it('clears the fetch error when a later latest fetch returns no dossiers', async () => {
    let latestCalls = 0
    mockFetch({
      latest: () => {
        latestCalls += 1
        return latestCalls === 1 ? jsonResponse({}, false, 500) : jsonResponse({ entries: [] })
      },
    })

    const { rerender } = render(<CoinDossier exchange="bitfinex" />)
    expect(await screen.findByText('Failed to fetch: 500')).toBeTruthy()

    rerender(<CoinDossier exchange="binance" />)

    expect(await screen.findByText('No Dossiers Yet')).toBeTruthy()
    expect(screen.queryByText('Failed to fetch: 500')).toBeNull()
  })

  it('shows the empty state with its queue action when there are no dossiers', async () => {
    mockFetch({ latest: () => jsonResponse({ entries: [] }) })

    render(<CoinDossier exchange="bitfinex" />)

    expect(await screen.findByText('No Dossiers Yet')).toBeTruthy()
    expect(screen.getByRole('button', { name: /Queue All Dossiers/ })).toBeTruthy()
  })

  it('renders the dossier list after a successful fetch', async () => {
    mockFetch({ latest: () => jsonResponse({ entries: [entry] }) })

    render(<CoinDossier exchange="bitfinex" />)

    expect(await screen.findByText('BTCUSD')).toBeTruthy()
    expect(screen.getByText('Dossiers (1)')).toBeTruthy()
    expect(screen.queryByText('No Dossiers Yet')).toBeNull()
  })

  it('keeps the loaded list with a banner when a queue action fails', async () => {
    const fetchMock = mockFetch({ latest: () => jsonResponse({ entries: [entry] }) })
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation((url: string) => {
      if (url.startsWith('/dossier/generate-all')) {
        return jsonResponse({}, false, 500)
      }
      return base(url)
    })

    render(<CoinDossier exchange="bitfinex" />)
    expect(await screen.findByText('BTCUSD')).toBeTruthy()

    fireEvent.click(screen.getByTitle('Queue dossier generation for all coins (staggered)'))

    expect(await screen.findByText('Queue failed: 500')).toBeTruthy()
    expect(screen.getByText('BTCUSD')).toBeTruthy()
  })

  it('keeps the empty state and its queue button when the queue action fails', async () => {
    const fetchMock = mockFetch({ latest: () => jsonResponse({ entries: [] }) })
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation((url: string) => {
      if (url.startsWith('/dossier/generate-all')) {
        return jsonResponse({}, false, 500)
      }
      return base(url)
    })

    render(<CoinDossier exchange="bitfinex" />)
    expect(await screen.findByText('No Dossiers Yet')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Queue All Dossiers/ }))

    expect(await screen.findByText('Queue failed: 500')).toBeTruthy()
    expect(screen.getByText('No Dossiers Yet')).toBeTruthy()
    expect(screen.getByRole('button', { name: /Queue All Dossiers/ })).toBeTruthy()
  })

  it('keeps the loaded list with a banner when a later latest fetch fails', async () => {
    let latestCalls = 0
    mockFetch({
      latest: () => {
        latestCalls += 1
        return latestCalls === 1 ? jsonResponse({ entries: [entry] }) : jsonResponse({}, false, 502)
      },
    })

    const { rerender } = render(<CoinDossier exchange="bitfinex" />)
    expect(await screen.findByText('BTCUSD')).toBeTruthy()

    rerender(<CoinDossier exchange="binance" />)

    expect(await screen.findByText('Failed to fetch: 502')).toBeTruthy()
    expect(screen.getByText('BTCUSD')).toBeTruthy()
    expect(screen.queryByText('No Dossiers Yet')).toBeNull()
  })
})
