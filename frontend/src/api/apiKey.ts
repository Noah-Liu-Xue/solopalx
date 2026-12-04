import client from './client'

export interface ApiKeyStatus {
  provider: string | null
  keyHint: string | null
  isActive: boolean
}

export const apiKeyApi = {
  save(provider: string, apiKey: string) {
    return client.post<{ code: number; data: ApiKeyStatus; msg: string }>('/api/user/api-key', { provider, apiKey })
  },
  getStatus() {
    return client.get<ApiKeyStatus>('/api/user/api-key')
  },
  remove() {
    return client.delete<{ code: number; msg: string }>('/api/user/api-key')
  },
  test() {
    return client.post<{ code: number; msg: string }>('/api/user/api-key/test')
  },
}
