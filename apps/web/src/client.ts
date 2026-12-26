import createClient from 'openapi-fetch'
import type { paths } from './schema'

export const api = createClient<Pick<paths, '/health/live' | '/health/ready'>>({ baseUrl: '/api' })
