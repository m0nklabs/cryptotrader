import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import AiEvaluationPanel from '../components/AiEvaluationPanel'
import type { ConsensusDecision } from '../api/ai'

const mocks = vi.hoisted(() => ({
  useRoles: vi.fn(),
  useEvaluate: vi.fn(),
}))

vi.mock('../hooks/useAi', () => ({
  useRoles: () => mocks.useRoles(),
  useEvaluate: () => mocks.useEvaluate(),
}))

const decision: ConsensusDecision = {
  symbol: 'BTC/USDT',
  timeframe: '1h',
  finalAction: 'BUY',
  finalConfidence: 0.7,
  verdicts: [
    { role: 'tactical', action: 'BUY', confidence: 0.7, reasoning: 'Breakout confirmed', metrics: {} },
  ],
  reasoning: 'Bullish setup across roles',
  vetoedBy: null,
  totalCostUsd: 0.01,
  totalLatencyMs: 120,
  createdAt: '2026-12-18T21:00:00Z',
  context: null,
}

function evaluateState(overrides: Record<string, unknown> = {}) {
  return {
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    ...overrides,
  }
}

describe('AiEvaluationPanel panel states (#170)', () => {
  beforeEach(() => {
    mocks.useRoles.mockReset()
    mocks.useEvaluate.mockReset()
    mocks.useRoles.mockReturnValue({
      data: [{ name: 'tactical' }],
    })
    mocks.useEvaluate.mockReturnValue(evaluateState())
  })

  it('shows the idle message before any evaluation ran', () => {
    render(<AiEvaluationPanel />)

    expect(screen.getByText('Run an evaluation to see the consensus decision')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Evaluate' })).toBeTruthy()
  })

  it('shows the shared loading state while the evaluation is pending', () => {
    mocks.useEvaluate.mockReturnValue(evaluateState({ isPending: true }))

    const { container } = render(<AiEvaluationPanel />)

    expect(screen.getByRole('button', { name: 'Evaluating…' })).toBeTruthy()
    expect(container.querySelector('.animate-spin')).not.toBeNull()
    expect(screen.queryByText('Run an evaluation to see the consensus decision')).toBeNull()
  })

  it('shows the error message and a Retry control instead of the idle message', () => {
    const mutate = vi.fn()
    mocks.useEvaluate.mockReturnValue(
      evaluateState({ isError: true, error: new Error('Provider timeout'), mutate }),
    )

    render(<AiEvaluationPanel />)

    expect(screen.getByText('Provider timeout')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(mutate).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Provider timeout')).toBeTruthy()
    expect(screen.queryByText('Run an evaluation to see the consensus decision')).toBeNull()
  })

  it('renders the decision returned by the evaluate mutation', () => {
    const mutate = vi.fn(
      (_request: unknown, options?: { onSuccess?: (result: ConsensusDecision) => void }) => {
        options?.onSuccess?.(decision)
      },
    )
    mocks.useEvaluate.mockReturnValue(evaluateState({ mutate }))

    render(<AiEvaluationPanel />)
    fireEvent.click(screen.getByRole('button', { name: 'Evaluate' }))

    expect(screen.getByText('Consensus Decision')).toBeTruthy()
    expect(screen.getByText('Bullish setup across roles')).toBeTruthy()
    expect(screen.getByText('Role Verdicts (1)')).toBeTruthy()
    expect(screen.getByText('Breakout confirmed')).toBeTruthy()
    expect(screen.queryByText('Run an evaluation to see the consensus decision')).toBeNull()
    expect(mutate).toHaveBeenCalledWith(
      { symbol: 'BTC/USDT', timeframe: '1h', roles: undefined },
      expect.anything(),
    )
  })

  it('shows the error instead of a stale decision when a later evaluation fails', () => {
    const mutate = vi.fn(
      (_request: unknown, options?: { onSuccess?: (result: ConsensusDecision) => void }) => {
        options?.onSuccess?.(decision)
      },
    )
    mocks.useEvaluate.mockReturnValue(evaluateState({ mutate }))

    render(<AiEvaluationPanel />)
    fireEvent.click(screen.getByRole('button', { name: 'Evaluate' }))
    expect(screen.getByText('Consensus Decision')).toBeTruthy()

    mocks.useEvaluate.mockReturnValue(
      evaluateState({ isError: true, error: new Error('Retry failed'), mutate: vi.fn() }),
    )
    fireEvent.change(screen.getByPlaceholderText('Symbol (e.g., BTC/USDT)'), {
      target: { value: 'ETH/USDT' },
    })

    expect(screen.getByText('Retry failed')).toBeTruthy()
    expect(screen.queryByText('Consensus Decision')).toBeNull()
  })
})
