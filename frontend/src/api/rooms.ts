import client from './client'
import type { Room } from '../types'

export const roomsApi = {
  list(type?: 'private' | 'group') {
    const url = type ? `/api/rooms?type=${type}` : '/api/rooms'
    return client.get<Room[]>(url)
  },
  // 群聊列表（微信群样式）：只取群聊房间
  listGroups() {
    return client.get<Room[]>('/api/rooms?type=group')
  },
  // 置顶/取消置顶群聊（长按菜单用）
  pin(roomId: number, pinned: boolean) {
    return client.put<{ code: number; pinned: boolean; msg: string }>(`/api/rooms/${roomId}/pin`, { pinned })
  },
  create(data: { name?: string; type: string; scene_id?: number; ai_enabled?: boolean; character_id?: number; character_ids?: number[] }) {
    return client.post<{ code: number; data: { id: number; name?: string; type: string } }>('/api/rooms', data)
  },
  listGroupCharacters(roomId: number) {
    return client.get<{ id: number; name: string; avatar_url?: string | null; identity?: string }[]>(`/api/rooms/${roomId}/characters`)
  },
  addGroupCharacters(roomId: number, characterIds: number[]) {
    return client.post(`/api/rooms/${roomId}/characters`, { character_ids: characterIds })
  },
  removeGroupCharacter(roomId: number, characterId: number) {
    return client.delete(`/api/rooms/${roomId}/characters/${characterId}`)
  },
  // 群设置：改名 / 头像 / 背景
  updateProfile(roomId: number, data: { name?: string; avatar_url?: string; background_image?: string }) {
    return client.put<{ code: number; data: { id: number; name?: string; avatar_url?: string | null; background_image?: string | null } }>(`/api/rooms/${roomId}/profile`, data)
  },
  uploadAvatar(roomId: number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post(`/api/rooms/${roomId}/upload-avatar`, form)
  },
  uploadBackground(roomId: number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post(`/api/rooms/${roomId}/upload-background`, form)
  },
  get(id: number) {
    return client.get<Room>(`/api/rooms/${id}`)
  },
  addMember(roomId: number, userId: number, role = 'member') {
    return client.post(`/api/rooms/${roomId}/members`, { user_id: userId, role })
  },
  removeMember(roomId: number, userId: number) {
    return client.delete(`/api/rooms/${roomId}/members/${userId}`)
  },
  updateScene(roomId: number, sceneId: number | null) {
    return client.put(`/api/rooms/${roomId}/scene?scene_id=${sceneId}`)
  },
  delete(roomId: number) {
    return client.delete(`/api/rooms/${roomId}`)
  },
}
