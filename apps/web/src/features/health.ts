import { api } from '../client'

export async function checkHealth() {
  const options = { signal: AbortSignal.timeout(6000), cache: 'no-store' as const }
  const [live, ready] = await Promise.allSettled([
    api.GET('/health/live', options),
    api.GET('/health/ready', options),
  ])
  const online = live.status === 'fulfilled' && live.value.data?.status === 'live'
  const database = ready.status === 'fulfilled' ? ready.value : undefined
  return {
    api: online ? 'Live' : 'Unreachable',
    database: database?.data?.status === 'ready' ? 'Ready'
      : database?.response.status === 503 && database.error?.status === 'unavailable'
        ? 'Unavailable' : 'Unknown',
  }
}
