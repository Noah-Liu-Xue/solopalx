import client from './client'
import type { Message } from '../types'

export const chatApi = {
  getHistory(roomId: number, limit = 25, beforeId?: number, beforeTs?: string) {
    let url = `/api/rooms/${roomId}/messages?limit=${limit}`
    if (beforeId) url += `&before_id=${beforeId}`
    if (beforeTs) url += `&before_ts=${encodeURIComponent(beforeTs)}`
    return client.get<Message[]>(url)
  },
  deleteMessage(roomId: number, msgId: number) {
    return client.delete<{ code: number; msg: string; message_ids: number[] }>(`/api/rooms/${roomId}/messages/${msgId}`)
  },
  recallMessages(roomId: number, messageIds: number[]) {
    return client.post<{ code: number; msg: string; count: number; message_ids: number[]; content?: string | null; image_url?: string | null; error?: string | null }>(`/api/rooms/${roomId}/messages/recall`, { message_ids: messageIds })
  },
  batchDeleteMessages(roomId: number, messageIds: number[]) {
    return client.post<{ code: number; msg: string; count: number; message_ids: number[] }>(`/api/rooms/${roomId}/messages/batch-delete`, { message_ids: messageIds })
  },
  forwardMessages(roomId: number, messageIds: number[], targetRoomId: number) {
    return client.post<{ code: number; msg: string; count: number }>(`/api/rooms/${roomId}/messages/forward`, { message_ids: messageIds, target_room_id: targetRoomId })
  },
  /** 清空该会话聊天记录（硬删除，不可恢复）。alsoMemory=true 时同时清理由记录派生的记忆/摘要 */
  clearMessages(roomId: number, alsoMemory = true) {
    return client.post<{ code: number; msg: string; count: number }>(`/api/rooms/${roomId}/messages/clear`, { also_memory: alsoMemory })
  },
  clearStories(roomId: number) {
    return client.delete<{ code: number; msg: string }>(`/api/rooms/${roomId}/stories`)
  },
  uploadImage(file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post<{ code: number; data: string; image_url: string; msg: string }>('/api/rooms/upload-image', form)
  },
  uploadAudio(file: File) {
    const form = new FormData()
    form.append('file', file)
    return client.post<{ code: number; data: string; audio_url: string; msg: string }>('/api/rooms/upload-audio', form)
  },
}
