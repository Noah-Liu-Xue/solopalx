package com.example.webappshell;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;

/**
 * 开机 / 应用更新后自启消息提醒服务。
 *
 * <p>「哪怕后台没有这个应用，也要像微信一样提醒」的前提是：手机重启、或 App 被覆盖安装后，
 * 常驻连接要能自动恢复。这里在 BOOT_COMPLETED / MY_PACKAGE_REPLACED / QUICKBOOT_POWERON
 * 时重新调度保活任务并尝试拉起 {@link NotifyService}。
 *
 * <p>前提：用户曾登录过（SharedPreferences 里存有 notify_token）。从未打开过 App 自然无从提醒
 * ——这与微信一致（未登录/被强制停止后同样收不到）。
 */
public class BootReceiver extends BroadcastReceiver {

    private static final String TAG = "BootReceiver";

    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? "" : String.valueOf(intent.getAction());
        Log.i(TAG, "onReceive: " + action);

        SharedPreferences sp = context.getSharedPreferences(NotifyService.PREFS, Context.MODE_PRIVATE);
        String token = sp.getString(NotifyService.KEY_TOKEN, "");
        if (token == null || token.isEmpty()) {
            Log.i(TAG, "no token, skip auto start");
            return;
        }

        // 保活巡检任务：先调度（若已存在会跳过），再立即尝试拉起服务
        KeepAliveJobService.schedule(context);
        NotifyService.ensureRunning(context);
    }
}
