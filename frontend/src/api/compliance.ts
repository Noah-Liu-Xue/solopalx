import client from './client'

export interface Complaint {
  id: number
  user_id: number
  type: string
  description: string
  status: string
  admin_reply?: string
  created_at?: string
  resolved_at?: string
}

export const complianceApi = {
  // 提交投诉/申诉
  createComplaint(type: string, description: string) {
    return client.post('/api/user/complaints', { type, description })
  },
  // 我的投诉列表
  listMyComplaints() {
    return client.get<{ items: Complaint[] }>('/api/user/complaints')
  },
  // 导出我的数据（JSON）
  exportData() {
    return client.get('/api/user/data/export')
  },
  // 一键删除我的所有数据（不可恢复）
  deleteData() {
    return client.delete('/api/user/data')
  },
}
