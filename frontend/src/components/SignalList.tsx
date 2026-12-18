/**
 * SignalList — the Trading Signals view list.
 *
 * Kept as a child component so ViewWrapper's ErrorBoundary catches a render
 * error in the list instead of App constructing the children first (issue #513).
 */

import ArbitragePanel from './ArbitragePanel'

export type SignalListItem = {
  symbol: string
  timeframe: string
  score: number
  side: string
  price?: number
  rsi?: number
  signals: Array<{
    code: string
    side: string
    value: string
  }>
}

type Props = {
  signals: SignalListItem[]
  timeframe: string
  onOpenSymbol: (symbol: string) => void
}

export function SignalList({ signals, timeframe, onOpenSymbol }: Props) {
  return (
    <div className="space-y-2">
      {signals.map((sig, idx) => {
        const sideColor = sig.side === 'BUY' ? 'text-green-500' : sig.side === 'SELL' ? 'text-red-500' : 'text-gray-500'
        const scoreColor = sig.score >= 60 ? 'bg-green-100 dark:bg-green-900' : sig.score >= 40 ? 'bg-yellow-100 dark:bg-yellow-900' : 'bg-gray-100 dark:bg-gray-800'
        return (
          <div key={idx} className={`rounded border border-gray-200 p-2 dark:border-gray-700 ${scoreColor}`}>
            <div className="flex items-center justify-between">
              <button
                className="font-medium hover:underline"
                onClick={() => onOpenSymbol(sig.symbol)}
              >
                {sig.symbol}
              </button>
              <span className={`text-sm font-bold ${sideColor}`}>
                {sig.side} ({sig.score.toFixed(0)}%)
              </span>
            </div>
            <div className="mt-1 flex items-center justify-between text-xs text-gray-600 dark:text-gray-400">
              <span>{sig.timeframe} • RSI: {sig.rsi?.toFixed(0) || '—'}</span>
              {sig.price && <span>${sig.price.toLocaleString()}</span>}
            </div>
            {sig.signals.length > 0 && (
              <div className="mt-2 space-y-0.5 text-[11px] text-gray-600 dark:text-gray-400">
                {sig.signals.slice(0, 3).map((s, i) => (
                  <div key={i} className="flex justify-between">
                    <span>• {s.code}</span>
                    <span className={s.side === 'BUY' ? 'text-green-600' : 'text-red-600'}>{s.value}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )
      })}
      <div className="border-t border-gray-800 pt-3">
        <ArbitragePanel exchanges={['bitfinex', 'binance']} timeframe={timeframe} />
      </div>
    </div>
  )
}

export default SignalList
