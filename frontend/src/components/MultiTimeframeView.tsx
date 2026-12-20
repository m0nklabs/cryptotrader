/**
 * Multi-Timeframe View Component
 * ===============================
 * Grid layout displaying multiple charts with synchronized crosshair
 */

import { useEffect, useState, useRef } from 'react'
import SyncedChart from './SyncedChart'
import StatefulPanel from './StatefulPanel'
import { useMultiChartStore, type TimeframePreset } from '../stores/multiChartStore'
import type { OHLCV } from '../utils/indicators'

type Props = {
  symbol: string
  /**
   * Function to fetch candle data for a symbol and timeframe.
   * IMPORTANT: This function should be memoized with useCallback to prevent
   * unnecessary re-fetching of data on every parent render.
   */
  fetchCandles: (symbol: string, timeframe: string) => Promise<OHLCV[]>
}

export default function MultiTimeframeView({ symbol, fetchCandles }: Props) {
  const { charts, preset, applyPreset } = useMultiChartStore()
  const [candleData, setCandleData] = useState<Record<string, OHLCV[]>>({})
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [failedCharts, setFailedCharts] = useState<Record<string, string>>({})

  // Initialize with default preset when symbol changes
  const prevSymbolRef = useRef<string | null>(null)
  useEffect(() => {
    if (prevSymbolRef.current === symbol) {
      return
    }

    applyPreset('swing', symbol)
    prevSymbolRef.current = symbol
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol]) // applyPreset is from Zustand store and is stable, safe to omit

  // Fetch candles for all visible charts
  useEffect(() => {
    let cancelled = false

    const loadCandles = async () => {
      setLoading(true)
      setError(null)
      const newData: Record<string, OHLCV[]> = {}
      const failures: Record<string, string> = {}
      const visibleCharts = charts.filter((chart) => chart.visible)

      try {
        await Promise.all(
          visibleCharts.map(async (chart) => {
            try {
              const candles = await fetchCandles(chart.symbol, chart.timeframe)
              newData[chart.id] = candles
            } catch (err) {
              failures[chart.id] = err instanceof Error ? err.message : 'unknown error'
              console.error(`Failed to fetch ${chart.symbol} ${chart.timeframe}:`, err)
            }
          })
        )
        if (cancelled) return
        setFailedCharts(failures)
        const failedIds = Object.keys(failures)
        if (visibleCharts.length > 0 && failedIds.length === visibleCharts.length) {
          setError(`Failed to load candles (${failures[failedIds[0]]})`)
          setCandleData({})
        } else {
          setCandleData(newData)
        }
      } catch (err) {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Failed to load candles')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    if (charts.length > 0) {
      loadCandles()
    }
    return () => {
      cancelled = true
    }
  }, [charts, symbol, fetchCandles])

  const handlePresetChange = (newPreset: TimeframePreset) => {
    applyPreset(newPreset, symbol)
  }

  const visibleCharts = charts.filter((c) => c.visible)
  // Calculate grid columns: 1 chart = 1 col, 2 charts = 2 cols, 3 charts = 3 cols, 4+ charts = 2 cols for readability
  const gridCols = (() => {
    const count = visibleCharts.length
    if (count <= 1) return 'grid-cols-1'
    if (count === 2) return 'grid-cols-2'
    if (count === 3) return 'grid-cols-3'
    // For 4 or more charts, keep a 2-column grid for readability
    return 'grid-cols-2'
  })()

  return (
    <div className="flex flex-col gap-3">
      {/* Preset selector */}
      <div className="flex items-center gap-2">
        <span className="text-xs text-gray-400">Timeframe Preset:</span>
        <div className="flex gap-1">
          {(['scalper', 'swing', 'position'] as TimeframePreset[]).map((p) => (
            <button
              key={p}
              onClick={() => handlePresetChange(p)}
              className={`rounded px-3 py-1 text-xs font-medium transition-colors ${
                preset === p
                  ? 'bg-blue-600 text-white'
                  : 'bg-gray-800 text-gray-400 hover:bg-gray-700 hover:text-gray-300'
              }`}
            >
              {p.charAt(0).toUpperCase() + p.slice(1)}
            </button>
          ))}
        </div>
      </div>

      {/* Chart grid */}
      <StatefulPanel
        isLoading={loading}
        error={error}
        data={visibleCharts}
        renderEmpty={() => (
          <div className="rounded border border-gray-800 bg-gray-900 p-4 text-center text-sm text-gray-400">
            No charts configured
          </div>
        )}
      >
        <div className={`grid ${gridCols} gap-3`}>
          {visibleCharts.map((chart) =>
            failedCharts[chart.id] ? (
              <div
                key={chart.id}
                className="rounded border border-red-800 bg-red-900/20 p-4 text-center text-sm text-red-400"
              >
                Failed to load {chart.symbol} {chart.timeframe}: {failedCharts[chart.id]}
              </div>
            ) : (
              <SyncedChart
                key={chart.id}
                chartId={chart.id}
                symbol={chart.symbol}
                timeframe={chart.timeframe}
                candles={candleData[chart.id] || []}
                height={280}
              />
            )
          )}
        </div>
      </StatefulPanel>
    </div>
  )
}
