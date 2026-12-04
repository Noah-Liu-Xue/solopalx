import client from './client'
import type { Scene } from '../types'

export const scenesApi = {
  list() {
    return client.get<Scene[]>('/api/scenes')
  },
  create(data: Partial<Scene>) {
    return client.post('/api/scenes', data)
  },
  get(id: number) {
    return client.get<Scene>(`/api/scenes/${id}`)
  },
  update(id: number, data: Partial<Scene>) {
    return client.put(`/api/scenes/${id}`, data)
  },
  delete(id: number) {
    return client.delete(`/api/scenes/${id}`)
  },
}
