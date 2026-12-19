import React from 'react';
import { RefreshCw } from 'lucide-react';
import { useRateLimit } from '../hooks/useRateLimit';
import { RateLimitBar } from './RateLimitBar';
import StatefulPanel from './StatefulPanel';

export function RateLimitPanel() {
  const { data, isLoading, error, refetch } = useRateLimit();
  const limits = data?.limits || [];
  const errorMessage = error
    ? `Error loading rate limits: ${error instanceof Error ? error.message : 'unknown error'}`
    : null;

  return (
    <div className="bg-gray-900 rounded-lg p-4 border border-gray-700">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-sm font-semibold text-gray-300">Rate Limits</h3>
        <button
          onClick={() => refetch()}
          className="text-gray-400 hover:text-gray-300 transition-colors"
          title="Refresh rate limits"
        >
          <RefreshCw className="w-4 h-4" />
        </button>
      </div>

      <StatefulPanel
        isLoading={isLoading}
        error={errorMessage}
        // React Query tracks loading and error explicitly, so the panel always
        // gets an array here: an empty limits list renders the empty state, not
        // StatefulPanel's null-data "backend unavailable" branch.
        data={limits}
        emptyMessage="No rate limit data available. Rate limits are tracked automatically when making API requests."
      >
        <div className="space-y-2">
          {limits.map((limit: any) => (
            <RateLimitBar
              key={`${limit.exchange}:${limit.endpoint}`}
              exchange={limit.exchange}
              endpoint={limit.endpoint}
              used={limit.used}
              limit={limit.limit}
              usagePercent={limit.usage_percent}
              resetInSeconds={limit.reset_in_seconds}
              status={limit.status}
            />
          ))}
        </div>
        <div className="mt-3 pt-3 border-t border-gray-800 text-xs text-gray-500">
          {data?.count} endpoint{data?.count !== 1 ? 's' : ''} tracked
        </div>
      </StatefulPanel>
    </div>
  );
}
