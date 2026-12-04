package com.example.webappshell;

/**
 * App 是否处于「前台可见」的全局状态。
 *
 * 微信式体验的关键细节：App 正在前台时，AI 主动消息只走应用内顶部横幅（前端 useGlobalNotify），
 * 不再额外弹系统通知——否则用户在看着 App，通知栏和横幅同时响一声，非常吵。
 * 由 MainActivity 的 onStart / onStop 维护（只有这一个 Activity，足够准确）。
 */
public final class AppVisibility {

    private static volatile boolean visible = false;

    public static void set(boolean v) {
        visible = v;
    }

    public static boolean isVisible() {
        return visible;
    }

    private AppVisibility() {
    }
}
