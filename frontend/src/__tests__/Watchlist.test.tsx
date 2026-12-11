import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { Watchlist } from '../components/Watchlist'

const state = vi.hoisted(() => ({
  selected: null as unknown,
}))

const mocks = vi.hoisted(() => ({
  useWatchlists: vi.fn(),
  useWatchlist: vi.fn(),
}))

vi.mock('../hooks/useWatchlist', () => ({
  useWatchlists: () => mocks.useWatchlists(),
  useWatchlist: () => mocks.useWatchlist(),
  useCreateWatchlist: () => ({ mutateAsync: vi.fn() }),
  useDeleteWatchlist: () => ({ mutateAsync: vi.fn() }),
}))

vi.mock('../stores/watchlistStore', () => ({
  useWatchlistStore: () => ({
    selectedWatchlistId: state.selected ? 1 : null,
    setSelectedWatchlistId: () => undefined,
    selectedWatchlist: state.selected,
    setSelectedWatchlist: () => undefined,
  }),
}))

const detail = {
  watchlist: { id: 1, name: 'Majors', description: null },
  items: [{ id: 10, symbol: 'BTCUSD', exchange: 'bitfinex', notes: null }],
}

function loadedWatchlists(data: unknown[] = [{ id: 1, name: 'Majors', description: null }]) {
  return { data, isLoading: false, error: null }
}

describe('Watchlist panel states (#170)', () => {
  beforeEach(() => {
    mocks.useWatchlists.mockReset()
    mocks.useWatchlist.mockReset()
    state.selected = detail
  })

  it('renders the selected watchlist and its items', () => {
    mocks.useWatchlists.mockReturnValue(loadedWatchlists())
    mocks.useWatchlist.mockReturnValue({ data: detail, isLoading: false, error: null })

    render(<Watchlist />)

    // 'Majors' appears twice: once in the sidebar, once as the panel heading.
    expect(screen.getAllByText('Majors').length).toBe(2)
    expect(screen.getByText('BTCUSD')).toBeTruthy()
  })

  it('shows an empty state when the operator has no watchlists', () => {
    mocks.useWatchlists.mockReturnValue(loadedWatchlists([]))
    mocks.useWatchlist.mockReturnValue({ data: null, isLoading: false, error: null })
    state.selected = null

    render(<Watchlist />)

    expect(screen.getByText('No watchlists yet')).toBeTruthy()
    expect(screen.getByText('Select a watchlist or create a new one')).toBeTruthy()
  })

  it('surfaces a failed watchlists fetch instead of an empty sidebar', () => {
    // An empty sidebar reads as "you have no watchlists", which hides the outage.
    mocks.useWatchlists.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('watchlists unavailable'),
    })
    mocks.useWatchlist.mockReturnValue({ data: null, isLoading: false, error: null })
    state.selected = null

    render(<Watchlist />)

    expect(screen.getByText('watchlists unavailable')).toBeTruthy()
    expect(screen.queryByText('No watchlists yet')).toBeNull()
  })

  it('surfaces a failed watchlist detail fetch', () => {
    mocks.useWatchlists.mockReturnValue(loadedWatchlists())
    mocks.useWatchlist.mockReturnValue({
      data: undefined,
      isLoading: false,
      error: new Error('watchlist detail unavailable'),
    })

    render(<Watchlist />)

    expect(screen.getByText('watchlist detail unavailable')).toBeTruthy()
  })
})
