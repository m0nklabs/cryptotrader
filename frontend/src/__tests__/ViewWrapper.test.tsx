import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { ViewWrapper } from '../components/ViewWrapper'

function Boom(): never {
  throw new Error('render exploded')
}

describe('ViewWrapper (#513)', () => {
  it('renders its children when data is present', () => {
    render(
      <ViewWrapper data={[1]}>
        <div>signal rows</div>
      </ViewWrapper>,
    )

    expect(screen.getByText('signal rows')).toBeTruthy()
  })

  it('shows the empty state for an empty data set', () => {
    render(
      <ViewWrapper data={[]} emptyMessage="Nothing to show">
        <div>signal rows</div>
      </ViewWrapper>,
    )

    expect(screen.getByText('Nothing to show')).toBeTruthy()
  })

  it('shows the error state with the message', () => {
    render(
      <ViewWrapper data={[]} error="Unable to load signals">
        <div>signal rows</div>
      </ViewWrapper>,
    )

    expect(screen.getByText('Error')).toBeTruthy()
    expect(screen.getByText('Unable to load signals')).toBeTruthy()
  })

  it('shows the backend-unavailable state for null data', () => {
    render(
      <ViewWrapper data={null}>
        <div>signal rows</div>
      </ViewWrapper>,
    )

    expect(screen.getByText('Backend offline — will retry automatically')).toBeTruthy()
  })

  it('catches a render error in the boundary', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      render(
        <ViewWrapper data={[1]}>
          <Boom />
        </ViewWrapper>,
      )

      expect(screen.getByText(/Something went wrong/)).toBeTruthy()
    } finally {
      consoleError.mockRestore()
    }
  })
})
