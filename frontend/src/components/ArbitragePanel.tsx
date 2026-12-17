import SpreadTable from './SpreadTable'
import { useArbitrage } from '../hooks/useArbitrage'
import { StatefulPanel } from './StatefulPanel'

type ArbitragePanelProps = {
  exchanges: string[]
  timeframe: string
}

export default function ArbitragePanel({ exchanges, timeframe }: ArbitragePanelProps) {
  const { data, isLoading, error } = useArbitrage({
    exchanges,
    timeframe,
    minProfitPct: 0.5,
  })

  return (
    <div className="space-y-2">
      <div className="text-xs font-semibold uppercase text-gray-500 dark:text-gray-400">
        Cross-exchange spreads
      </div>
      <StatefulPanel
        isLoading={isLoading}
        data={data?.opportunities ?? null}
        error={error ? (error as Error).message : null}
        emptyMessage="No cross-exchange spreads above threshold."
      >
        <SpreadTable opportunities={data?.opportunities ?? []} />
      </StatefulPanel>
    </div>
  )
}
