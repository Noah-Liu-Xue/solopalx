package com.example.webappshell;

/**
 * 全局配置。
 *
 * 修改远程更新地址、本地加载 URL 等，改这里即可。
 */
public final class AppConfig {

    /** 远程更新基础地址（服务器 nginx 的 /updates/ 目录）。 */
    public static final String UPDATE_BASE_URL = "http://YOUR_SERVER_IP/updates/";

    /** 后端根地址（用于拼接 WebSocket 等，不含路径）。 */
    public static final String RAW_SERVER = "http://YOUR_SERVER_IP";

    /** 更新清单地址。 */
    public static final String VERSION_JSON_URL = UPDATE_BASE_URL + "version.json";

    /** APK 下载地址（服务器 nginx 的 /apk/ 目录），热更新不够需升级 App 时引导下载。 */
    public static final String APK_DOWNLOAD_URL = RAW_SERVER + "/apk/app.apk";

    /** 随 APK 打包的初始资源版本（version.json 里的 version 要大于它才会触发更新）。 */
    public static final int BUNDLED_VERSION = 1;

    /**
     * 构建版本标签：显示在启动状态条并随诊断上报，
     * 用于远程确认用户手机上实际装的是哪个版本（排查「装没装新版」）。
     */
    public static final String BUILD_TAG = "v33";

    /**
     * WebView 加载本地服务器的 URL 模板，占位符 %d 会被实际端口替换。
     * 注意：必须是根路径「/」而不是「/index.html」——前端是 Vue Router history 模式，
     * 路由表里没有 /index.html 这条记录，直接加载会命中空路由导致黑屏。
     */
    public static final String LOCAL_URL_FORMAT = "http://127.0.0.1:%d/";

    /** 本地服务器只监听回环地址，不对外暴露。 */
    public static final String LOCAL_HOST = "127.0.0.1";

    /** 本地服务器优先使用的固定端口（被占会自动换随机端口并持久化），便于手机浏览器对照测试。 */
    public static final int PREFERRED_PORT = 8080;

    /** assets 内打包网站资源的子目录名。 */
    public static final String ASSET_WEBAPP_DIR = "webapp";

    /** filesDir 下网站资源目录名（运行时真实根目录）。 */
    public static final String WEBAPP_DIR_NAME = "webapp";

    private AppConfig() {
        // 不可实例化
    }
}
