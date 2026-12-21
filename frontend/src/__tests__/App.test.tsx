import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act, within, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from '../App'

// Mock API modules
vi.mock('../api/trading', () => ({
  placeOrder: vi.fn(),
  listOrders: vi.fn().mockResolvedValue([]),
  cancelOrder: vi.fn(),
  listPositions: vi.fn().mockResolvedValue([]),
  closePosition: vi.fn(),
}))

vi.mock('../api/marketCap', () => ({
  fetchMarketCap: vi.fn().mockResolvedValue({ rankings: {}, source: 'fallback' }),
}))

vi.mock('../api/candleStream', () => ({
  createCandleStream: vi.fn().mockReturnValue({
    subscribe: vi.fn(),
    close: vi.fn(),
    disconnect: vi.fn(),
  }),
}))

vi.mock('../components/PerformanceCharts', () => ({
  default: () => null,
}))

const chartMock = vi.hoisted(() => ({
  CandlestickChart: vi.fn((_props: { candles?: Array<Record<string, number>> }) => null),
}))

vi.mock('../components/CandlestickChart', () => ({
  default: chartMock.CandlestickChart,
}))

vi.mock('../api/systemStatus', () => ({
  fetchSystemStatus: vi.fn().mockResolvedValue({
    backend: { status: 'ok', uptime_seconds: 100 },
    database: { status: 'ok', connected: true, latency_ms: 12 },
    timestamp: 0,
  }),
}))

describe('App Component', () => {
  beforeEach(() => {
    vi.spyOn(window.localStorage, 'getItem').mockReturnValue('dark')
    vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => undefined)
    vi.spyOn(window.localStorage, 'removeItem').mockImplementation(() => undefined)

    // Mock fetch to avoid network calls in jsdom and prevent invalid URL errors
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ candles: [] }),
    } as Response))

  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('renders without crashing', () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    )
    expect(container.firstChild).toBeTruthy()
  })

  it('renders the main application layout', () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    )
    // Check that the app container exists with a more specific selector
    // The main container uses h-screen, not min-h-screen
    const appElement = document.querySelector('[class*="h-screen"]')
    expect(appElement).toBeInTheDocument()
  })

  it('applies dark mode by default', () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    )
    // Verify the component is rendered and dark mode class is applied
    expect(container.firstChild).toBeTruthy()
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })
})


function jsonResponse(body: unknown, status = 200): Response {
  const text = typeof body === 'string' ? body : JSON.stringify(body)
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => text,
    json: async () => JSON.parse(text),
  } as Response
}

function mockApi(overrides: Record<string, () => Response | Promise<Response>> = {}) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === 'string' ? input : input.toString()
    for (const [prefix, factory] of Object.entries(overrides)) {
      if (url.includes(prefix)) return Promise.resolve(factory())
    }
    if (url.startsWith('/api/wallet/balances')) {
      return Promise.resolve(jsonResponse({ balances: [], source: 'bitfinex' }))
    }
    if (url.startsWith('/api/signals')) return Promise.resolve(jsonResponse({ signals: [] }))
    if (url.startsWith('/api/market-watch')) return Promise.resolve(jsonResponse({ symbols: [] }))
    if (url.startsWith('/api/candles/available')) return Promise.resolve(jsonResponse({ pairs: [] }))
    if (url.startsWith('/api/candles')) return Promise.resolve(jsonResponse({ candles: [] }))
    if (url.startsWith('/api/gaps/summary')) {
      return Promise.resolve(jsonResponse({ open_gaps: 0, repaired_24h: 0, oldest_open_gap: null }))
    }
    return Promise.resolve(jsonResponse({}))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}


function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise
  })
  return { promise, resolve }
}


function panelFor(title: string): HTMLElement {
  const panelTitle = screen
    .getAllByText(title)
    .find((el) => el.closest('details') !== null)
  const details = panelTitle?.closest('details')
  if (!details) throw new Error(`No Panel found for title "${title}"`)
  return details
}

function renderApp() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  )
}

const walletBalance = {
  type: 'exchange',
  currency: 'USD',
  balance: 1234.5,
  available: 1200,
}

describe('App view states through StatefulPanel (#170)', () => {
  beforeEach(() => {
    vi.spyOn(window.localStorage, 'getItem').mockReturnValue('dark')
    vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => undefined)
    vi.spyOn(window.localStorage, 'removeItem').mockImplementation(() => undefined)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('renders wallet balances in the dashboard card and the wallet view', async () => {
    mockApi({
      '/api/wallet/balances': () =>
        jsonResponse({ balances: [walletBalance], source: 'bitfinex' }),
    })
    renderApp()

    expect(await screen.findByText('1234.50')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Wallet/ }))

    expect(await screen.findByText('Wallet Balances')).toBeTruthy()
    expect(screen.getAllByText('1234.50').length).toBeGreaterThan(0)
    expect(screen.getByText('USD')).toBeTruthy()
  })

  it('shows the empty wallet messages in the dashboard card and the wallet view', async () => {
    mockApi({
      '/api/wallet/balances': () => jsonResponse({ balances: [], source: 'bitfinex' }),
    })
    renderApp()

    expect(await screen.findByText('No balances available')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Wallet/ }))

    expect(await screen.findByText('No balances')).toBeTruthy()
  })

  it('shows the wallet error in the dashboard card and the wallet view', async () => {
    mockApi({ '/api/wallet/balances': () => jsonResponse({}, 503) })
    renderApp()

    expect(await screen.findByText(/Unable to load wallet balances/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Wallet/ }))

    expect(await screen.findByText('Wallet Balances')).toBeTruthy()
    expect(screen.getByText(/Unable to load wallet balances/)).toBeTruthy()
  })

  it('renders opportunity signals through the shared panel', async () => {
    mockApi({
      '/api/signals': () =>
        jsonResponse({
          signals: [
            {
              symbol: 'ETHUSD',
              timeframe: '1h',
              score: 72,
              side: 'BUY',
              price: 3000,
              change_24h: 2.5,
              rsi: 55,
              signals: [{ side: 'BUY', reason: 'momentum' }],
            },
          ],
        }),
    })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Opportunities/ }))

    expect(await screen.findByText('ETHUSD')).toBeTruthy()
    expect(screen.getByText('Trading Opportunities')).toBeTruthy()
  })

  it('shows the opportunities empty state', async () => {
    mockApi({ '/api/signals': () => jsonResponse({ signals: [] }) })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Opportunities/ }))

    expect(await screen.findByText('No opportunities detected')).toBeTruthy()
  })

  it('shows the opportunities error state', async () => {
    mockApi({ '/api/signals': () => jsonResponse({}, 500) })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Opportunities/ }))

    expect(await screen.findByText(/Unable to load signals/)).toBeTruthy()
    expect(screen.queryByText('No opportunities detected')).toBeNull()
  })

  it('renders market watch rows through the shared panel', async () => {
    mockApi({
      '/api/market-watch': () =>
        jsonResponse({
          symbols: [
            {
              symbol: 'ADAUSD',
              price: 1.23,
              change_1h: 0.1,
              change_24h: -1.5,
              rsi: 45,
              ema_trend: 'bearish',
            },
          ],
        }),
    })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Market Watch/ }))

    expect(await screen.findByText('ADAUSD')).toBeTruthy()
  })

  it('shows the market watch empty and error states', async () => {
    mockApi({ '/api/market-watch': () => jsonResponse({ symbols: [] }) })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Market Watch/ }))

    expect(await screen.findByText('Loading market data...')).toBeTruthy()
  })

  it('shows the market watch error state', async () => {
    mockApi({ '/api/market-watch': () => jsonResponse({}, 500) })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Market Watch/ }))

    expect(await screen.findByText(/Unable to load market watch/)).toBeTruthy()
  })

  it('shows the dashboard chart panel empty state', async () => {
    mockApi({ '/api/candles?': () => jsonResponse({ candles: [] }) })
    renderApp()

    expect(await screen.findByText('No candle data.')).toBeTruthy()
  })

  it('shows the dashboard chart panel error state', async () => {
    mockApi({ '/api/candles?': () => jsonResponse({}, 500) })
    renderApp()

    expect(await screen.findByText(/candles from DB/)).toBeTruthy()
  })

  it('shows the shared loading state while the wallet request is pending', async () => {
    const wallet = deferred<Response>()
    mockApi({ '/api/wallet/balances': () => wallet.promise })
    renderApp()

    const card = panelFor('Wallet')
    expect(await within(card).findByText('Loading...')).toBeTruthy()
    expect(within(card).queryByText('No balances available')).toBeNull()
    expect(within(card).queryByText('1234.50')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /Wallet/ }))

    expect(await screen.findByText('Wallet Balances')).toBeTruthy()
    const view = panelFor('Wallet Balances')
    expect(within(view).getByText('Loading...')).toBeTruthy()
    expect(within(view).queryByText('No balances')).toBeNull()

    await act(async () => {
      wallet.resolve(jsonResponse({ balances: [walletBalance], source: 'bitfinex' }))
    })

    expect(await within(view).findByText('1234.50')).toBeTruthy()
    expect(within(view).queryByText('Loading...')).toBeNull()
    expect(within(view).queryByText('No balances')).toBeNull()
  })

  it('shows the shared loading state while the chart request is pending', async () => {
    const candles = deferred<Response>()
    mockApi({ '/api/candles?': () => candles.promise })
    renderApp()

    const chart = panelFor('Chart')
    expect(await within(chart).findByText('Loading...')).toBeTruthy()
    expect(within(chart).queryByText('No candle data.')).toBeNull()

    await act(async () => {
      candles.resolve(jsonResponse({ candles: [] }))
    })

    expect(await within(chart).findByText('No candle data.')).toBeTruthy()
    expect(within(chart).queryByText('Loading...')).toBeNull()
  })

  it('renders the chart child when candle data arrives', async () => {
    chartMock.CandlestickChart.mockClear()
    mockApi({
      '/api/candles?': () =>
        jsonResponse({ candles: [{ t: 1700000000000, o: 100, h: 110, l: 90, c: 105, v: 10 }] }),
    })
    renderApp()

    const chart = panelFor('Chart')
    await waitFor(() => {
      expect(chartMock.CandlestickChart).toHaveBeenCalled()
    })

    expect(within(chart).queryByText('No candle data.')).toBeNull()
    expect(within(chart).queryByText('Loading...')).toBeNull()
    const props = chartMock.CandlestickChart.mock.calls.at(-1)?.[0]
    expect(props?.candles).toHaveLength(1)
    expect(props?.candles?.[0]).toMatchObject({ time: 1700000000, open: 100, close: 105 })
  })

  it('loads the alerts view through the /api/alerts prefix', async () => {
    const fetchMock = mockApi({
      '/api/alerts': () => jsonResponse({ alerts: [], count: 0 }),
    })
    renderApp()

    fireEvent.click(screen.getByRole('button', { name: /Alerts/ }))

    expect(
      await screen.findByText('No alerts found. Create your first alert to get started!')
    ).toBeTruthy()
    const urls = fetchMock.mock.calls.map(([input]) => String(input))
    expect(urls.some((url) => url.startsWith('/api/alerts/'))).toBe(true)
  })

  it('passes second-based candle times in the Chart view', async () => {
    chartMock.CandlestickChart.mockClear()
    mockApi({
      '/api/candles?': () =>
        jsonResponse({ candles: [{ t: 1700000000000, o: 100, h: 110, l: 90, c: 105, v: 10 }] }),
    })
    renderApp()
    await waitFor(() => expect(chartMock.CandlestickChart).toHaveBeenCalled())
    chartMock.CandlestickChart.mockClear()

    fireEvent.click(screen.getByRole('button', { name: /Chart$/ }))
    await waitFor(() => expect(chartMock.CandlestickChart).toHaveBeenCalled())

    const props = chartMock.CandlestickChart.mock.calls.at(-1)?.[0]
    expect(props?.candles).toHaveLength(1)
    expect(props?.candles?.[0]).toMatchObject({ time: 1700000000, open: 100, close: 105 })
  })
})
