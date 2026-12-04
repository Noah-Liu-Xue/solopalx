import { defineStore } from 'pinia'
import { ref } from 'vue'
import { roomsApi } from '../api/rooms'
import type { Room } from '../types'

export const useRoomsStore = defineStore('rooms', () => {
  const rooms = ref<Room[]>([])
  const activeRoomId = ref<number | null>(null)

  async function fetchRooms() {
    const res = await roomsApi.list()
    rooms.value = res.data
  }

  async function createRoom(name: string, type: string, sceneId?: number) {
    const res = await roomsApi.create({ name, type, scene_id: sceneId })
    await fetchRooms()
    return res.data
  }

  function setActiveRoom(id: number) {
    activeRoomId.value = id
  }

  return { rooms, activeRoomId, fetchRooms, createRoom, setActiveRoom }
})
