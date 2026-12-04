import client from './client'
import type { Character, CharacterTemplate } from '../types'

export const charactersApi = {
  list() {
    return client.get<Character[]>('/api/characters')
  },
  templates() {
    return client.get<CharacterTemplate[]>('/api/characters/templates')
  },
  identityTags() {
    return client.get<{ tags: string[] }>('/api/characters/identity-tags')
  },
  create(data: Partial<Character>) {
    return client.post<Character>('/api/characters', data)
  },
  get(id: number) {
    return client.get<Character>(`/api/characters/${id}`)
  },
  update(id: number, data: Partial<Character>) {
    return client.put<Character>(`/api/characters/${id}`, data)
  },
  remove(id: number) {
    return client.delete(`/api/characters/${id}`)
  },
  pin(id: number, pinned: boolean) {
    return client.put<{ code: number; pinned: boolean; msg: string }>(`/api/characters/${id}/pin`, { pinned })
  },
  uploadAvatar(id: number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post(`/api/characters/${id}/upload-avatar`, form)
  },
  uploadBackground(id: number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post(`/api/characters/${id}/upload-background`, form)
  },
}
