package com.example.webappshell;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;
import android.util.LruCache;

import androidx.annotation.Nullable;
import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import okhttp3.OkHttpClient;
import okhttp3.MediaType;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;

/**
 * 前台服务：常驻连接 /ws/notify，App 退到后台（甚至被划掉）也能收到 AI 主动消息并弹系统通知。
 *
 * <p>为什么需要它：WebView 退到后台会被系统冻结，JS 收不到 WebSocket 消息；
 * 要让「TA 主动发消息」像微信一样在后台也必达，必须由原生常驻连接 + 系统通知。
 *
 * <p>微信式通知形态（v22 起）：
 * <ul>
 *   <li><b>按会话分组</b>：同一个会话的多条消息折叠进一条通知（InboxStyle 可展开），
 *       不同会话各自一条，整体再有一条汇总（group summary），下拉可见「N 条新消息」；</li>
 *   <li><b>会话头像</b>：用 AI 角色的头像作为通知大图（后端载荷带 avatar_url）；</li>
 *   <li><b>角标数字</b>：setNumber 累计未读；</li>
 *   <li><b>前台抑制</b>：App 正在前台时只走应用内横幅，不重复弹系统通知；</li>
 *   <li><b>进会话即已读</b>：网页进入该会话时通过 AndroidUI.clearNotify 清掉对应通知。</li>
 * </ul>
 *
 * <p>保活：START_STICKY + manifest stopWithTask=false（划掉任务不清服务）
 * + {@link KeepAliveJobService}（JobScheduler 定时兜底）+ {@link BootReceiver}（开机自启）。
 */
public class NotifyService extends Service {

    private static final String TAG = "NotifyService";

    /** AI 消息渠道：HIGH = 横幅 + 提示音 + 震动（微信式）。 */
    private static final String CHANNEL_ID = "solopalx_ai_msg";
    /** 前台保活渠道：MIN = 静音不打扰（系统要求前台服务必须有通知，尽量弱化）。 */
    private static final String CHANNEL_FG_ID = "solopalx_keepalive";

    /** 通知分组 key：同一分组的通知会被系统折叠到汇总通知之下。 */
    private static final String GROUP_KEY = "com.example.webappshell.AIGF_MSG_GROUP";

    private static final int FOREGROUND_ID = 1001;
    /** 汇总通知 id。 */
    private static final int SUMMARY_ID = 1900;
    /** 会话通知 id 基数：room 通知 id = ROOM_ID_BASE + roomId % 100000。 */
    private static final int ROOM_ID_BASE = 3100;
    /** 单个会话最多折叠展示的消息条数。 */
    private static final int MAX_LINES_PER_ROOM = 6;
    /** 单条通知正文最大长度（避免撑爆通知栏）。 */
    private static final int MAX_LINE_LEN = 140;

    static final String PREFS = "webapp_server";
    static final String KEY_TOKEN = "notify_token";
    /** 已提醒到的最大主动消息 id（游标）：离线补拉用它判断「哪些还没提醒过」，进程被杀也不丢。 */
    static final String KEY_LAST_PID = "last_proactive_id";

    /** 客户端缓存的头像（LRU，避免反复下载）。 */
    private static final LruCache<String, Bitmap> AVATAR_CACHE = new LruCache<>(24);

    /** 每个会话的未读消息状态。 */
    private static final class RoomState {
        String title = "TA";
        String roomName = "";
        String avatarUrl = "";
        /** 最近消息，最新在前。 */
        final ArrayDeque<String> lines = new ArrayDeque<>();
        int count = 0;
        long lastAt = 0L;
    }

    /** roomId -> 会话状态（同一进程内跨 Service 实例共享，便于 Activity 清理通知）。 */
    private static final Map<Integer, RoomState> ROOMS =
            Collections.synchronizedMap(new LinkedHashMap<Integer, RoomState>());

    private static volatile NotifyService instance;
    private static volatile boolean running = false;

    private OkHttpClient client;
    private WebSocket ws;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService avatarExecutor = Executors.newSingleThreadExecutor();
    private volatile boolean stopped = false;

    // ------------------------------------------------------------------ 静态入口

    public static boolean isRunning() {
        return running;
    }

    public static void start(Context ctx) {
        try {
            Intent i = new Intent(ctx, NotifyService.class);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) ctx.startForegroundService(i);
            else ctx.startService(i);
        } catch (Exception e) {
            // Android 12+ 后台启动前台服务受限时会抛 ForegroundServiceStartNotAllowedException：
            // 不致命，交给 KeepAliveJobService / 系统 START_STICKY 兜底复活。
            Log.w(TAG, "start fail: " + e);
        }
    }

    /** 已登录（有 token）但服务没在跑时拉起；用于开机 / JobScheduler / 冷启动兜底。 */
    public static void ensureRunning(Context ctx) {
        if (running) return;
        String t = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_TOKEN, "");
        if (t == null || t.isEmpty()) return;
        start(ctx);
    }

    public static void stop(Context ctx) {
        try {
            ctx.stopService(new Intent(ctx, NotifyService.class));
        } catch (Exception e) {
            Log.w(TAG, "stop fail: " + e);
        }
        clearAll(ctx);
    }

    /** 进入某个会话时清掉它的通知（微信式：进会话即已读）。 */
    public static void clearRoom(Context ctx, int roomId) {
        if (roomId <= 0) return;
        NotifyService s = instance;
        if (s != null) {
            s.removeRoom(roomId);
            s.postSummary();
        } else {
            cancelId(ctx, notifId(roomId));
            cancelId(ctx, SUMMARY_ID);
        }
    }

    /** 登出时清空全部通知。 */
    public static void clearAll(Context ctx) {
        NotifyService s = instance;
        List<Integer> ids;
        synchronized (ROOMS) {
            ids = new ArrayList<>(ROOMS.keySet());
        }
        synchronized (ROOMS) {
            ROOMS.clear();
        }
        if (s != null) {
            for (int id : ids) s.cancel(notifId(id));
            s.cancel(SUMMARY_ID);
        } else {
            for (int id : ids) cancelId(ctx, notifId(id));
            cancelId(ctx, SUMMARY_ID);
        }
    }

    private static int notifId(int roomId) {
        return ROOM_ID_BASE + Math.abs(roomId % 100000);
    }

    private static void cancelId(Context ctx, int id) {
        try {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.cancel(id);
        } catch (Exception ignored) {
        }
    }

    // ------------------------------------------------------------------ 生命周期

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        running = true;
        createChannels();
        client = new OkHttpClient.Builder()
                .pingInterval(20, TimeUnit.SECONDS)
                .retryOnConnectionFailure(true)
                .build();
        startForegroundSafely();
        connect();
    }

    /**
     * 拉起前台通知。前台服务类型：
     * <ul>
     *   <li>Android 14+（API 34）：用 {@code specialUse}。{@code dataSync} 在 14 上有
     *       「每天累计 6 小时」上限，到点会被系统直接停掉——正是「过一阵就收不到提醒」的根因；</li>
     *   <li>Android 10~13：用 {@code dataSync}（低版本不做强制校验，够用）。</li>
     * </ul>
     * manifest 里两种类型都已声明，这里显式指定以规避 6 小时限制。
     */
    private void startForegroundSafely() {
        Notification n = buildForegroundNotification();
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(FOREGROUND_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(FOREGROUND_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            } else {
                startForeground(FOREGROUND_ID, n);
            }
        } catch (Exception e) {
            Log.w(TAG, "startForeground typed fail, retry plain: " + e);
            try {
                startForeground(FOREGROUND_ID, n);
            } catch (Exception e2) {
                Log.w(TAG, "startForeground fail: " + e2);
            }
        }
    }

    private void createChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm == null) return;
            NotificationChannel msg = new NotificationChannel(
                    CHANNEL_ID, "AI 消息提醒", NotificationManager.IMPORTANCE_HIGH);
            msg.setDescription("AI 角色主动发来消息时提示");
            msg.enableVibration(true);
            msg.setShowBadge(true);
            msg.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
            nm.createNotificationChannel(msg);

            NotificationChannel fg = new NotificationChannel(
                    CHANNEL_FG_ID, "后台运行", NotificationManager.IMPORTANCE_MIN);
            fg.setDescription("保持连接以便随时收到 AI 消息");
            fg.setShowBadge(false);
            fg.enableVibration(false);
            nm.createNotificationChannel(fg);
        }
    }

    private String token() {
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        return sp.getString(KEY_TOKEN, "");
    }

    private Notification buildForegroundNotification() {
        Intent open = new Intent(this, MainActivity.class);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP
                | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, pendingFlags());
        return new NotificationCompat.Builder(this, CHANNEL_FG_ID)
                .setContentTitle("SoloPalX")
                .setContentText("已开启消息提醒")
                .setSmallIcon(R.drawable.ic_stat_notify)
                .setOngoing(true)
                .setSilent(true)
                .setPriority(NotificationCompat.PRIORITY_MIN)
                .setContentIntent(pi)
                .build();
    }

    private static int pendingFlags() {
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) flags |= PendingIntent.FLAG_IMMUTABLE;
        return flags;
    }

    // ------------------------------------------------------------------ WebSocket

    private void connect() {
        if (stopped) return;
        String t = token();
        if (t.isEmpty()) {
            Log.i(TAG, "no token, skip connect");
            return;
        }
        String wsUrl = AppConfig.RAW_SERVER.replaceFirst("^http", "ws") + "/ws/notify?token=" + t;
        Log.i(TAG, "connecting notify ws");
        Request req = new Request.Builder().url(wsUrl).build();
        ws = client.newWebSocket(req, new WebSocketListener() {
            @Override
            public void onOpen(WebSocket webSocket, Response response) {
                Log.i(TAG, "notify ws opened");
                // 重连成功 = 进程活着但刚才可能断了一阵：把断线期间漏掉的主动消息补成通知
                pollPending();
            }

            @Override
            public void onMessage(WebSocket webSocket, String text) {
                handleMessage(text);
            }

            @Override
            public void onClosed(WebSocket webSocket, int code, String reason) {
                Log.i(TAG, "notify ws closed code=" + code);
                // 认证失败（4001/4002）：token 失效，不再重连，等下次登录重新拉起
                if (code == 4001 || code == 4002 || code == 4003) {
                    stopped = true;
                    return;
                }
                if (!stopped) scheduleReconnect();
            }

            @Override
            public void onFailure(WebSocket webSocket, Throwable t, Response response) {
                Log.w(TAG, "notify ws failure: " + t);
                if (!stopped) scheduleReconnect();
            }
        });
    }

    private void scheduleReconnect() {
        if (stopped) return;
        handler.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (!stopped && ws == null) connect();
            }
        }, 5000);
        ws = null;
    }

    // ------------------------------------------------------------------ 消息处理

    private boolean notificationsEnabled() {
        try {
            return NotificationManagerCompat.from(this).areNotificationsEnabled();
        } catch (Exception e) {
            return true;
        }
    }

    private void handleMessage(String text) {
        try {
            JSONObject o = new JSONObject(text);
            if (!"ai_message_notify".equals(o.optString("type"))) return;

            int roomId = o.optInt("room_id", 0);
            String name = o.optString("sender_name", "");
            if (name == null || name.isEmpty()) name = "TA";
            String content = o.optString("content", "");
            if (content == null || content.isEmpty()) content = "给你发来一条新消息";
            String avatarUrl = absoluteUrl(o.optString("avatar_url", ""));
            String roomName = o.optString("room_name", "");
            // proactive_type 目前不改变展示，仅用于诊断/后续按类型开关
            String ptype = o.optString("proactive_type", "");

            // 微信式：App 正在前台可见 → 应用内横幅负责，不重复弹系统通知
            if (AppVisibility.isVisible()) {
                Log.i(TAG, "app foreground, skip system notification (" + ptype + ")");
                return;
            }
            if (!notificationsEnabled()) {
                Log.w(TAG, "notifications disabled by user, skip");
                return;
            }
            show(roomId, name, roomName, content, avatarUrl);
        } catch (Exception e) {
            Log.w(TAG, "handleMessage fail: " + e);
        }
    }

    // ------------------------------------------------------------------ 离线补拉

    private static long lastPid(Context ctx) {
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong(KEY_LAST_PID, 0L);
    }

    private static void saveLastPid(Context ctx, long id) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putLong(KEY_LAST_PID, id).apply();
    }

    /**
     * 兜底补拉：把 WS 断线 / 进程被杀期间错过的主动消息补成系统通知。
     *
     * <p>背景：主动消息的「通知」只能靠 /ws/notify 长连接实时送达；进程不在 / 断网 / doze 期间，
     * 服务端 {@code manager.push_to_user} 找不到连接，通知就丢了（消息在聊天历史里，但用户不知道）。
     * 这里按「已提醒到的最大消息 id」游标轮询 {@code GET /api/notify/pending}，把漏掉的补上。
     * 触发点：WS 重连成功（onOpen）、KeepAliveJobService 巡检（最短 15 分钟）。
     * 幂等：游标持久化在 SharedPreferences，重复拉取不会重复提醒。
     */
    private void pollPending() {
        if (stopped) return;
        final String token = getSharedPreferences(PREFS, MODE_PRIVATE).getString(KEY_TOKEN, "");
        if (token == null || token.isEmpty()) return;
        final Context ctx = getApplicationContext();
        final long after = lastPid(ctx);
        avatarExecutor.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    Request req = new Request.Builder()
                            .url(AppConfig.RAW_SERVER + "/api/notify/pending?after_id=" + after + "&limit=30")
                            .header("Authorization", "Bearer " + token)
                            .build();
                    Response resp = client.newCall(req).execute();
                    String body = resp.body() != null ? resp.body().string() : "";
                    if (resp.code() != 200) {
                        Log.w(TAG, "poll pending http " + resp.code());
                        return;
                    }
                    JSONObject root = new JSONObject(body);
                    long maxId = root.optLong("max_id", after);
                    JSONArray items = root.optJSONArray("items");
                    int n = items == null ? 0 : items.length();
                    final int[] shownCount = new int[]{0};
                    final int[] age1 = new int[]{-1};
                    final String[] errBox = new String[]{""};
                    final int[] skipRecent = new int[]{0};   // 因「刚发生(<90s)」未弹的条数
                    final boolean[] noPerm = new boolean[]{false};  // 因通知权限未开未弹
                    for (int i = 0; i < n; i++) {
                        JSONObject o = items.getJSONObject(i);
                        final int roomId = o.optInt("room_id", 0);
                        final String sender = o.optString("sender_name", "");
                        final String roomName = o.optString("room_name", "");
                        final String content = o.optString("content", "");
                        final long mid = o.optLong("id", 0L);
                        // 距现在多少秒（服务端算好）：用来判断这条是否「刚发生」
                        final int ageS = o.optInt("age_s", 9999);
                        if (i == 0) age1[0] = ageS;
                        final String title = (sender == null || sender.isEmpty()) ? "TA" : sender;
                        handler.post(new Runnable() {
                            @Override
                            public void run() {
                                // 2026-10-09 v31：**拆掉所有静默 return**。
                                // 补拉只发生在「打开 App」和「15 分钟保活巡检」两个时点；
                                // 判定条件只有一个而且可解释：**这条消息是否已超过 90 秒**。
                                // 超过 = 它到达时用户不在看（那时实时通道/App 内横幅已覆盖不到），必须弹；
                                // 90 秒内 = 大概率正看着，不打扰。
                                // （v28~v30 曾叠加「App 可见就跳过」「权限检查静默 return」，实测出现
                                //   「权限 true、渠道 HIGH、age 169、无异常，却 shown=0」的不可解释组合，
                                //   根因就是静默 return 把决策吞了 → 现在全部去掉，任何失败都进 errBox。）
                                try {
                                    if (ageS < 90) {
                                        skipRecent[0]++;
                                        return;
                                    }
                                    if (!notificationsEnabled()) {
                                        noPerm[0] = true;
                                        return;
                                    }
                                    show(roomId, title, roomName, content, "");
                                    shownCount[0]++;
                                } catch (Throwable t) {
                                    errBox[0] = t.getClass().getSimpleName() + ": " + t.getMessage();
                                }
                            }
                        });
                        // 游标照常推进：即使当时在前台没弹，也不会下次重复提醒
                        if (mid > maxId) maxId = mid;
                    }
                    if (maxId > after) {
                        saveLastPid(ctx, maxId);
                        Log.i(TAG, "poll pending: backfilled " + n + " notification(s) up to id " + maxId);
                    }
                    // 有消息却没弹出来时，把原因回传服务端（权限被拒/渠道静音/前台跳过都在客户端静默 return，
                    // 服务端日志看不到）——以后这类问题看服务端日志即可定位。
                    if (n > 0) {
                        final int nItems = n;
                        final long fAfter = after, fMax = maxId;
                        handler.postDelayed(new Runnable() {
                            @Override
                            public void run() {
                                reportDiag(token, nItems, shownCount[0], notificationsEnabled(),
                                        fAfter, fMax, age1[0], channelImportance(), errBox[0],
                                        skipRecent[0], noPerm[0]);
                            }
                        }, 1200);
                    }
                } catch (Exception e) {
                    Log.w(TAG, "poll pending fail: " + e);
                }
            }
        });
    }

    /** 当前消息渠道的重要性：IMPORTANCE_NONE(0) 表示该渠道被用户静音（权限开着也不会弹）。 */
    private int channelImportance() {
        try {
            NotificationChannel ch = NotificationManagerCompat.from(this).getNotificationChannel(CHANNEL_ID);
            return ch == null ? -1 : ch.getImportance();
        } catch (Throwable t) {
            return -2;
        }
    }

    /** 通知链路自诊断上报：服务端给了消息却没弹时，用它在服务端日志定位原因。 */
    private void reportDiag(String tk, int items, int shown, boolean enabled, long after, long maxId,
                           int age1, int chImp, String err, int skipRecent, boolean noPerm) {
        try {
            if (tk == null || tk.isEmpty()) return;
            JSONObject o = new JSONObject();
            o.put("items", items);
            o.put("shown", shown);
            o.put("notif_enabled", enabled);
            o.put("visible", AppVisibility.isVisible());
            o.put("after_id", after);
            o.put("max_id", maxId);
            o.put("age1", age1);          // 首条消息的 age_s（判断是否被 90 秒门槛跳过）
            o.put("ch_imp", chImp);       // 通知渠道 importance（0=NONE=被静音）
            o.put("err", err == null ? "" : err);  // show() 抛出的异常（如有）
            o.put("skip_recent", skipRecent);
            o.put("no_perm", noPerm);
            RequestBody rb = RequestBody.create(o.toString(), MediaType.parse("application/json"));
            Request req = new Request.Builder()
                    .url(AppConfig.RAW_SERVER + "/api/notify/diag")
                    .header("Authorization", "Bearer " + tk)
                    .post(rb)
                    .build();
            client.newCall(req).enqueue(new okhttp3.Callback() {
                @Override
                public void onFailure(okhttp3.Call call, java.io.IOException e) {
                }

                @Override
                public void onResponse(okhttp3.Call call, Response response) {
                    try {
                        response.close();
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    /** 给 KeepAliveJobService 用：服务活着 → 直接补拉；没活着 → 拉起（onOpen 里会补拉）。 */
    public static void pollNow(Context ctx) {
        NotifyService inst = instance;
        if (inst != null && !inst.stopped) {
            inst.handler.post(new Runnable() {
                @Override
                public void run() {
                    inst.pollPending();
                }
            });
        } else {
            ensureRunning(ctx);
        }
    }

    private void show(int roomId, String title, String roomName, String content, String avatarUrl) {
        final String line = oneLine(content);
        int key = roomId > 0 ? roomId : 0;

        synchronized (ROOMS) {
            RoomState st = ROOMS.get(key);
            if (st == null) {
                st = new RoomState();
                ROOMS.put(key, st);
            }
            st.title = title;
            if (roomName != null && !roomName.isEmpty()) st.roomName = roomName;
            if (avatarUrl != null && !avatarUrl.isEmpty()) st.avatarUrl = avatarUrl;
            st.lines.addFirst(line);
            while (st.lines.size() > MAX_LINES_PER_ROOM) st.lines.removeLast();
            st.count += 1;
            st.lastAt = System.currentTimeMillis();
        }

        postRoom(key, false);
        postSummary();
        preloadAvatar(avatarUrl, key);
    }

    /** 单行化 + 截断：通知栏只显示第一行，换行会把后面的内容顶掉。 */
    private static String oneLine(String s) {
        if (s == null) return "";
        String t = s.replace("\r", " ").replace("\n", " ").trim();
        if (t.length() > MAX_LINE_LEN) t = t.substring(0, MAX_LINE_LEN) + "…";
        return t;
    }

    /** 后端只给相对路径（/uploads/avatars/xxx.jpg），这里补上服务器前缀再下载。 */
    private static String absoluteUrl(String u) {
        if (u == null || u.isEmpty()) return "";
        String t = u.trim();
        if (t.startsWith("http://") || t.startsWith("https://")) return t;
        if (t.startsWith("/")) return AppConfig.RAW_SERVER + t;
        return AppConfig.RAW_SERVER + "/" + t;
    }

    private void postRoom(int roomId, boolean silent) {
        RoomState st;
        synchronized (ROOMS) {
            st = ROOMS.get(roomId);
        }
        if (st == null) return;

        NotificationCompat.InboxStyle style = new NotificationCompat.InboxStyle();
        style.setBigContentTitle(st.title);
        String last;
        int extra;
        synchronized (ROOMS) {
            for (String l : st.lines) style.addLine(l);
            last = st.lines.isEmpty() ? "" : st.lines.peekFirst();
            extra = st.count - st.lines.size();
        }
        if (extra > 0) style.setSummaryText("还有 " + extra + " 条新消息");

        NotificationCompat.Builder b = new NotificationCompat.Builder(this, CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_stat_notify)
                .setContentTitle(st.title)
                .setContentText(last)
                .setStyle(style)
                .setGroup(GROUP_KEY)
                .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
                .setNumber(st.count)
                .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setDefaults(NotificationCompat.DEFAULT_ALL)
                .setAutoCancel(true)
                .setWhen(st.lastAt)
                .setShowWhen(true)
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .setContentIntent(roomIntent(roomId));
        if (silent) {
            // 头像异步补图时静默更新，避免再响一次
            b.setOnlyAlertOnce(true);
        }
        Bitmap bmp = st.avatarUrl == null || st.avatarUrl.isEmpty()
                ? null : AVATAR_CACHE.get(st.avatarUrl);
        if (bmp != null) b.setLargeIcon(bmp);
        notify(notifId(roomId), b.build());
    }

    /** 汇总通知：多条会话/多条消息时出现「N 条新消息」，与微信的折叠表现一致。 */
    private void postSummary() {
        NotificationCompat.InboxStyle style = new NotificationCompat.InboxStyle();
        style.setBigContentTitle("SoloPalX");
        int total = 0;
        int rooms;
        synchronized (ROOMS) {
            rooms = ROOMS.size();
            if (rooms == 0) {
                cancel(SUMMARY_ID);
                return;
            }
            List<RoomState> list = new ArrayList<>(ROOMS.values());
            Collections.sort(list, new Comparator<RoomState>() {
                @Override
                public int compare(RoomState a, RoomState b) {
                    return Long.compare(b.lastAt, a.lastAt);
                }
            });
            for (RoomState st : list) {
                total += st.count;
                String last = st.lines.isEmpty() ? "" : st.lines.peekFirst();
                style.addLine(st.title + "：" + last);
            }
        }
        // 只有一条消息时不需要汇总（单独那条已经足够清楚）
        if (total <= 1) {
            cancel(SUMMARY_ID);
            return;
        }
        Notification n = new NotificationCompat.Builder(this, CHANNEL_ID)
                .setSmallIcon(R.drawable.ic_stat_notify)
                .setContentTitle("SoloPalX")
                .setContentText(total + " 条新消息")
                .setStyle(style)
                .setGroup(GROUP_KEY)
                .setGroupSummary(true)
                .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
                .setOnlyAlertOnce(true)
                .setNumber(total)
                .setCategory(NotificationCompat.CATEGORY_MESSAGE)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setAutoCancel(true)
                .setWhen(System.currentTimeMillis())
                .setContentIntent(openAppIntent())
                .build();
        notify(SUMMARY_ID, n);
    }

    private PendingIntent roomIntent(int roomId) {
        Intent open = new Intent(this, MainActivity.class);
        open.putExtra("room_id", roomId);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP
                | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(this, notifId(roomId), open, pendingFlags());
    }

    private PendingIntent openAppIntent() {
        Intent open = new Intent(this, MainActivity.class);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP
                | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(this, 1, open, pendingFlags());
    }

    private void notify(int id, Notification n) {
        try {
            NotificationManagerCompat.from(this).notify(id, n);
        } catch (Exception e) {
            Log.w(TAG, "notify fail: " + e);
        }
    }

    private void cancel(int id) {
        try {
            NotificationManagerCompat.from(this).cancel(id);
        } catch (Exception ignored) {
        }
    }

    private void removeRoom(int roomId) {
        synchronized (ROOMS) {
            ROOMS.remove(roomId);
        }
        cancel(notifId(roomId));
    }

    // ------------------------------------------------------------------ 头像

    /** 后台下载会话头像并缓存在内存，下一条通知即可用（不阻塞消息处理）。 */
    private void preloadAvatar(final String url, final int roomId) {
        if (url == null || url.isEmpty()) return;
        if (AVATAR_CACHE.get(url) != null) return;
        avatarExecutor.execute(new Runnable() {
            @Override
            public void run() {
                final Bitmap bmp = downloadBitmap(url);
                if (bmp == null) return;
                AVATAR_CACHE.put(url, bmp);
                handler.post(new Runnable() {
                    @Override
                    public void run() {
                        RoomState st;
                        synchronized (ROOMS) {
                            st = ROOMS.get(roomId);
                        }
                        // 期间可能已切会话/已读清除：只在仍是同一张图时静默补图
                        if (st != null && url.equals(st.avatarUrl)) postRoom(roomId, true);
                    }
                });
            }
        });
    }

    /** 下载头像（长边上限 256，避免大图占内存）。失败返回 null。 */
    private static Bitmap downloadBitmap(String urlStr) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setConnectTimeout(6000);
            conn.setReadTimeout(8000);
            conn.connect();
            if (conn.getResponseCode() != 200) return null;
            InputStream in = conn.getInputStream();
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = 2;
            Bitmap bmp = BitmapFactory.decodeStream(in, null, opts);
            in.close();
            if (bmp == null) return null;
            int max = 256;
            if (bmp.getWidth() > max || bmp.getHeight() > max) {
                float scale = Math.min((float) max / bmp.getWidth(), (float) max / bmp.getHeight());
                Bitmap scaled = Bitmap.createScaledBitmap(bmp,
                        Math.max(1, Math.round(bmp.getWidth() * scale)),
                        Math.max(1, Math.round(bmp.getHeight() * scale)), true);
                if (scaled != bmp) bmp.recycle();
                bmp = scaled;
            }
            return bmp;
        } catch (Exception e) {
            Log.w(TAG, "downloadBitmap fail: " + e);
            return null;
        } finally {
            if (conn != null) {
                try {
                    conn.disconnect();
                } catch (Exception ignored) {
                }
            }
        }
    }

    // ------------------------------------------------------------------ 服务回调

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (ws == null) connect();
        return START_STICKY;
    }

    /**
     * 用户从最近任务划掉 App 时系统会调此方法。微信式体验：划掉 App 也要能收到
     * AI 消息提醒——manifest 已设 stopWithTask=false（划掉任务本身不会销毁服务），
     * 这里再兜底拉起一次，并让 JobScheduler 常驻巡检，防止被 ROM 杀掉后长期不复活。
     */
    @Override
    public void onTaskRemoved(Intent rootIntent) {
        stopped = false;
        if (ws == null) connect();
        KeepAliveJobService.schedule(this);
        try {
            start(this);
        } catch (Exception e) {
            Log.w(TAG, "onTaskRemoved restart fail: " + e);
        }
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onDestroy() {
        stopped = true;
        running = false;
        instance = null;
        if (ws != null) {
            try {
                ws.close(1000, "bye");
            } catch (Exception e) { /* ignore */ }
            ws = null;
        }
        try {
            avatarExecutor.shutdownNow();
        } catch (Exception ignored) {
        }
        super.onDestroy();
    }

    @Nullable
    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
