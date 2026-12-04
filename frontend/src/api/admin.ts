import client from './client'

export interface AdminStats {
  total_users: number
  total_admins: number
  banned_users: number
  total_characters: number
  total_rooms: number
  total_messages: number
  total_chapters: number
  total_api_keys: number
  today_users: number
  today_messages: number
}

export interface AdminUserItem {
  id: number
  username: string
  nickname?: string | null
  role: string
  is_banned: boolean
  avatar_url?: string | null
  message_count: number
  created_at: string | null
}

export interface AdminUserDetail {
  id: number
  username: string
  nickname?: string | null
  role: string
  is_banned: boolean
  avatar_url?: string | null
  city?: string | null
  birthday?: string | null
  created_at: string | null
  message_count: number
  character_count: number
  room_count: number
  api_key_hint?: string | null
  characters: { id: number; name: string; identity: string; is_active: boolean }[]
}

export interface AdminAuditLogItem {
  id: number
  admin_id: number
  admin_username: string
  action: string
  target_type?: string | null
  target_id?: number | null
  detail?: any
  ip?: string | null
  created_at: string | null
}

export interface Paged<T> {
  total: number
  page: number
  page_size: number
  items: T[]
}

export interface ViolationItem {
  user_id: number
  username?: string | null
  total_violations: number
  is_banned: boolean
  banned_until?: string | null
  last_violation_at?: string | null
}

export interface ModerationLogItem {
  id: number
  user_id: number
  direction: string
  content: string
  violation_type?: string | null
  action_taken?: string | null
  created_at: string | null
}

export interface AdminComplaintItem {
  id: number
  user_id: number
  username?: string | null
  type: string
  description: string
  status: string
  admin_reply?: string | null
  created_at: string | null
  resolved_at?: string | null
}

export interface ComplianceInfo {
  app_name: string
  ai_models: { provider: string; model: string; filing_no: string; note: string }[]
  algorithm_filing_no: string
  security_assessment: string
  data_location: string
  moderation_enabled: boolean
  ai_moderation_enabled: boolean
  violation_ban_threshold: number
}

export const adminApi = {
  getStats() {
    return client.get<AdminStats>('/api/admin/stats')
  },
  listUsers(params: { page?: number; page_size?: number; keyword?: string } = {}) {
    return client.get<Paged<AdminUserItem>>('/api/admin/users', { params })
  },
  getUserDetail(userId: number) {
    return client.get<AdminUserDetail>(`/api/admin/users/${userId}`)
  },
  banUser(userId: number, banned: boolean) {
    return client.post<{ code: number; msg: string }>(`/api/admin/users/${userId}/ban`, { banned })
  },
  changeRole(userId: number, role: string) {
    return client.put<{ code: number; msg: string }>(`/api/admin/users/${userId}/role`, { role })
  },
  deleteUser(userId: number) {
    return client.delete<{ code: number; msg: string }>(`/api/admin/users/${userId}`)
  },
  listAuditLogs(params: { page?: number; page_size?: number } = {}) {
    return client.get<Paged<AdminAuditLogItem>>('/api/admin/audit-logs', { params })
  },
  // 合规
  getComplianceInfo() {
    return client.get<ComplianceInfo>('/api/admin/compliance')
  },
  listViolations(params: { page?: number; page_size?: number } = {}) {
    return client.get<Paged<ViolationItem>>('/api/admin/moderation/violations', { params })
  },
  listModerationLogs(params: { page?: number; page_size?: number; direction?: string } = {}) {
    return client.get<Paged<ModerationLogItem>>('/api/admin/moderation/logs', { params })
  },
  unbanViolation(userId: number) {
    return client.post<{ code: number; msg: string }>(`/api/admin/moderation/violations/${userId}/unban`)
  },
  listComplaints(params: { page?: number; page_size?: number; status?: string } = {}) {
    return client.get<Paged<AdminComplaintItem>>('/api/admin/complaints', { params })
  },
  resolveComplaint(complaintId: number, status: string, reply?: string) {
    return client.post<{ code: number; msg: string }>(`/api/admin/complaints/${complaintId}/resolve`, { status, reply })
  },
}
