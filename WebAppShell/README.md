# 念安（WebAppShell）

把任意网站（Vue / React / 纯静态等 SPA）封装成 Android App：内置本地 HTTP 服务器 + 热更新，无需重新安装 APK 即可更新网站内容。

**当前状态**：应用名「念安」，图标已生成（粉色「念安」艺术字），已接入服务器 `YOUR_SERVER_IP` 的下载与热更新通道。

| 地址 | 用途 |
|------|------|
| http://YOUR_SERVER_IP/apk/ | 手机浏览器打开的下载页（含安装包检测） |
| http://YOUR_SERVER_IP/apk/app.apk | APK 安装包（构建后上传到 `/opt/solopalx/apk/app.apk`） |
| http://YOUR_SERVER_IP/updates/ | 热更新目录（`version.json` + `app.zip`，对应 `/opt/solopalx/app-updates/`） |

## 特性

- **内置本地服务器**：基于 NanoHTTPD，只监听 `127.0.0.1`，端口自动分配，网站运行在 `http://127.0.0.1:<port>/`（不是 `file://`）。
- **离线可用**：网站静态资源随 APK 打包，首次启动复制到内部存储，断网也能打开。
- **热更新**：启动时后台检查远程 `version.json`，有新版本自动下载 zip → SHA256 校验 → 解压 → 原子替换，失败自动回滚旧版本。
- **安全**：不申请任何存储权限，全部使用内部存储；WebView 禁止文件访问，外部链接交给系统浏览器。

## 技术栈

| 类别 | 方案 |
|------|------|
| 语言 | Java 8（`sourceCompatibility 1.8`） |
| 构建 | Gradle Groovy DSL（AGP 8.2.2 / Gradle 8.2） |
| 最低/目标 API | 24 / 34 |
| 本地服务器 | NanoHTTPD 2.3.1 |
| 网络请求 | OkHttp 4.12.0 |
| JSON | Gson 2.10.1 |
| 异步 | ExecutorService + Handler |
| WebView | Android 原生 WebView（AndroidX AppCompat） |

## 目录结构

```
WebAppShell/
├── settings.gradle                 # 项目设置
├── build.gradle                    # 顶层构建文件
├── gradle.properties
├── gradle/wrapper/gradle-wrapper.properties
├── release.sh                      # 热更新发布脚本
├── deploy/nginx-app.example.com.conf  # Nginx 配置示例
├── app/
│   ├── build.gradle                # 模块构建文件（依赖、SDK 版本）
│   ├── proguard-rules.pro
│   └── src/main/
│       ├── AndroidManifest.xml
│       ├── java/com/example/webappshell/
│       │   ├── MainActivity.java   # 启动服务器、初始化 WebView、处理返回键
│       │   ├── LocalWebServer.java # NanoHTTPD 本地服务器
│       │   ├── WebAppUpdater.java  # 检查/下载/校验/解压/替换
│       │   └── AppConfig.java      # 远程地址、版本号等配置
│       ├── assets/webapp/          # ★ 首次打包的网站静态资源（已复制当前前端 dist）
│       └── res/
│           ├── layout/activity_main.xml
│           ├── mipmap-*/           # ★ 应用图标（念安，legacy + adaptive 全套已生成）
│           ├── values/             # strings / themes / ic_launcher_background
│           └── xml/network_security_config.xml
```

## 快速开始

### 1. 替换网站资源

把你的网站构建产物（含 `index.html`）整个复制到：

```
app/src/main/assets/webapp/
```

例如前端是 Vue 项目：

```bash
rm -rf app/src/main/assets/webapp/*
cp -r ../frontend/dist/* app/src/main/assets/webapp/
```

> 注意：网站必须是**单页应用（SPA）**，且所有资源用相对路径引用，本地服务器会自动做 SPA 回退（找不到的文件返回 `index.html`）。

### 2. 远程更新地址（已配置，无需改）

`AppConfig.java` 已指向本服务器：

```java
public static final String UPDATE_BASE_URL = "http://YOUR_SERVER_IP/updates/";
```

### 3. 构建 APK（三种方式任选）

**方式 A：GitHub Actions（推荐，无需本地环境）**

项目已带 `.github/workflows/build-apk.yml`：把项目推到 GitHub，Actions 会自动构建，构建产物在 Run 页面的 Artifacts（`nianan-apk`）下载。

**方式 B：Android Studio**

打开项目直接 Build → Build APK(s)。

**方式 C：命令行**

```bash
gradle assembleRelease --no-daemon
```

产物在 `app/build/outputs/apk/release/app-release.apk`。

### 4. 上传 APK 供手机浏览器下载

```bash
scp app/build/outputs/apk/release/app-release.apk root@YOUR_SERVER_IP:/opt/solopalx/apk/app.apk
```

上传后下载页 http://YOUR_SERVER_IP/apk/ 的按钮会自动亮起（页面会 HEAD 探测 app.apk 是否存在）。手机浏览器打开下载页即可下载安装。

#### 签名配置

`app/build.gradle` 里 release 默认用了 `signingConfig signingConfigs.debug` 以便快速验证。正式发布时，请在 `app/build.gradle` 中配置自己的签名：

```groovy
android {
    signingConfigs {
        release {
            storeFile file("keystore/release.jks")
            storePassword "你的密码"
            keyAlias "你的别名"
            keyPassword "你的密码"
        }
    }
    buildTypes {
        release {
            signingConfig signingConfigs.release
        }
    }
}
```

## 服务器配置（已配置完成）

服务器 nginx（宝塔，`/www/server/panel/vhost/nginx/solopalx.conf`）已加两个 location：

```nginx
location /apk/     { alias /opt/solopalx/apk/; index index.html; add_header Cache-Control "no-cache"; }
location /updates/ { alias /opt/solopalx/app-updates/; add_header Cache-Control "no-cache"; }
```

同时在 `/www/server/nginx/conf/mime.types` 补了 `application/vnd.android.package-archive apk;`。

目录约定：

- `http://YOUR_SERVER_IP/apk/` → `/opt/solopalx/apk/`（下载页 `index.html` + `icon-512.png` + `app.apk`）
- `http://YOUR_SERVER_IP/updates/` → `/opt/solopalx/app-updates/`（`app.zip` + `version.json`）

## 发布更新

1. 编辑 `release.sh` 顶部配置（服务器信息、BASE_URL、DIST_DIR、是否构建）。
2. 执行：

```bash
./release.sh
```

脚本会：构建网站 → 打包 `app.zip` → 计算 SHA256 → 生成 `version.json` → 上传到服务器 `/opt/solopalx/app-updates/`。

`version.json` 格式：

```json
{
  "version": 1718000000,
  "zipUrl": "http://YOUR_SERVER_IP/updates/app.zip",
  "sha256": "abc123...",
  "force": false,
  "minAppVersion": 1
}
```

| 字段 | 说明 |
|------|------|
| `version` | 版本号，大于 App 本地版本号才触发更新（建议用时间戳） |
| `zipUrl` | 更新包地址 |
| `sha256` | 更新包的 SHA256（小写十六进制），留空则跳过校验 |
| `force` | 是否强制更新（预留字段，当前实现为提示重启后生效） |
| `minAppVersion` | 该内容要求的最低 APK `versionCode`，低于则提示升级 App |

## 热更新流程（内置逻辑）

1. App 启动后，后台请求 `version.json`。
2. 比较远程 `version` 与本地存储的版本号（初始为 `BUNDLED_VERSION`）。
3. 若远程更高，下载 `zipUrl` 到缓存目录。
4. 校验 SHA256。
5. 解压到 `filesDir/webapp_tmp`。
6. 原子替换：`webapp` → `webapp_old`，`webapp_tmp` → `webapp`，删除 `webapp_old`；失败则回滚。
7. 保存新版本号，提示重启后生效（下次启动加载新资源）。

**可靠性保证**：更新失败不影响旧版本；远程不可达时继续用本地版本；下载解压全在后台线程，UI 通过 Handler 切回主线程。

## 验收对照

- ✅ 安装 APK 后，断网也能打开网站（资源随 APK 打包）。
- ✅ 网站运行在 `http://127.0.0.1`，不是 `file://`。
- ✅ 修改服务器 `version.json` 和 `app.zip` 后，重启 App 自动更新。
- ✅ 更新失败时，App 仍用旧版本。
- ✅ 本地服务器只监听 `127.0.0.1`，不对外暴露。
- ✅ `./gradlew assembleRelease` 可生成 APK。
