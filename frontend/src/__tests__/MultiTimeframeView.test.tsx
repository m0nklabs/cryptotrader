import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, act, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import MultiTimeframeView from '../components/MultiTimeframeView'
import { useMultiChartStore } from '../stores/multiChartStore'
import type { OHLCV } from '../utils/indicators'

// lightweight-charts does not run in jsdom, so the chart leaves are stubbed.
vi.mock('../components/SyncedChart', () => ({
  default: ({ symbol, timeframe }: { symbol: string; timeframe: string }) => (
    <div>{`${symbol} ${timeframe}`}</div>
  ),
}))

const mockCandles: OHLCV[] = [
  { time: 1000, open: 100, high: 110, low: 90, close: 105, volume: 1000 },
]

describe('MultiTimeframeView (#170)', () => {
  beforeEach(() => {
    useMultiChartStore.setState({ charts: [], preset: 'swing', crosshairTime: null })
  })

  it('renders the preset selector and the swing charts', async () => {
    const fetchCandles = vi.fn(async () => mockCandles)

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)

    expect(screen.getByText('Timeframe Preset:')).toBeTruthy()
    expect(screen.getByText('Scalper')).toBeTruthy()
    expect(screen.getByText('Swing')).toBeTruthy()
    expect(screen.getByText('Position')).toBeTruthy()
    expect(await screen.findByText('BTCUSD 1h')).toBeTruthy()
    expect(screen.getByText('BTCUSD 4h')).toBeTruthy()
    expect(screen.getByText('BTCUSD 1d')).toBeTruthy()
    expect(fetchCandles).toHaveBeenCalledWith('BTCUSD', '1h')
  })

  it('shows the shared loading state while candles are pending', async () => {
    const fetchCandles = vi.fn(() => new Promise<OHLCV[]>(() => {}))

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)

    expect(await screen.findByText('Loading...')).toBeTruthy()
  })

  it('shows the error state when every chart fails to load', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const fetchCandles = vi.fn(async () => {
      throw new Error('backend down')
    })

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)

    expect(await screen.findByText('Failed to load candles (backend down)')).toBeTruthy()
    consoleError.mockRestore()
  })

  it('keeps the remaining charts when one fails and shows the empty state when none are visible', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const fetchCandles = vi.fn(async (_symbol: string, timeframe: string) => {
      if (timeframe === '1h') throw new Error('1h down')
      return mockCandles
    })

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)

    expect(await screen.findByText('BTCUSD 4h')).toBeTruthy()
    expect(screen.getByText('BTCUSD 1d')).toBeTruthy()
    expect(screen.getByText('Failed to load BTCUSD 1h: 1h down')).toBeTruthy()
    expect(screen.queryByText('BTCUSD 1h')).toBeNull()
    expect(screen.queryByText(/Failed to load candles/)).toBeNull()

    act(() => {
      useMultiChartStore.setState({
        charts: useMultiChartStore.getState().charts.map((chart) => ({ ...chart, visible: false })),
      })
    })

    expect(await screen.findByText('No charts configured')).toBeTruthy()
    consoleError.mockRestore()
  })

  it('changes the preset when another button is clicked', async () => {
    const fetchCandles = vi.fn(async () => mockCandles)
    const user = userEvent.setup()

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)
    await screen.findByText('BTCUSD 1h')

    await user.click(screen.getByText('Scalper'))

    expect(await screen.findByText('BTCUSD 1m')).toBeTruthy()
    expect(screen.getByText('BTCUSD 5m')).toBeTruthy()
    expect(screen.getByText('BTCUSD 15m')).toBeTruthy()
    expect(fetchCandles).toHaveBeenCalledWith('BTCUSD', '1m')
    expect(fetchCandles).toHaveBeenCalledWith('BTCUSD', '5m')
    expect(fetchCandles).toHaveBeenCalledWith('BTCUSD', '15m')
  })

  it('ignores a stale fetch that settles after the preset changed', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    let rejectSwing1h: (reason?: unknown) => void = () => {}
    const fetchCandles = vi.fn((_symbol: string, timeframe: string) => {
      if (timeframe === '1h') {
        return new Promise<OHLCV[]>((_, reject) => {
          rejectSwing1h = reject
        })
      }
      return Promise.resolve(mockCandles)
    })
    const user = userEvent.setup()

    render(<MultiTimeframeView symbol="BTCUSD" fetchCandles={fetchCandles} />)
    await waitFor(() => expect(fetchCandles).toHaveBeenCalledWith('BTCUSD', '1h'))

    await user.click(screen.getByText('Scalper'))
    expect(await screen.findByText('BTCUSD 1m')).toBeTruthy()

    await act(async () => {
      rejectSwing1h(new Error('swing failed'))
    })

    expect(screen.queryByText(/Failed to load candles/)).toBeNull()
    expect(screen.getByText('BTCUSD 1m')).toBeTruthy()
    expect(screen.getByText('BTCUSD 5m')).toBeTruthy()
    expect(screen.getByText('BTCUSD 15m')).toBeTruthy()
    consoleError.mockRestore()
  })
})
