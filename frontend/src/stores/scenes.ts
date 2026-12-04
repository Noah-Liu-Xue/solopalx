import { defineStore } from 'pinia'
import { ref } from 'vue'
import { scenesApi } from '../api/scenes'
import type { Scene } from '../types'

export const useScenesStore = defineStore('scenes', () => {
  const scenes = ref<Scene[]>([])

  async function fetchScenes() {
    const res = await scenesApi.list()
    scenes.value = res.data
  }

  async function createScene(data: Partial<Scene>) {
    await scenesApi.create(data)
    await fetchScenes()
  }

  async function updateScene(id: number, data: Partial<Scene>) {
    await scenesApi.update(id, data)
    await fetchScenes()
  }

  async function deleteScene(id: number) {
    await scenesApi.delete(id)
    await fetchScenes()
  }

  return { scenes, fetchScenes, createScene, updateScene, deleteScene }
})
