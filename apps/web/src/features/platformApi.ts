import type { components } from '../schema'
import { SessionExpired } from './session'

type Schema = components['schemas']
export type Period = Schema['Period']
export type Expiry = Schema['Expiry']
export type BusinessAccess = Schema['BusinessAccess']
export type Entry = Schema['DirectoryEntry']
export type Dashboard = Schema['Dashboard']

export const day = (value: string) => new Date(value).toLocaleDateString('en-IN', {
  dateStyle: 'medium', timeZone: 'Asia/Kolkata',
})
export const instant = (value: string) => new Date(value).toLocaleString('en-IN', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata',
}) + ' IST'

export async function platformRead<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch('/api/v1/platform/' + path, { signal, cache: 'no-store' })
  if ([401, 403].includes(response.status)) throw new SessionExpired()
  if (!response.ok) throw new Error('Couldn’t load platform data.')
  return response.json()
}

export class ChangeError extends Error {}

export async function platformWrite(
  path: 'terms' | 'terms/preview' | 'requests',
  csrf: string, body: Period | Schema['AccessChange'] | Schema['Answer'],
) {
  const response = await fetch('/api/v1/platform/' + path, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body),
  })
  if ([401, 403].includes(response.status)) throw new SessionExpired()
  if (response.status === 409) throw new ChangeError('This record changed. Refresh and review before trying again.')
  if (response.status === 422) throw new ChangeError('Choose a valid period ending after the current access expires.')
  if (!response.ok) throw new Error()
  return response
}

export async function previewPeriod(csrf: string, body: Period): Promise<Expiry> {
  const response = await platformWrite('terms/preview', csrf, body)
  return response.json()
}
