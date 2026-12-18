import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import SignalList, { type SignalListItem } from '../components/SignalList'
import { ViewWrapper } from '../components/ViewWrapper'

vi.mock('../components/ArbitragePanel', () => ({
  default: () => <div>arbitrage panel</div>,
}))

const signal: SignalListItem = {
  symbol: 'BTCUSD',
  timeframe: '1h',
  score: 72,
  side: 'BUY',
  price: 50000,
  rsi: 28,
  signals: [{ code: 'RSI', side: 'BUY', value: '28' }],
}

describe('SignalList + ViewWrapper boundary (#513)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders the signal card and opens the symbol', () => {
    const onOpenSymbol = vi.fn()
    render(<SignalList signals={[signal]} timeframe="1h" onOpenSymbol={onOpenSymbol} />)

    expect(screen.getByText('BTCUSD')).toBeTruthy()
    expect(screen.getByText('BUY (72%)')).toBeTruthy()
    expect(screen.getByText('1h • RSI: 28')).toBeTruthy()
    expect(screen.getByText('arbitrage panel')).toBeTruthy()

    fireEvent.click(screen.getByText('BTCUSD'))
    expect(onOpenSymbol).toHaveBeenCalledWith('BTCUSD')
  })

  it('lets ViewWrapper catch a render error inside the list', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const broken = {
      ...signal,
      signals: undefined,
    } as unknown as SignalListItem

    try {
      render(
        <ViewWrapper data={[broken]}>
          <SignalList signals={[broken]} timeframe="1h" onOpenSymbol={vi.fn()} />
        </ViewWrapper>,
      )

      expect(screen.getByText(/Something went wrong/)).toBeTruthy()
    } finally {
      consoleError.mockRestore()
    }
  })
})
