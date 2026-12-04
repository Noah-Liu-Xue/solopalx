package com.example.webappshell;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.util.Log;

/**
 * 保活巡检：JobScheduler 定时（最短 15 分钟）检查 {@link NotifyService} 是否还在跑，
 * 不在且用户已登录就重新拉起。为什么需要它：
 *
 * <ul>
 *   <li>国产 ROM 的省电策略经常把前台服务干掉，且不再按 START_STICKY 复活；</li>
 *   <li>Android 12+ 不允许 App 在后台直接 startForegroundService（
 *       ForegroundServiceStartNotAllowedException），但 <b>JobService 回调里是允许的</b>，
 *       所以这里是「后台复活」唯一稳定的合法入口。</li>
 * </ul>
 *
 * <p>setPersisted(true) 让任务在设备重启后依然有效，配合 {@link BootReceiver} 双保险。
 */
public class KeepAliveJobService extends JobService {

    private static final String TAG = "KeepAliveJob";
    private static final int JOB_ID = 1201;
    /** JobScheduler 周期任务的最短周期是 15 分钟，再短会被系统截断。 */
    private static final long PERIOD_MS = 15 * 60 * 1000L;

    public static void schedule(Context ctx) {
        try {
            JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            if (js.getPendingJob(JOB_ID) != null) return;
            JobInfo.Builder b = new JobInfo.Builder(
                    JOB_ID, new ComponentName(ctx, KeepAliveJobService.class))
                    .setPersisted(true)
                    .setPeriodic(PERIOD_MS)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY);
            js.schedule(b.build());
            Log.i(TAG, "keepalive job scheduled");
        } catch (Exception e) {
            Log.w(TAG, "schedule fail: " + e);
        }
    }

    public static void cancel(Context ctx) {
        try {
            JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js != null) js.cancel(JOB_ID);
        } catch (Exception e) {
            Log.w(TAG, "cancel fail: " + e);
        }
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        try {
            NotifyService.ensureRunning(this);
            // 顺手补拉：WS 断线/进程被杀期间错过的主动消息（服务端按消息 id 游标返回）
            NotifyService.pollNow(this);
        } catch (Exception e) {
            Log.w(TAG, "onStartJob fail: " + e);
        }
        return false; // 同步完成，不需要再回调 onStopJob
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return true; // 被系统中断则要求重排
    }
}
