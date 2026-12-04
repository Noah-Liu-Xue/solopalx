import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import legacy from '@vitejs/plugin-legacy'

export default defineConfig({
  plugins: [
    vue(),
    // 旧内核兼容：Android WebView / 老浏览器不支持 ES Module 或 ES2020 语法时，
    // 自动回退到 SystemJS nomodule 包 + polyfill，避免白屏/骨架屏卡死。
    // 目标从 Chrome>=61（2017）上调到 Chrome>=87（2020）：当前设备内核远高于此，
    // 过低的 target 会让 modern 包也 down-level + 注入大量用不上的 polyfill（126KB），
    // 白白拖慢首屏解析/执行。
    legacy({
      targets: ['Chrome >= 87', 'Android >= 87', 'iOS >= 13'],
      // 关闭现代包的 core-js polyfill：现代 WebView（Chrome 87+）本身已支持 ES2020+ 语法，
      // 无需再注入 126KB 的 polyfill。旧内核仍走 legacy nomodule 回退包（自带 polyfill）。
      modernPolyfills: false,
    }),
  ],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://localhost:8000', changeOrigin: true },
      '/ws': { target: 'ws://localhost:8000', ws: true },
      '/uploads': { target: 'http://localhost:8000', changeOrigin: true },
    },
  },
  build: {
    // 不清空输出目录：避免本地构建时触发批量删除保护（dist/assets 旧文件会被覆盖/残留，
    // 部署时远端用完整 dist 覆盖即可，不影响线上）
    emptyOutDir: false,
    // 语法目标上调到 es2019（Chrome 73+），产物更小、运行更快；Chrome 87 完全覆盖
    target: 'es2019',
    rollupOptions: {
      output: {
        // 手动拆包：把稳定的第三方依赖单独成 chunk，配合 nginx 的 30d 长缓存，
        // 业务代码更新时用户只需重新下载业务 chunk，vendor 命中缓存，减少重复下载
        manualChunks: {
          vendor: ['vue', 'vue-router', 'pinia', 'axios'],
        },
      },
    },
    // 加强混淆：用 terser 替代默认 esbuild，开启更强的混淆选项
    minify: 'terser',
    terserOptions: {
      compress: {
        // 关闭一些会暴露字符串/结构的优化，增强混淆
        passes: 2,
        // 保留 console 有助于排查线上问题；如需彻底隐藏可删掉此条
        drop_console: false,
        drop_debugger: true,
      },
      mangle: {
        // 打乱顶层作用域变量名，增加还原难度
        toplevel: true,
      },
      format: {
        comments: false, // 去除所有注释
      },
    },
  },
})
