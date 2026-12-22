import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render } from '@testing-library/react'
import CandlestickChart from '../components/CandlestickChart'
import type { Alert } from '../api/alerts'

const lw = vi.hoisted(() => {
  const makeSeries = () => ({
    setData: vi.fn(),
    applyOptions: vi.fn(),
  })
  const makeChart = () => ({
    addSeries: vi.fn(makeSeries),
    applyOptions: vi.fn(),
    remove: vi.fn(),
    timeScale: vi.fn(() => ({
      fitContent: vi.fn(),
      subscribeVisibleLogicalRangeChange: vi.fn(),
      setVisibleLogicalRange: vi.fn(),
    })),
  })
  const setMarkers = vi.fn()
  return {
    setMarkers,
    createChart: vi.fn(() => makeChart()),
    createSeriesMarkers: vi.fn(() => ({ setMarkers, markers: vi.fn(() => []) })),
  }
})

vi.mock('lightweight-charts', () => ({
  createChart: lw.createChart,
  createSeriesMarkers: lw.createSeriesMarkers,
  CandlestickSeries: 'Candlestick',
  LineSeries: 'Line',
  HistogramSeries: 'Histogram',
  ColorType: { Solid: 'solid' },
}))

const candles = [
  { time: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
  { time: 2000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
]

const triggeredAlert: Alert = {
  id: 1,
  symbol: 'BTCUSD',
  exchange: 'bitfinex',
  timeframe: '1h',
  condition_type: 'price_above',
  operator: 'above',
  threshold_value: 60000,
  indicator_params: null,
  enabled: true,
  created_at: '2026-12-20T00:00:00Z',
  triggered_at: new Date(1500 * 1000).toISOString(),
  trigger_count: 1,
}

const expectedMarker = {
  time: 2000,
  position: 'aboveBar',
  shape: 'arrowDown',
  color: '#ef4444',
  text: 'price above @ 60000',
}

describe('CandlestickChart alert markers (#170)', () => {
  beforeEach(() => {
    lw.createChart.mockClear()
    lw.createSeriesMarkers.mockClear()
    lw.setMarkers.mockClear()
  })

  it('creates the markers plugin and sets the built markers on mount', () => {
    render(
      <CandlestickChart
        candles={candles}
        symbol="BTCUSD"
        timeframe="1h"
        height={320}
        alerts={[triggeredAlert]}
      />
    )

    expect(lw.createSeriesMarkers).toHaveBeenCalledTimes(1)
    expect(lw.setMarkers).toHaveBeenLastCalledWith([expectedMarker])
  })

  it('recreates the chart and re-applies markers when the height changes', () => {
    const { rerender } = render(
      <CandlestickChart
        candles={candles}
        symbol="BTCUSD"
        timeframe="1h"
        height={320}
        alerts={[triggeredAlert]}
      />
    )
    expect(lw.createChart).toHaveBeenCalledTimes(1)
    expect(lw.setMarkers).toHaveBeenCalledTimes(1)

    rerender(
      <CandlestickChart
        candles={candles}
        symbol="BTCUSD"
        timeframe="1h"
        height={500}
        alerts={[triggeredAlert]}
      />
    )

    expect(lw.createChart).toHaveBeenCalledTimes(2)
    expect(lw.createSeriesMarkers).toHaveBeenCalledTimes(2)
    expect(lw.setMarkers).toHaveBeenCalledTimes(2)
    expect(lw.setMarkers).toHaveBeenLastCalledWith([expectedMarker])
  })

  it('updates markers when the alerts change', () => {
    const { rerender } = render(
      <CandlestickChart candles={candles} symbol="BTCUSD" timeframe="1h" alerts={[]} />
    )
    expect(lw.setMarkers).toHaveBeenLastCalledWith([])

    rerender(
      <CandlestickChart
        candles={candles}
        symbol="BTCUSD"
        timeframe="1h"
        alerts={[triggeredAlert]}
      />
    )
    expect(lw.setMarkers).toHaveBeenLastCalledWith([expectedMarker])
  })
})
