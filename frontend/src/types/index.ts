export interface User {
  id: number
  username: string
  nickname?: string
  birthday?: string
  city?: string
  personality?: string
  personality_desc?: string
  background_story?: string
  background_image?: string
  avatar_url?: string
  role?: string
  is_banned?: boolean
  created_at: string
}

export interface Message {
  id?: number
  room_id?: number
  sender_id?: number
  sender_name?: string
  // AI 消息归属角色 id（改名后历史按此反查新名）
  character_id?: number | null
  role: 'user' | 'assistant' | 'system'
  content: string
  image_url?: string | null
  // 消息类型：text / voice / image（语音消息 audio_url 非空，图片消息 image_url 非空）
  msg_type?: 'text' | 'voice' | 'image' | string
  // 语音消息：音频相对路径 + 时长（秒）
  audio_url?: string | null
  duration?: number | null
  created_at?: string
  isTyping?: boolean
  turnId?: string
  // 服务器时钟时间戳（epoch 毫秒，排序主键）与服务器递增序号（排序副键），用于跨端统一渲染顺序
  server_ts?: number
  server_seq?: number
  _seq?: number
  // AI 主动消息（私聊主动关怀 / 群内 AI 自聊）
  is_proactive?: boolean
}

// AI 自主聊天开关与频率（user_prefs）
export interface UserPref {
  proactive_private: boolean
  group_self_chat: boolean
  dnd_start?: string | null
  dnd_end?: string | null
  max_proactive_daily: number
  max_group_rounds: number
  usage_reminder?: boolean
}

export interface Room {
  id: number
  name?: string
  type: 'private' | 'group'
  scene_id?: number
  owner_id: number
  character_id?: number
  ai_enabled: boolean
  avatar_url?: string
  background_image?: string
  pinned_at?: string | null
  created_at?: string
  members: RoomMember[]
  member_count?: number
  // 群聊列表增强：绑定角色与最新一条消息（微信群列表样式）
  character?: { id: number; name: string; avatar_url?: string | null }
  characters?: { id: number; name: string; avatar_url?: string | null; identity?: string }[]
  last_message?: { content: string; created_at?: string; role?: string; image_url?: string | null }
}

export interface RoomMember {
  user_id: number
  username: string
  nickname?: string
  avatar_url?: string
  role: string
}

export interface Scene {
  id: number
  name: string
  description?: string
  system_prompt_override?: string
  prompt_modifier?: string
  mood?: string
  location?: string
  time_context?: string
  is_active: boolean
  owner_id: number
  created_at: string
  updated_at: string
}

export interface Character {
  id: number
  owner_id: number
  name: string
  identity: string
  relationship?: string
  personality?: string
  background_story?: string
  speaking_style?: string
  greeting?: string
  avatar_url?: string
  background_image?: string
  story_group_title?: string
  is_active: boolean
  room_id?: number
  pinned_at?: string | null
  created_at: string
  // TTS 音色（edge-tts voice 名，如 zh-CN-XiaoxiaoNeural）；空=默认晓晓
  voice?: string | null
}

export interface CharacterTemplate {
  name: string
  identity: string
  relationship?: string
  personality?: string
  background_story?: string
  speaking_style?: string
  greeting?: string
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  role?: string
}

// --------------------------------------------------------------------------- 「我们的故事」三层结构

export interface StoryLatestChapter {
  id: number
  chapterNo: number
  title: string
  createdAt: string | null
}

export interface StoryGroup {
  characterId: number
  name: string
  identity: string
  avatarUrl?: string | null
  groupTitle: string
  chapterCount: number
  latestChapter: StoryLatestChapter | null
  lastUpdatedAt: string | null
}

export interface StoryChapter {
  id: number
  characterId?: number | null
  roomId?: number
  chapterNo: number
  title: string
  summary?: string | null
  keywords: string[]
  emotion?: string | null
  eventType?: string | null
  importance: number
  novelty: number
  createdAt: string | null
}

export interface StoryChapterDetail extends StoryChapter {
  content: string
  favorited?: boolean
}

export interface StoryGroupInfo {
  characterId: number
  name: string
  identity: string
  avatarUrl?: string | null
  groupTitle: string
  chapterCount: number
}

export interface CharacterStoriesData {
  character: StoryGroupInfo
  chapters: StoryChapter[]
}
