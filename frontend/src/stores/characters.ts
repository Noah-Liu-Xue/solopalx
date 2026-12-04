import { defineStore } from 'pinia'
import { ref } from 'vue'
import { charactersApi } from '../api/characters'
import type { Character, CharacterTemplate } from '../types'

export const useCharactersStore = defineStore('characters', () => {
  const characters = ref<Character[]>([])
  const templates = ref<CharacterTemplate[]>([])
  const identityTags = ref<string[]>([])

  async function fetchCharacters() {
    const res = await charactersApi.list()
    characters.value = res.data
  }

  async function fetchTemplates() {
    const res = await charactersApi.templates()
    templates.value = res.data
  }

  async function fetchIdentityTags() {
    const res = await charactersApi.identityTags()
    identityTags.value = res.data.tags
  }

  async function init() {
    await Promise.all([fetchCharacters(), fetchTemplates(), fetchIdentityTags()])
  }

  async function createCharacter(data: Partial<Character>) {
    const res = await charactersApi.create(data)
    await fetchCharacters()
    return res.data
  }

  async function updateCharacter(id: number, data: Partial<Character>) {
    const res = await charactersApi.update(id, data)
    await fetchCharacters()
    return res.data
  }

  async function deleteCharacter(id: number) {
    await charactersApi.remove(id)
    await fetchCharacters()
  }

  // 置顶/取消置顶：后端已按 pinned_at 排序，成功后重新拉取列表即可
  async function pinCharacter(id: number, pinned: boolean) {
    await charactersApi.pin(id, pinned)
    await fetchCharacters()
  }

  return {
    characters,
    templates,
    identityTags,
    fetchCharacters,
    fetchTemplates,
    fetchIdentityTags,
    init,
    createCharacter,
    updateCharacter,
    deleteCharacter,
    pinCharacter,
  }
})
