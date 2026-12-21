import { describe, it, expect, vi } from 'vitest'
import { render } from '@testing-library/react'
import ChartWithAlerts from '../components/ChartWithAlerts'
import type { Alert } from '../api/alerts'

type ChartProps = {
  candles: Array<Record<string, number>>
  symbol: string
  timeframe: string
  height?: number
  alerts?: Alert[]
}

const chartMock = vi.hoisted(() => ({
  CandlestickChart: vi.fn((_props: ChartProps) => null),
}))
type AlertQuery = { data?: { alerts: Alert[]; count: number } }

const alertsMock = vi.hoisted(() => ({
  useAlerts: vi.fn((_params: { symbol?: string }): AlertQuery => ({ data: undefined })),
}))

vi.mock('../components/CandlestickChart', () => ({
  default: chartMock.CandlestickChart,
}))
vi.mock('../hooks/useAlerts', () => ({
  useAlerts: (params: { symbol?: string }) => alertsMock.useAlerts(params),
}))

const candles = [{ time: 1000, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 }]

function lastProps(): ChartProps {
  return chartMock.CandlestickChart.mock.calls.at(-1)?.[0] as ChartProps
}

describe('ChartWithAlerts (#170)', () => {
  it('passes the symbol alerts to the chart', () => {
    const alerts: Alert[] = [
      {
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
        triggered_at: '2026-12-20T10:00:00Z',
        trigger_count: 1,
      },
    ]
    alertsMock.useAlerts.mockReturnValue({ data: { alerts, count: 1 } })

    render(<ChartWithAlerts candles={candles} symbol="BTCUSD" timeframe="1h" height={320} />)

    expect(alertsMock.useAlerts).toHaveBeenCalledWith({ symbol: 'BTCUSD' })
    const props = lastProps()
    expect(props.alerts).toEqual(alerts)
    expect(props.candles).toBe(candles)
    expect(props.symbol).toBe('BTCUSD')
    expect(props.timeframe).toBe('1h')
    expect(props.height).toBe(320)
  })

  it('still renders the chart without markers when the alert query has no data', () => {
    alertsMock.useAlerts.mockReturnValue({ data: undefined })

    render(<ChartWithAlerts candles={candles} symbol="ETHUSD" timeframe="4h" />)

    const props = lastProps()
    expect(props.alerts).toBeUndefined()
    expect(props.symbol).toBe('ETHUSD')
    expect(props.timeframe).toBe('4h')
  })
})
