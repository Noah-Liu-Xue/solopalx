import client from './client'
import type { StoryGroup, StoryChapterDetail, CharacterStoriesData } from '../types'

export const storiesApi = {
  // 故事首页：角色分组卡片
  getGroups() {
    return client.get<StoryGroup[]>('/api/story-groups')
  },
  // 自定义分组标题
  updateGroupTitle(characterId: number, title: string) {
    return client.patch<{ code: number; msg: string }>(`/api/story-groups/${characterId}`, { title })
  },
  // 角色故事页：角色信息 + 章节时间线（懒加载）
  getChapters(characterId: number) {
    return client.get<CharacterStoriesData>(`/api/story-groups/${characterId}/chapters`)
  },
  // 章节详情页
  getChapter(characterId: number, chapterId: number) {
    return client.get<StoryChapterDetail>(`/api/story-groups/${characterId}/chapters/${chapterId}`)
  },
  // 反馈（favorite / reread / share ...）
  feedback(characterId: number, chapterId: number, action: string) {
    return client.post<{ code: number; msg: string }>(
      `/api/story-groups/${characterId}/chapters/${chapterId}/feedback`,
      { action },
    )
  },
  // 编辑章节标题
  editTitle(characterId: number, chapterId: number, title: string) {
    return client.patch<{ code: number; msg: string }>(
      `/api/story-groups/${characterId}/chapters/${chapterId}`,
      { title },
    )
  },
  // 删除章节
  removeChapter(characterId: number, chapterId: number) {
    return client.delete<{ code: number; msg: string }>(
      `/api/story-groups/${characterId}/chapters/${chapterId}`,
    )
  },
}
