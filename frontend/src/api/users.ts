import client from './client'
import type { User, UserPref } from '../types'

export const usersApi = {
  getConfig() {
    return client.get<User>('/api/users/me/config')
  },
  updateConfig(data: Partial<User>) {
    return client.put('/api/users/me/config', data)
  },
  uploadBackground(file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post('/api/users/me/upload-background', form)
  },
  uploadAvatar(file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post('/api/users/me/upload-avatar', form)
  },
  getPrefs() {
    return client.get<{ code: number; data: UserPref }>('/api/ai/prefs')
  },
  updatePrefs(data: Partial<UserPref>) {
    return client.put('/api/ai/prefs', data)
  },
}
