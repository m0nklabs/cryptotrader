/**
 * Alert markers for the candlestick chart.
 *
 * An alert only has a place on a candle once it has triggered: its
 * `triggered_at` instant is snapped forward to the first candle at or after
 * it (or the last candle when the trigger is newer than every candle).
 */

import type { Alert, AlertType } from '../api/alerts'

export type ChartAlertMarker = {
  time: number
  position: 'aboveBar' | 'belowBar'
  color: string
  shape: 'arrowUp' | 'arrowDown' | 'circle'
  text: string
}

const TRIGGER_ABOVE: ReadonlySet<AlertType> = new Set<AlertType>([
  'price_above',
  'rsi_overbought',
  'macd_cross_down',
])

const ABOVE_COLOR = '#ef4444'
const BELOW_COLOR = '#22c55e'

/**
 * Build chart markers for the triggered alerts of `symbol`, placed on the
 * supplied candle times (seconds). Returns markers sorted by time ascending;
 * alerts without a parseable `triggered_at` are skipped.
 */
export function buildAlertMarkers(
  alerts: Alert[],
  symbol: string,
  candleTimes: number[]
): ChartAlertMarker[] {
  if (candleTimes.length === 0) return []
  const sortedTimes = [...candleTimes].sort((a, b) => a - b)
  const markers: ChartAlertMarker[] = []

  for (const alert of alerts) {
    if (alert.symbol !== symbol || !alert.enabled || !alert.triggered_at) continue
    const triggeredMs = Date.parse(alert.triggered_at)
    if (Number.isNaN(triggeredMs)) continue
    const triggeredSeconds = Math.floor(triggeredMs / 1000)
    const time =
      sortedTimes.find((candidate) => candidate >= triggeredSeconds) ??
      sortedTimes[sortedTimes.length - 1]
    const above = TRIGGER_ABOVE.has(alert.condition_type)

    markers.push({
      time,
      position: above ? 'aboveBar' : 'belowBar',
      shape: above ? 'arrowDown' : 'arrowUp',
      color: above ? ABOVE_COLOR : BELOW_COLOR,
      text: `${alert.condition_type.replace(/_/g, ' ')} @ ${alert.threshold_value}`,
    })
  }

  return markers.sort((a, b) => a.time - b.time)
}
