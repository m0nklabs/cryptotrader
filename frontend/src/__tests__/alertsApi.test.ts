import { describe, it, expect, vi, afterEach } from 'vitest'
import {
  listAlerts,
  getAlert,
  createAlert,
  updateAlert,
  deleteAlert,
  getAlertHistory,
  getAllAlertHistory,
  type Alert,
} from '../api/alerts'

function okResponse(body: unknown = {}) {
  return { ok: true, status: 200, json: async () => body } as Response
}

function stubFetch(body: unknown = {}) {
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
    okResponse(body)
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const alert: Alert = {
  id: 7,
  symbol: 'BTCUSD',
  exchange: 'bitfinex',
  timeframe: '1h',
  condition_type: 'price_above',
  operator: 'above',
  threshold_value: 60000,
  indicator_params: null,
  enabled: true,
  created_at: '2026-12-20T00:00:00Z',
  triggered_at: null,
  trigger_count: 0,
}

describe('alerts API client URL prefix (#534)', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('lists alerts through /api/alerts with the filter query', async () => {
    const fetchMock = stubFetch({ alerts: [alert], count: 1 })

    const result = await listAlerts({ symbol: 'BTCUSD', exchange: 'bitfinex', enabled_only: true })

    expect(result.count).toBe(1)
    expect(String(fetchMock.mock.calls[0][0])).toBe(
      '/api/alerts/?symbol=BTCUSD&exchange=bitfinex&enabled_only=true'
    )
    expect(fetchMock.mock.calls[0][1]?.method).toBeUndefined()
  })

  it('lists alerts through /api/alerts without a query string', async () => {
    const fetchMock = stubFetch({ alerts: [], count: 0 })

    await listAlerts()

    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/alerts/')
  })

  it('creates an alert with POST /api/alerts/', async () => {
    const fetchMock = stubFetch(alert)

    await createAlert({
      symbol: 'BTCUSD',
      exchange: 'bitfinex',
      timeframe: '1h',
      condition: { type: 'price_above', operator: 'above', value: 60000 },
    })

    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/alerts/')
    expect(fetchMock.mock.calls[0][1]?.method).toBe('POST')
  })

  it('reads, updates and deletes one alert through /api/alerts/<id>', async () => {
    const fetchMock = stubFetch(alert)

    await getAlert(7)
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/alerts/7')

    await updateAlert(7, { enabled: false })
    expect(String(fetchMock.mock.calls[1][0])).toBe('/api/alerts/7')
    expect(fetchMock.mock.calls[1][1]?.method).toBe('PATCH')

    await deleteAlert(7)
    expect(String(fetchMock.mock.calls[2][0])).toBe('/api/alerts/7')
    expect(fetchMock.mock.calls[2][1]?.method).toBe('DELETE')
  })

  it('reads alert history through /api/alerts history routes', async () => {
    const fetchMock = stubFetch({ history: [], count: 0 })

    await getAlertHistory(7, 25)
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/alerts/7/history?limit=25')

    await getAllAlertHistory(50)
    expect(String(fetchMock.mock.calls[1][0])).toBe('/api/alerts/history/all?limit=50')
  })
})
