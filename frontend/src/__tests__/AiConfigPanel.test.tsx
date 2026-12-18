import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { AiConfigPanel } from '../components/AiConfigPanel'
import type { ProviderStatus, RoleConfig, SystemPrompt } from '../api/ai'

const mocks = vi.hoisted(() => ({
  useProviders: vi.fn(),
  useRoles: vi.fn(),
  useUsage: vi.fn(),
  useUpdateRole: vi.fn(),
  useBudgetStatus: vi.fn(),
  usePrompts: vi.fn(),
  useActivatePrompt: vi.fn(),
  useAiStore: vi.fn(),
}))

vi.mock('../hooks/useAi', () => ({
  useProviders: () => mocks.useProviders(),
  useRoles: () => mocks.useRoles(),
  useUsage: () => mocks.useUsage(),
  useUpdateRole: () => mocks.useUpdateRole(),
  useBudgetStatus: (...args: unknown[]) => mocks.useBudgetStatus(...args),
  usePrompts: (...args: unknown[]) => mocks.usePrompts(...args),
  useActivatePrompt: () => mocks.useActivatePrompt(),
}))

vi.mock('../stores/aiStore', () => ({
  useAiStore: () => mocks.useAiStore(),
}))

const provider: ProviderStatus = {
  name: 'deepseek',
  healthy: true,
  model: 'deepseek-v4',
  lastChecked: '2026-12-18T18:00:00Z',
}

const role: RoleConfig = {
  name: 'tactical',
  provider: 'deepseek',
  model: 'deepseek-v4',
  systemPromptId: 'tactical_v1',
  temperature: 0.2,
  maxTokens: 800,
  weight: 0.3,
  enabled: true,
  fallbackProvider: null,
  fallbackModel: null,
}

const prompt: SystemPrompt = {
  id: 'tactical_v3',
  role: 'tactical',
  version: 3,
  content: 'prompt content',
  description: 'Tactical prompt v3',
  isActive: true,
  createdAt: '2026-12-16T00:00:00Z',
}

function state(overrides: Record<string, unknown> = {}) {
  return {
    selectedRole: null,
    lastDecision: null,
    evaluating: false,
    setSelectedRole: vi.fn(),
    ...overrides,
  }
}

function loaded<T>(data: T) {
  return { data, isLoading: false, error: null }
}

describe('AiConfigPanel panel states (#170)', () => {
  beforeEach(() => {
    mocks.useProviders.mockReset()
    mocks.useRoles.mockReset()
    mocks.useUsage.mockReset()
    mocks.useUpdateRole.mockReset()
    mocks.useBudgetStatus.mockReset()
    mocks.usePrompts.mockReset()
    mocks.useActivatePrompt.mockReset()
    mocks.useAiStore.mockReset()

    mocks.useProviders.mockReturnValue(loaded([provider]))
    mocks.useRoles.mockReturnValue(loaded([role]))
    mocks.useUsage.mockReturnValue({ data: undefined, isLoading: false, error: null })
    mocks.useBudgetStatus.mockReturnValue({ data: undefined, isLoading: false, error: null })
    mocks.usePrompts.mockReturnValue(loaded([]))
    mocks.useUpdateRole.mockReturnValue({ mutate: vi.fn(), isPending: false })
    mocks.useActivatePrompt.mockReturnValue({ mutate: vi.fn(), isPending: false })
    mocks.useAiStore.mockReturnValue(state())
  })

  it('renders the providers and roles it fetched', () => {
    render(<AiConfigPanel />)

    expect(screen.getByText('deepseek')).toBeTruthy()
    expect(screen.getByText('tactical')).toBeTruthy()
  })

  it('shows the empty messages for empty provider and role lists', () => {
    mocks.useProviders.mockReturnValue(loaded([]))
    mocks.useRoles.mockReturnValue(loaded([]))

    render(<AiConfigPanel />)

    expect(screen.getByText('No providers configured')).toBeTruthy()
    expect(screen.getByText('No roles configured')).toBeTruthy()
  })

  it('shows the fetch error instead of an empty list when providers fail', () => {
    mocks.useProviders.mockReturnValue({
      data: [],
      isLoading: false,
      error: new Error('providers backend down'),
    })

    render(<AiConfigPanel />)

    expect(screen.getByText('providers backend down')).toBeTruthy()
    expect(screen.queryByText('No providers configured')).toBeNull()
  })

  it('shows the fetch error instead of an empty list when roles fail', () => {
    mocks.useRoles.mockReturnValue({
      data: [],
      isLoading: false,
      error: new Error('roles backend down'),
    })

    render(<AiConfigPanel />)

    expect(screen.getByText('roles backend down')).toBeTruthy()
    expect(screen.queryByText('No roles configured')).toBeNull()
  })

  it('renders prompts for the selected role and an empty message when there are none', () => {
    mocks.useAiStore.mockReturnValue(state({ selectedRole: 'tactical' }))
    mocks.usePrompts.mockReturnValue(loaded([prompt]))

    const { unmount } = render(<AiConfigPanel />)

    expect(screen.getByText('Prompts — tactical')).toBeTruthy()
    expect(screen.getByText('v3')).toBeTruthy()
    expect(screen.getByText('Tactical prompt v3')).toBeTruthy()
    unmount()

    mocks.usePrompts.mockReturnValue(loaded([]))
    render(<AiConfigPanel />)

    expect(screen.getByText('No prompts configured for tactical')).toBeTruthy()
  })
})
