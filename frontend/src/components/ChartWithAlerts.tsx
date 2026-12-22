/**
 * ChartWithAlerts — wraps CandlestickChart with the symbol's triggered alerts
 * so their markers render on the chart. Alert loading failures are ignored:
 * markers are an overlay, never a reason to hide the chart.
 */

import CandlestickChart from './CandlestickChart'
import { useAlerts } from '../hooks/useAlerts'
import type { OHLCV } from '../utils/indicators'

type Props = {
  candles: OHLCV[]
  symbol: string
  timeframe: string
  height?: number
}

export default function ChartWithAlerts({ candles, symbol, timeframe, height }: Props) {
  const { data } = useAlerts({ symbol })

  return (
    <CandlestickChart
      candles={candles}
      symbol={symbol}
      timeframe={timeframe}
      height={height}
      alerts={data?.alerts}
    />
  )
}
