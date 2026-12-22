import { describe, it, expect } from 'vitest'
import { buildAlertMarkers } from '../lib/alertMarkers'
import type { Alert } from '../api/alerts'

function alert(overrides: Partial<Alert> = {}): Alert {
  return {
    id: 1,
    symbol: 'BTCUSD',
    exchange: 'bitfinex',
    timeframe: '1h',
    condition_type: 'price_above',
    operator: 'crosses_above',
    threshold_value: 60000,
    indicator_params: null,
    enabled: true,
    created_at: '2026-12-20T00:00:00Z',
    triggered_at: '2026-12-20T10:00:00Z',
    trigger_count: 1,
    ...overrides,
  }
}

const TRIGGERED = Math.floor(Date.parse('2026-12-20T10:00:00Z') / 1000)
const CANDLES = [TRIGGERED - 7200, TRIGGERED - 3600, TRIGGERED + 3600, TRIGGERED + 7200]

describe('buildAlertMarkers (#170)', () => {
  it('returns no markers without candles or alerts', () => {
    expect(buildAlertMarkers([alert()], 'BTCUSD', [])).toEqual([])
    expect(buildAlertMarkers([], 'BTCUSD', CANDLES)).toEqual([])
  })

  it('skips alerts for another symbol, disabled alerts and untriggered alerts', () => {
    const markers = buildAlertMarkers(
      [
        alert({ id: 1, symbol: 'ETHUSD' }),
        alert({ id: 2, enabled: false }),
        alert({ id: 3, triggered_at: null, trigger_count: 0 }),
        alert({ id: 4, triggered_at: 'not-a-date' }),
      ],
      'BTCUSD',
      CANDLES
    )
    expect(markers).toEqual([])
  })

  it('snaps the trigger forward to the first candle at or after it', () => {
    const markers = buildAlertMarkers([alert()], 'BTCUSD', CANDLES)
    expect(markers).toHaveLength(1)
    expect(markers[0].time).toBe(TRIGGERED + 3600)
  })

  it('clamps triggers newer than the last candle to that last candle', () => {
    const late = alert({ triggered_at: new Date((TRIGGERED + 99999) * 1000).toISOString() })
    const markers = buildAlertMarkers([late], 'BTCUSD', CANDLES)
    expect(markers[0].time).toBe(CANDLES[CANDLES.length - 1])
  })

  it('maps condition types to above/below markers with a readable label', () => {
    const above = buildAlertMarkers(
      [alert({ condition_type: 'price_above', threshold_value: 60000 })],
      'BTCUSD',
      CANDLES
    )[0]
    expect(above).toMatchObject({
      position: 'aboveBar',
      shape: 'arrowDown',
      color: '#ef4444',
      text: 'price above @ 60000',
    })

    const below = buildAlertMarkers(
      [
        alert({
          condition_type: 'rsi_oversold',
          triggered_at: new Date((TRIGGERED - 60) * 1000).toISOString(),
          threshold_value: 30,
        }),
      ],
      'BTCUSD',
      CANDLES
    )[0]
    expect(below).toMatchObject({
      position: 'belowBar',
      shape: 'arrowUp',
      color: '#22c55e',
      text: 'rsi oversold @ 30',
    })
  })

  it('sorts markers by candle time ascending', () => {
    const markers = buildAlertMarkers(
      [
        alert({ id: 1, triggered_at: new Date((TRIGGERED + 7200) * 1000).toISOString() }),
        alert({ id: 2, triggered_at: new Date((TRIGGERED - 7200) * 1000).toISOString() }),
      ],
      'BTCUSD',
      CANDLES
    )
    expect(markers.map((m) => m.time)).toEqual([CANDLES[0], CANDLES[3]])
  })
})
