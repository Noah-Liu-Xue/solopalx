import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = createRouter({
  history: createWebHistory(),
  // 切页时回到顶部：避免 WebView 保留上一页的滚动位置，导致新页面「先渲染在中间/底部再跳回」的上下跳动
  scrollBehavior() {
    return { top: 0 }
  },
  routes: [
    { path: '/login', name: 'Login', component: () => import('../views/LoginView.vue') },
    { path: '/register', name: 'Register', component: () => import('../views/RegisterView.vue') },
    { path: '/', redirect: (to) => ({ path: '/characters', query: to.query }) },
    { path: '/chat/:roomId', name: 'Chat', component: () => import('../views/ChatView.vue'), meta: { requiresAuth: true } },
    { path: '/characters', name: 'Characters', component: () => import('../views/CharactersView.vue'), meta: { requiresAuth: true } },
    { path: '/characters/new', name: 'CharacterNew', component: () => import('../views/CharacterEditView.vue'), meta: { requiresAuth: true } },
    { path: '/characters/:id/edit', name: 'CharacterEdit', component: () => import('../views/CharacterEditView.vue'), meta: { requiresAuth: true } },
    { path: '/stories', name: 'Stories', component: () => import('../views/StoriesView.vue'), meta: { requiresAuth: true } },
    { path: '/stories/:characterId', name: 'CharacterStories', component: () => import('../views/CharacterStoriesView.vue'), meta: { requiresAuth: true } },
    { path: '/stories/:characterId/:chapterId', name: 'ChapterDetail', component: () => import('../views/ChapterDetailView.vue'), meta: { requiresAuth: true } },
    { path: '/settings', name: 'Settings', component: () => import('../views/SettingsView.vue'), meta: { requiresAuth: true } },
    { path: '/settings/profile', name: 'SettingsProfile', component: () => import('../views/SettingsProfile.vue'), meta: { requiresAuth: true } },
    { path: '/settings/email', name: 'SettingsEmail', component: () => import('../views/EmailBindView.vue'), meta: { requiresAuth: true } },
    { path: '/settings/password', name: 'SettingsPassword', component: () => import('../views/PasswordChangeView.vue'), meta: { requiresAuth: true } },
    { path: '/settings/appearance', name: 'SettingsAppearance', component: () => import('../views/SettingsAppearance.vue'), meta: { requiresAuth: true } },
    { path: '/settings/ai', name: 'SettingsAI', component: () => import('../views/SettingsAI.vue'), meta: { requiresAuth: true } },
    { path: '/settings/api-key', name: 'ApiKey', component: () => import('../views/ApiKeyView.vue'), meta: { requiresAuth: true } },
    { path: '/settings/complaint', name: 'Complaint', component: () => import('../views/ComplaintView.vue'), meta: { requiresAuth: true } },
    { path: '/groups', name: 'Groups', component: () => import('../views/ScenesView.vue'), meta: { requiresAuth: true } },
    { path: '/scenes', redirect: (to) => ({ path: '/groups', query: to.query }) },
    { path: '/admin', name: 'Admin', component: () => import('../views/AdminView.vue'), meta: { requiresAuth: true, requiresAdmin: true } },
  ],
})

// 路由守卫：未登录用户访问受保护页面时重定向到登录页
router.beforeEach(async (to) => {
  // 兜底：异常路径（如 %2F 被解码成 //、多余斜杠等）统一重定向到首页。
  // 用 window.location.replace 做真实 URL 跳转（而非 Vue Router 内部重定向），
  // 否则地址栏会一直停留在 //（%2F），登录后也无法回到干净的根路径。
  // 保留 query：App 壳靠 ?sd=1 传递系统深色标记，丢掉会导致首屏主题闪烁。
  const rawPath = to.fullPath
  if (rawPath === '//' || rawPath.startsWith('//') || rawPath.includes('///')) {
    if (typeof window !== 'undefined') {
      const qs = window.location.search || ''
      window.location.replace('/' + qs)
      return false
    }
    return { path: '/characters', query: to.query }
  }

  if (to.meta.requiresAuth) {
    const auth = useAuthStore()
    // 重定向一律带上 query，否则 ?sd=1（系统深色标记）会在跳转过程中丢失
    if (!auth.isLoggedIn()) return { name: 'Login', query: to.query }
    if (!auth.user) await auth.fetchUser()
    if (!auth.isLoggedIn()) return { name: 'Login', query: to.query }
    // 管理员专属页面：非 admin 一律重定向回首页
    if (to.meta.requiresAdmin && !auth.isAdmin()) return { path: '/characters', query: to.query }
  }
})

export default router
