import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './styles/global.css'
import { initTheme } from './composables/useTheme'

// 主题：index.html 首屏脚本已先设一次；这里补上系统颜色方案变化监听
initTheme()

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')
