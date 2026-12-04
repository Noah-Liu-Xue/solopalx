import client from './client'
import type { TokenResponse } from '../types'

export const authApi = {
  register(username: string, password: string, nickname?: string) {
    return client.post<TokenResponse>('/api/auth/register', { username, password, nickname })
  },
  login(username: string, password: string) {
    return client.post<TokenResponse>('/api/auth/login', { username, password })
  },
  refresh(refreshToken: string) {
    return client.post<TokenResponse>('/api/auth/refresh', { refresh_token: refreshToken })
  },
  // 发验证码：reset=找回密码（公开） login=验证码登录（公开） bind=绑定邮箱（需登录，走另一个口）
  sendCode(email: string, purpose: 'reset' | 'bind' | 'login') {
    const url = purpose === 'bind' ? '/api/auth/send-bind-code' : '/api/auth/send-code'
    return client.post<{ message: string }>(url, { email, purpose })
  },
  loginByCode(email: string, code: string) {
    return client.post<TokenResponse>('/api/auth/login-by-code', { email, code })
  },
  resetPassword(email: string, code: string, new_password: string) {
    return client.post<{ message: string }>('/api/auth/reset-password', { email, code, new_password })
  },
  bindEmail(email: string, code: string) {
    return client.post<{ message: string }>('/api/auth/bind-email', { email, code })
  },
  changePassword(old_password: string, new_password: string) {
    return client.post<{ message: string }>('/api/auth/change-password', { old_password, new_password })
  },
}
