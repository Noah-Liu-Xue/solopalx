package com.example.webappshell;

import android.app.DownloadManager;
import android.content.Intent;
import android.content.ContentValues;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Insets;
import android.media.MediaRecorder;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Log;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.PermissionRequest;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.ImageView;
import android.widget.Toast;

import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.appcompat.app.AppCompatDelegate;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.content.FileProvider;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends AppCompatActivity {

    private static final String TAG = "MainActivity";

    /** 端口持久化：记住上次成功绑定的端口，下次优先复用（保证 origin 稳定、登录态不丢）。 */
    private static final String PREFS_PORT = "webapp_server";
    private static final String KEY_LAST_PORT = "last_port";

    private WebView webView;
    private LocalWebServer server;
    private WebAppUpdater updater;

    private boolean serverReady = false;
    private String pendingUrl = null;
    private boolean pageLoaded = false;
    private int serverPort = -1;
    /** 通知点击带来的目标会话 id：页面就绪后跳转到 /chat/<id>。 */
    private int pendingRoomId = 0;

    /** 网页 <input type="file"> 的回调：Android WebView 必须实现 onShowFileChooser，
     *  否则点击「发送图片/上传头像」没有任何反应（这是图片上传异常的直接根因）。 */
    private ValueCallback<Uri[]> filePathCallback;
    /** 拍照临时文件的 FileProvider Uri：拍照用 EXTRA_OUTPUT 保存全尺寸图，返回时回传该 Uri。 */
    private Uri cameraPhotoUri;
    /** 状态栏/导航栏实际高度（px），由 WindowInsets 回调更新，注入网页 CSS 变量用于内容避让。 */
    private int statusBarHeight = 0;
    private int navBarHeight = 0;
    /** 软键盘可见高度（px）：edge-to-edge 下键盘弹出不会改变 WebView 高度，
     *  必须在原生监听 IME inset 并注入 --kb-height，前端据此收缩聊天布局（微信式键盘避让）。 */
    private int kbHeight = 0;

    // ---- 原生语音录制（微信式：绕开 WebView getUserMedia 的各种兼容问题）----
    private MediaRecorder nativeRecorder;
    private File nativeRecFile;
    private long nativeRecStart;

    // ---- 原生聊天背景层 ----
    // 背景图由原生 ImageView 承载（WebView 之下、透明）：键盘弹出/布局收缩时它不参与重排，
    // 视觉上纹丝不动；WebView 内的 DOM 背景方案在 adjustResize 下必然随窗口缩放而"乱动"。
    private ImageView chatBgView;
    private String currentBgUrl = null;

    /** 释放原生录音器（stop/cancel/异常路径都要调，避免长期占用麦克风）。 */
    private void releaseNativeRecorder() {
        if (nativeRecorder != null) {
            try { nativeRecorder.reset(); } catch (Exception ignored) {}
            try { nativeRecorder.release(); } catch (Exception ignored) {}
            nativeRecorder = null;
        }
    }

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    @Override
    protected void onResume() {
        super.onResume();
        // 回到前台就补拉一次离线期间的主动消息提醒（服务没活着会先把它拉起来，
        // 其 onOpen 里同样会补拉）。放在 onResume 是为了不依赖 WS 建连时机。
        try {
            NotifyService.pollNow(this);
        } catch (Throwable ignored) {
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        // 让 AppCompat 读取 values-night 资源：系统深色时窗口/状态栏背景自动变深，
        // 否则系统深色下顶部仍是白色（与应用内容不协调）
        AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM);
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        // 微信式：让系统管理状态栏/导航栏区域（fitsSystemWindows=true）。
        // WebView 内容从状态栏下方开始、在导航栏上方结束，边距由系统保证永远正确——
        // 顶部 header 不会贴顶、底部 Tab 不会被导航键压、键盘弹出时窗口真实 resize，
        // 根治 edge-to-edge 模式下 safe-area 注入失效/键盘遮挡等一系列问题。
        WindowCompat.setDecorFitsSystemWindows(getWindow(), true);
        applySystemBars(isSystemDark());

        updater = new WebAppUpdater(this);

        report("launch", Build.MODEL + "|sdk=" + Build.VERSION.SDK_INT);

        // 提前创建 WebView：内核初始化（首次 ~数百 ms）与本地服务器启动（后台复制资源 + 绑定端口）
        // 并行进行。此前是「等服务器就绪 → 才 createWebView → loadUrl」，WebView 内核在那段等待里
        // 全程闲置；现在服务器就绪后只需 loadUrl，串行等待被并行掉，首屏更快。
        createWebView();

        startLocalServer();
        checkForUpdates();

        // 通知点击直达会话：系统通知带 room_id，页面就绪后跳转
        try {
            pendingRoomId = getIntent().getIntExtra("room_id", 0);
        } catch (Exception e) {
            pendingRoomId = 0;
        }

        // 若此前已开启消息提醒，App 冷启动时恢复前台服务（保证后台也能收提醒）
        if (!getSharedPreferences("webapp_server", MODE_PRIVATE).getString("notify_token", "").isEmpty()) {
            NotifyService.ensureRunning(this);
            // 保活巡检：冷启动也补一次调度（覆盖安装后任务会被清掉）
            KeepAliveJobService.schedule(this);
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        // 微信式：App 在前台可见时，AI 主动消息只走应用内横幅，不再弹系统通知
        AppVisibility.set(true);
        // 登录过但通知权限被关掉 → 回到前台时再提醒一次（每个进程最多一次，避免反复弹框）
        if (!getSharedPreferences("webapp_server", MODE_PRIVATE).getString("notify_token", "").isEmpty()) {
            requestNotificationPermissionOnce();
        }
    }

    @Override
    protected void onStop() {
        // 退到后台/锁屏 → 系统通知重新接管（这是「后台也能收到提醒」的开关）
        AppVisibility.set(false);
        super.onStop();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        // App 已在运行（或从后台唤起）时点击通知：直接跳转，不重启页面
        int rid = 0;
        try {
            rid = intent.getIntExtra("room_id", 0);
        } catch (Exception ignored) {
        }
        if (rid > 0) {
            if (webView != null && pageLoaded) deliverRoom(rid);
            else pendingRoomId = rid;
        }
    }

    /**
     * 让网页跳到指定会话：调用前端暴露的 window.__openRoom(roomId)。
     * 页面刚加载时 Vue 可能还没挂载，这里重试几次（幂等：跳同一路由无副作用）。
     */
    private void deliverRoom(final int rid) {
        if (webView == null || rid <= 0) return;
        final String js = "(function(){try{if(window.__openRoom){window.__openRoom(" + rid
                + ");return 'ok';}return 'no_fn';}catch(e){return 'err';}})()";
        for (long delay : new long[]{0L, 700L, 1800L}) {
            mainHandler.postDelayed(new Runnable() {
                @Override
                public void run() {
                    if (webView == null) return;
                    try {
                        webView.evaluateJavascript(js, null);
                    } catch (Exception e) {
                        Log.w(TAG, "deliverRoom fail: " + e);
                    }
                }
            }, delay);
        }
    }

    /**
     * 把运行状态上报到服务器（走 nginx 访问日志，无后端改动）。
     * 服务器 nginx 对 /__appdiag__ 单独开 access_log，用于远程定位黑屏。
     */
    private void report(final String stage, final String detail) {
        executor.execute(new Runnable() {
            @Override
            public void run() {
                HttpURLConnection c = null;
                try {
                    String q = "stage=" + URLEncoder.encode(stage, "UTF-8")
                            + "&ver=" + BuildConfig.VERSION_CODE
                            + "&tag=" + URLEncoder.encode(AppConfig.BUILD_TAG, "UTF-8")
                            + "&model=" + URLEncoder.encode(Build.MODEL, "UTF-8")
                            + "&sdk=" + Build.VERSION.SDK_INT
                            + "&port=" + serverPort
                            + "&d=" + URLEncoder.encode(detail == null ? "" : detail, "UTF-8");
                    URL u = new URL("http://YOUR_SERVER_IP/__appdiag__?" + q);
                    c = (HttpURLConnection) u.openConnection();
                    c.setConnectTimeout(4000);
                    c.setReadTimeout(4000);
                    c.setRequestMethod("GET");
                    c.getResponseCode();
                } catch (Exception e) {
                    Log.w(TAG, "report fail: " + e);
                } finally {
                    if (c != null) c.disconnect();
                }
            }
        });
    }

    // ------------------------------------------------------------------ WebView（系统内核）

    private void createWebView() {
        webView = findViewById(R.id.webview);
        chatBgView = findViewById(R.id.chatBg);
        // WebView 透明底：聊天页的背景由下方原生 ImageView 承载，网页侧各层也保持透明
        try { webView.setBackgroundColor(Color.TRANSPARENT); } catch (Exception ignored) {}
        configureWebView(webView);
        // 网页 → 原生：同步当前主题，使状态栏颜色/图标跟随「App 内」主题
        // （原生 values-night 只跟随系统；用户手动选深色时需网页显式告知）
        webView.addJavascriptInterface(new ThemeBridge(), "AndroidUI");
        // 打开 WebView 远程调试，方便排查页面问题
        WebView.setWebContentsDebuggingEnabled(true);
        Log.i(TAG, "UA=" + webView.getSettings().getUserAgentString());
    }

    /** 网页调用 window.AndroidUI.* 与原生交互。 */
    private class ThemeBridge {
        @JavascriptInterface
        public void setDark(final boolean dark) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    applySystemBars(dark);
                }
            });
        }

        /** 登录后由网页调用：保存 token 并拉起前台服务，保证退后台也能收提醒。 */
        @JavascriptInterface
        public void startNotify(final String token) {
            if (token == null || token.isEmpty()) return;
            getSharedPreferences("webapp_server", MODE_PRIVATE)
                    .edit().putString("notify_token", token).apply();
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    askedNotificationPermission = true;
                    requestNotificationPermissionIfNeeded();
                    NotifyService.start(MainActivity.this);
                    // 保活巡检：被 ROM 杀掉后由 JobScheduler 定时复活
                    KeepAliveJobService.schedule(MainActivity.this);
                }
            });
        }

        /** 登出时由网页调用：停止前台服务并清除 token。 */
        @JavascriptInterface
        public void stopNotify() {
            getSharedPreferences("webapp_server", MODE_PRIVATE)
                    .edit().remove("notify_token").apply();
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    NotifyService.stop(MainActivity.this);
                    KeepAliveJobService.cancel(MainActivity.this);
                }
            });
        }

        /** 进入某个会话时由网页调用：微信式「进会话即已读」，清掉该会话的通知。 */
        @JavascriptInterface
        public void clearNotify(final int roomId) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    NotifyService.clearRoom(MainActivity.this, roomId);
                }
            });
        }

        /** 清空所有 AI 消息通知（例如进入消息列表页 / 一键已读）。 */
        @JavascriptInterface
        public void clearAllNotify() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    NotifyService.clearAll(MainActivity.this);
                }
            });
        }

        /**
         * 语音消息预授权：网页在 getUserMedia 之前先调此方法申请 RECORD_AUDIO 运行时权限。
         * 已授权 → 立即回调 callbackId(true)；未授权 → 弹系统权限框，结果回调 callbackId(granted)。
         * 授权完成后再 getUserMedia，WebView onPermissionRequest 到来时权限必已 granted → 直接放行，
         * 根治「授权后仍提示无权限」的时序问题（WebView 权限请求超时被取消后 grant 无效）。
         */
        @JavascriptInterface
        public void requestMicPermission(final String callbackId) {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (callbackId == null || callbackId.isEmpty()) return;
                    if (checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED) {
                        try { webView.evaluateJavascript("try{" + callbackId + "(true)}catch(e){}", null); } catch (Exception ignored) {}
                        return;
                    }
                    pendingMicPermCallback = callbackId;
                    micPermLauncher.launch("android.permission.RECORD_AUDIO");
                }
            });
        }

        /**
         * 「导出我的数据」：网页调用此方法把 JSON 文本保存到系统「下载」目录。
         * 返回用户可读的保存位置（如 "下载/xxx.json" 或绝对路径）；失败返回 "ERROR: ..."。
         * Android 10+ 用 MediaStore.Downloads（无需存储权限），更早版本写到应用外部下载目录。
         */
        @JavascriptInterface
        public String saveTextFile(final String filename, final String content) {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.MediaColumns.DISPLAY_NAME, filename);
                    values.put(MediaStore.MediaColumns.MIME_TYPE, "application/json");
                    values.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
                    Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                    if (uri == null) return "ERROR: 无法创建下载文件";
                    java.io.OutputStream os = getContentResolver().openOutputStream(uri);
                    if (os == null) return "ERROR: 无法打开输出流";
                    os.write(content.getBytes("UTF-8"));
                    os.flush();
                    os.close();
                    return "下载/" + filename;
                } else {
                    File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
                    if (dir == null) dir = getFilesDir();
                    if (!dir.exists()) dir.mkdirs();
                    File f = new File(dir, filename);
                    FileOutputStream fos = new FileOutputStream(f);
                    fos.write(content.getBytes("UTF-8"));
                    fos.flush();
                    fos.close();
                    return f.getAbsolutePath();
                }
            } catch (Exception e) {
                Log.w(TAG, "saveTextFile fail: " + e);
                return "ERROR: " + e.getMessage();
            }
        }

        /** 设置页「检查版本更新」：手动触发一次更新检查，并弹出结果提示。 */
        @JavascriptInterface
        public void checkUpdate() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    manualCheckForUpdate();
                }
            });
        }

        /** 原生录音（微信式）：「按住说话」按下时调用，绕开 WebView getUserMedia 的兼容问题。
         *  返回 true=已开始录音；false=失败（未授权/被占用等），前端回退 WebView 录音。 */
        @JavascriptInterface
        public boolean startNativeRecord() {
            if (checkSelfPermission("android.permission.RECORD_AUDIO") != PackageManager.PERMISSION_GRANTED) return false;
            try {
                releaseNativeRecorder();
                nativeRecFile = new File(getCacheDir(), "voice_" + System.currentTimeMillis() + ".m4a");
                nativeRecorder = new MediaRecorder();
                nativeRecorder.setAudioSource(MediaRecorder.AudioSource.MIC);
                nativeRecorder.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4);
                nativeRecorder.setAudioEncoder(MediaRecorder.AudioEncoder.AAC);
                nativeRecorder.setAudioEncodingBitRate(96000);
                nativeRecorder.setAudioSamplingRate(44100);
                nativeRecorder.setOutputFile(nativeRecFile.getAbsolutePath());
                nativeRecorder.prepare();
                nativeRecorder.start();
                nativeRecStart = System.currentTimeMillis();
                return true;
            } catch (Exception e) {
                Log.w(TAG, "startNativeRecord fail: " + e);
                releaseNativeRecorder();
                return false;
            }
        }

        /** 原生录音：松开时调用，结束并返回 {"ok":true,"url":...,"durationMs":n}；失败/过短(<300ms)返回 {"ok":false}。 */
        @JavascriptInterface
        public String stopNativeRecord() {
            long dur = System.currentTimeMillis() - nativeRecStart;
            File f = nativeRecFile;
            try {
                if (nativeRecorder != null) {
                    try { nativeRecorder.stop(); } catch (Exception e) { Log.w(TAG, "rec stop: " + e); }
                }
            } finally {
                releaseNativeRecorder();
            }
            if (f != null && f.exists() && f.length() > 0 && dur >= 300) {
                LocalWebServer.setLatestRecording(f);
                return "{\"ok\":true,\"url\":\"/__native_recording__\",\"durationMs\":" + dur + "}";
            }
            if (f != null) { try { f.delete(); } catch (Exception ignored) {} }
            return "{\"ok\":false}";
        }

        /** 原生录音：上滑取消时调用，丢弃本次录音文件。 */
        @JavascriptInterface
        public void cancelNativeRecord() {
            releaseNativeRecorder();
            if (nativeRecFile != null) {
                try { nativeRecFile.delete(); } catch (Exception ignored) {}
                nativeRecFile = null;
            }
        }

        /**
         * 设置聊天背景（微信式：背景由原生承载，键盘弹出时纹丝不动）。
         * 网页进入有背景的聊天页时调用；传空串等同于 clearChatBackground。
         */
        @JavascriptInterface
        public void setChatBackground(final String url) {
            if (url == null || url.isEmpty()) { clearChatBackground(); return; }
            if (url.equals(currentBgUrl) && chatBgView != null && chatBgView.getVisibility() == View.VISIBLE) return;
            currentBgUrl = url;
            // 固定为「物理屏幕尺寸」：adjustResize 下键盘弹出会让窗口变矮，若 ImageView match_parent
            // 会跟着变矮、centerCrop 重新裁剪 → 观感就是「弹键盘时背景图乱动」。
            // 固定成屏幕物理像素后，窗口 resize 不再影响背景层尺寸，背景纹丝不动。
            final android.util.DisplayMetrics dm = getResources().getDisplayMetrics();
            final int w = dm.widthPixels, h = dm.heightPixels;
            mainHandler.post(new Runnable() {
                @Override
                public void run() {
                    if (chatBgView != null) {
                        chatBgView.setLayoutParams(new android.widget.FrameLayout.LayoutParams(w, h));
                    }
                }
            });
            // 独立线程下载解码，避免占用诊断上报/录音等既有单线程执行器
            new Thread(new Runnable() {
                @Override
                public void run() {
                    final Bitmap bmp = downloadBitmap(url);
                    if (bmp == null) return;
                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            // 期间可能已切房间/清了背景：只在仍是同一张图时上屏
                            if (chatBgView != null && url.equals(currentBgUrl)) {
                                chatBgView.setImageBitmap(bmp);
                                chatBgView.setVisibility(View.VISIBLE);
                            }
                        }
                    });
                }
            }).start();
        }

        /** 清除聊天背景（离开聊天页 / 该房间无背景时调用）。 */
        @JavascriptInterface
        public void clearChatBackground() {
            currentBgUrl = null;
            mainHandler.post(new Runnable() {
                @Override
                public void run() {
                    if (chatBgView != null) {
                        chatBgView.setImageDrawable(null);
                        chatBgView.setVisibility(View.GONE);
                    }
                }
            });
        }
    }

    /** 下载并降采样解码背景图（长边上限 2160，避免大图 OOM）。失败返回 null。 */
    private Bitmap downloadBitmap(String urlStr) {
        HttpURLConnection conn = null;
        try {
            URL u = new URL(urlStr);
            // 第一次：只测尺寸（不分配像素内存）
            conn = (HttpURLConnection) u.openConnection();
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(12000);
            conn.connect();
            if (conn.getResponseCode() != 200) return null;
            BitmapFactory.Options probe = new BitmapFactory.Options();
            probe.inJustDecodeBounds = true;
            InputStream s1 = conn.getInputStream();
            BitmapFactory.decodeStream(s1, null, probe);
            s1.close();
            conn.disconnect();

            // 第二次：按采样比正式解码
            int sample = 1;
            int maxSide = 2160;
            while (probe.outWidth / sample > maxSide || probe.outHeight / sample > maxSide) {
                sample *= 2;
            }
            conn = (HttpURLConnection) u.openConnection();
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(12000);
            conn.connect();
            if (conn.getResponseCode() != 200) return null;
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = sample;
            InputStream s2 = conn.getInputStream();
            Bitmap bmp = BitmapFactory.decodeStream(s2, null, opts);
            s2.close();
            return bmp;
        } catch (Exception e) {
            Log.w(TAG, "downloadBitmap fail: " + e);
            return null;
        } finally {
            if (conn != null) {
                try { conn.disconnect(); } catch (Exception ignored) {}
            }
        }
    }

    /** Android 13+ 需要运行时申请通知权限，否则系统通知不显示。 */
    private void requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1001);
            }
        }
    }

    /** 每次进程生命周期内最多主动请求一次通知权限，避免被拒后每次回前台都弹框骚扰。 */
    private boolean askedNotificationPermission = false;

    private void requestNotificationPermissionOnce() {
        if (askedNotificationPermission) return;
        askedNotificationPermission = true;
        requestNotificationPermissionIfNeeded();
    }

    /** 微信式：状态栏/导航栏用与页面一致的背景色（浅色/深色主题），图标明暗随之适配。
     *  fitsSystemWindows 后系统栏由系统管理并显示此背景，不再是透明叠加（图标始终清晰可见）。 */
    private void applySystemBars(boolean dark) {
        // 与前端 --color-bg 对齐：浅色 #f0f0f0 / 深色 #17171b
        int color = dark ? 0xFF17171B : 0xFFF0F0F0;
        try {
            getWindow().setStatusBarColor(color);
            getWindow().setNavigationBarColor(color);
            // 窗口背景也用页面底色：WebView 首帧渲染前/内容未铺满时不会露出白底或黑底，
            // 消除「启动瞬间闪一下、页面像跳了一下」的观感。
            getWindow().setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(color));
        } catch (Exception e) {
            Log.w(TAG, "setSystemBars color fail: " + e);
        }
        try {
            WindowInsetsControllerCompat c = WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
            if (c != null) {
                c.setAppearanceLightStatusBars(!dark);
                c.setAppearanceLightNavigationBars(!dark);
            }
        } catch (Exception e) {
            Log.w(TAG, "setSystemBars appearance fail: " + e);
        }
    }

    /** 微信式系统管理边距（fitsSystemWindows=true）：状态栏/导航栏由系统留边，
     *  前端无需再用 --safe-top/--safe-bottom/--kb-height 避让，一律注入 0（否则会与系统留边叠加成双重空白）。
     *  若将来切回 edge-to-edge 沉浸模式，把 EDGE_TO_EDGE 改为 true 即恢复真实注入与键盘高度注入。 */
    private static final boolean EDGE_TO_EDGE = false;

    private void injectSafeArea() {
        if (webView == null) return;
        // 资源 id 兜底：edge-to-edge 模式下个别机型 insets 拿不到系统栏高度时用资源维度补齐
        if (statusBarHeight <= 0) statusBarHeight = dimenPx("status_bar_height");
        if (navBarHeight <= 0) navBarHeight = dimenPx("navigation_bar_height");
        float density = webView.getResources().getDisplayMetrics().density;
        if (density <= 0f) density = 1f;
        int cssTop = EDGE_TO_EDGE ? Math.round(statusBarHeight / density) : 0;
        int cssBottom = EDGE_TO_EDGE ? Math.round(navBarHeight / density) : 0;
        int cssKb = EDGE_TO_EDGE ? Math.round(kbHeight / density) : 0;
        final String js = "(function(){var s=document.documentElement.style;" +
                "s.setProperty('--safe-top','" + cssTop + "px');" +
                "s.setProperty('--safe-bottom','" + cssBottom + "px');" +
                "s.setProperty('--kb-height','" + cssKb + "px');" +
                "if(window.__chatScrollBottom){try{window.__chatScrollBottom()}catch(e){}}" +
                "})()";
        try {
            webView.evaluateJavascript(js, null);
        } catch (Exception e) {
            Log.w(TAG, "injectSafeArea fail: " + e);
        }
    }

    /** 通过系统资源维度名取系统栏高度（px）：insets 回调拿不到时的可靠兜底。 */
    private int dimenPx(String name) {
        try {
            int id = getResources().getIdentifier(name, "dimen", "android");
            return id > 0 ? getResources().getDimensionPixelSize(id) : 0;
        } catch (Exception e) {
            return 0;
        }
    }

    private void configureWebView(WebView wv) {
        WebSettings s = wv.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        // 禁止本地文件访问，只允许通过本地 HTTP 服务器访问资源
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportZoom(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);

        // 关闭系统「默认焦点高亮」：Android WebView 点击/聚焦元素时，系统会额外绘制一层
        // 蓝色高亮块（独立于网页 CSS 的 -webkit-tap-highlight-color，CSS 管不到它）。
        // 只在原生层关闭，网页的点按反馈由各元素的 :active 态自行提供。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            wv.setDefaultFocusHighlightEnabled(false);
        }

        // 真正的全屏（edge-to-edge）：让 WebView 内容延伸到状态栏/导航栏后面，而不是被系统栏挤下来。
        // 返回原 insets（不消费）→ 网页视口覆盖整个屏幕；状态栏透明，网页渐变背景自然延伸到状态栏。
        // 同时读取真实系统栏高度注入网页 CSS 变量 --safe-top / --safe-bottom，供前端避让内容。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            wv.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
                @Override
                public WindowInsets onApplyWindowInsets(View v, WindowInsets insets) {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        // systemBars 兜底：个别机型 statusBars()/navigationBars() 单独取不到值，
                        // systemBars() 是二者并集，取 max 保证状态栏/导航栏高度不为 0。
                        Insets sys = insets.getInsets(WindowInsets.Type.systemBars());
                        Insets nav = insets.getInsets(WindowInsets.Type.navigationBars());
                        statusBarHeight = Math.max(sys.top, nav.top);
                        navBarHeight = Math.max(sys.bottom, nav.bottom);
                        // 键盘（IME）：edge-to-edge 下键盘弹出不改变 WebView 高度（键盘直接盖在页面上），
                        // 必须把 IME 高度注入 --kb-height，前端据此把聊天布局收缩到键盘上方。
                        // IME inset 的下边距包含导航栏高度，需扣除，只留「键盘本身」的高度。
                        Insets ime = insets.getInsets(WindowInsets.Type.ime());
                        boolean imeVisible = insets.isVisible(WindowInsets.Type.ime());
                        kbHeight = (imeVisible && ime.bottom > navBarHeight) ? (ime.bottom - navBarHeight) : 0;
                    } else {
                        statusBarHeight = insets.getSystemWindowInsetTop();
                        navBarHeight = insets.getSystemWindowInsetBottom();
                        // Android 10 及以下：adjustResize 会真实 resize 窗口，100dvh 随键盘收缩，
                        // 前端靠 100dvh 自适应即可，无需注入键盘高度。
                        kbHeight = 0;
                    }
                    injectSafeArea();
                    return insets;
                }
            });
        }

        wv.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl() == null ? "" : request.getUrl().toString();
                if (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost")) {
                    // 本地资源留在 WebView 内加载
                    return false;
                }
                // 外部链接交给系统浏览器
                openExternal(url);
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request.isForMainFrame()) {
                    String u = request.getUrl() == null ? "" : request.getUrl().toString();
                    String d = error.getDescription() == null ? "" : error.getDescription().toString();
                    Log.e(TAG, "WebView error: " + u + " -> " + error.getErrorCode() + " " + d);
                    report("weberror", error.getErrorCode() + " " + d + " " + u);
                }
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                pageLoaded = true;
                Log.i(TAG, "Page finished: " + url);
                report("pagefinish", url);
                // 页面就绪后注入状态栏/导航栏高度（若此前 insets 回调在页面加载前未生效）
                injectSafeArea();
                // 由通知点击进入：页面就绪后跳到对应会话
                if (pendingRoomId > 0) {
                    int rid = pendingRoomId;
                    pendingRoomId = 0;
                    deliverRoom(rid);
                }
            }
        });
        wv.setWebChromeClient(new WebChromeClient() {
            // 图片/头像/背景上传：网页 <input type="file"> 必须在此回调打开系统文件选择器，
            // 否则点击无反应。返回的 Uri 通过 filePathCallback 回传给网页。
            @Override
            public boolean onShowFileChooser(WebView webView, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;

                // 图片输入：提供「拍照 / 相册」二选一；拍照需相机权限，无权限先申请。
                if (isImageInput(params.getAcceptTypes())) {
                    if (checkSelfPermission("android.permission.CAMERA") == PackageManager.PERMISSION_GRANTED) {
                        openImageChooser(true);
                    } else {
                        cameraPermLauncher.launch("android.permission.CAMERA");
                    }
                } else {
                    // 非图片：走默认文件选择器
                    try {
                        Intent intent = params.createIntent();
                        intent.addCategory(Intent.CATEGORY_OPENABLE);
                        filePickerLauncher.launch(intent);
                    } catch (Exception e) {
                        if (filePathCallback != null) {
                            filePathCallback.onReceiveValue(null);
                            filePathCallback = null;
                        }
                    }
                }
                return true;
            }

            // 语音消息：网页 getUserMedia 录音时，WebView 默认拒绝，必须在此授予麦克风权限。
            // 已授权直接放行；未授权先保存请求 → 申请运行时权限 → 回调里再 grant（或 deny）。
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                try {
                    boolean needAudio = false;
                    for (String r : request.getResources()) {
                        if (r != null && r.contains("AUDIO")) needAudio = true;
                    }
                    if (!needAudio) { request.deny(); return; }
                    if (checkSelfPermission("android.permission.RECORD_AUDIO") == PackageManager.PERMISSION_GRANTED) {
                        request.grant(request.getResources());
                    } else {
                        pendingMicRequest = request;
                        micPermLauncher.launch("android.permission.RECORD_AUDIO");
                    }
                } catch (Exception e) {
                    Log.w(TAG, "onPermissionRequest fail: " + e);
                    try { request.deny(); } catch (Exception ignored) {}
                }
            }
        });
    }

    /** 判断 accept 类型是否包含图片（决定是否提供拍照选项）。 */
    private boolean isImageInput(String[] acceptTypes) {
        if (acceptTypes == null) return false;
        for (String a : acceptTypes) {
            if (a != null && a.startsWith("image/")) return true;
        }
        return false;
    }

    /** 待授权的 WebView 麦克风权限请求（录音 getUserMedia 用）：申请运行时权限后回调 grant/deny。 */
    private PermissionRequest pendingMicRequest = null;

    /** 前端预授权回调 id（requestMicPermission 挂起）：授权结果出来后回调网页。 */
    private String pendingMicPermCallback = null;

    /** 麦克风运行时权限申请结果 → 授权后放行此前挂起的 WebView PermissionRequest，并回调网页预授权结果。 */
    private final ActivityResultLauncher<String> micPermLauncher =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> {
                if (pendingMicRequest != null) {
                    try {
                        if (granted) pendingMicRequest.grant(pendingMicRequest.getResources());
                        else pendingMicRequest.deny();
                    } catch (Exception e) {
                        Log.w(TAG, "mic grant fail: " + e);
                    }
                    pendingMicRequest = null;
                }
                final String cb = pendingMicPermCallback;
                pendingMicPermCallback = null;
                if (cb != null && webView != null) {
                    try {
                        webView.evaluateJavascript("try{" + cb + "(" + granted + ")}catch(e){}", null);
                    } catch (Exception e) {
                        Log.w(TAG, "mic perm callback fail: " + e);
                    }
                }
            });

    /** 相机运行时权限申请结果 → 打开图片选择器（含/不含拍照入口）。 */
    private final ActivityResultLauncher<String> cameraPermLauncher =
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> {
                // 权限回调发生在 ActivityResult 分发期（Activity 尚未 RESUMED），
                // 立即 launch 文件选择器会因时序失败 →「点击没反应」。延迟到主线程下一帧再打开。
                mainHandler.post(() -> openImageChooser(granted));
            });

    /** 打开图片选择器：withCamera 为 true 时附带「拍照」入口（ACTION_IMAGE_CAPTURE + FileProvider）。 */
    private void openImageChooser(boolean withCamera) {
        Intent contentSelection = new Intent(Intent.ACTION_GET_CONTENT);
        contentSelection.addCategory(Intent.CATEGORY_OPENABLE);
        contentSelection.setType("image/*");

        Intent chooser = Intent.createChooser(contentSelection, "选择图片");
        if (withCamera) {
            Intent takePicture = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            try {
                cameraPhotoUri = createCameraPhotoUri();
                takePicture.putExtra(MediaStore.EXTRA_OUTPUT, cameraPhotoUri);
                takePicture.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                if (takePicture.resolveActivity(getPackageManager()) != null) {
                    chooser.putExtra(Intent.EXTRA_INITIAL_INTENTS, new Intent[]{takePicture});
                }
            } catch (Exception e) {
                cameraPhotoUri = null;
                Log.w(TAG, "create camera uri fail: " + e);
            }
        }
        try {
            filePickerLauncher.launch(chooser);
        } catch (Exception e) {
            Log.w(TAG, "open image chooser fail: " + e);
            if (filePathCallback != null) {
                filePathCallback.onReceiveValue(null);
                filePathCallback = null;
            }
        }
    }

    /** 创建拍照临时文件的 FileProvider Uri（存缓存目录 camera/，拍照后由上传流程读取）。 */
    private Uri createCameraPhotoUri() throws IOException {
        File dir = new File(getCacheDir(), "camera");
        if (!dir.exists() && !dir.mkdirs()) {
            throw new IOException("mkdir camera dir fail");
        }
        File file = new File(dir, "IMG_" + System.currentTimeMillis() + ".jpg");
        return FileProvider.getUriForFile(this, getPackageName() + ".fileprovider", file);
    }

    /** 系统文件选择器/相机结果 → 回传网页（file input）。 */
    private final ActivityResultLauncher<Intent> filePickerLauncher =
            registerForActivityResult(new ActivityResultContracts.StartActivityForResult(), result -> {
                Uri[] uris = null;
                if (result.getResultCode() == RESULT_OK) {
                    if (cameraPhotoUri != null && result.getData() == null) {
                        // 拍照返回：照片已写入 cameraPhotoUri（EXTRA_OUTPUT），result 无 data
                        uris = new Uri[]{cameraPhotoUri};
                    } else if (result.getData() != null) {
                        Uri uri = result.getData().getData();
                        if (uri != null) {
                            uris = new Uri[]{uri};
                        }
                    }
                }
                cameraPhotoUri = null;
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(uris);
                    filePathCallback = null;
                }
            });

    private void openExternal(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception e) {
            Toast.makeText(this, "无法打开链接", Toast.LENGTH_SHORT).show();
        }
    }

    // ------------------------------------------------------------------ 启动协调

    private void tryLoad() {
        if (!serverReady || pendingUrl == null) return;
        if (webView == null) createWebView();
        webView.loadUrl(pendingUrl);
    }

    // ------------------------------------------------------------------ 本地服务器

    private void startLocalServer() {
        executor.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    File webRoot = new File(getFilesDir(), AppConfig.WEBAPP_DIR_NAME);
                    ensureWebAppCopied(webRoot);

                    int port = bindServer(webRoot);
                    serverPort = port;
                    // 把系统深浅色状态一并告诉网页（?sd=1/0）：Android WebView 的
                    // prefers-color-scheme 在部分机型/非 DayNight 主题下不跟随系统，
                    // 由原生显式传递才能保证「跟随系统」准确生效。
                    final String url = String.format(AppConfig.LOCAL_URL_FORMAT, port)
                            + (isSystemDark() ? "?sd=1" : "?sd=0");
                    Log.i(TAG, "Local server started: " + url);
                    report("server", "port=" + port);

                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            pendingUrl = url;
                            serverReady = true;
                            tryLoad();
                        }
                    });
                } catch (final Exception e) {
                    Log.e(TAG, "Failed to start local server", e);
                    report("server_fail", String.valueOf(e.getMessage()));
                    mainHandler.post(new Runnable() {
                        @Override
                        public void run() {
                            Toast.makeText(MainActivity.this, "本地服务启动失败", Toast.LENGTH_LONG).show();
                        }
                    });
                }
            }
        });
    }

    /**
     * 绑定本地服务器端口，策略：上次成功端口 -> 8080 -> 随机端口。
     * 保证：①origin(端口) 尽量稳定，登录态(localStorage) 不丢；②端口被占绝不黑屏。
     */
    private int bindServer(File webRoot) throws IOException {
        SharedPreferences sp = getSharedPreferences(PREFS_PORT, MODE_PRIVATE);
        int saved = sp.getInt(KEY_LAST_PORT, AppConfig.PREFERRED_PORT);

        int[] candidates;
        if (saved == AppConfig.PREFERRED_PORT) {
            candidates = new int[]{AppConfig.PREFERRED_PORT, 0};
        } else {
            candidates = new int[]{saved, AppConfig.PREFERRED_PORT, 0};
        }

        IOException lastErr = null;
        for (int p : candidates) {
            try {
                LocalWebServer s = new LocalWebServer(webRoot, p);
                s.start();
                server = s;
                int actual = s.getListeningPort();
                // 记住本次成功端口，下次优先复用
                sp.edit().putInt(KEY_LAST_PORT, actual).apply();
                return actual;
            } catch (IOException e) {
                lastErr = e;
                Log.w(TAG, "bind port " + p + " failed: " + e.getMessage());
            }
        }
        throw lastErr != null ? lastErr : new IOException("no port available");
    }

    /**
     * 首次启动把 assets/webapp 复制到 filesDir/webapp；
     * APK 升级（versionCode 变化）时清空重拷，避免旧 App 一直跑旧前端。
     *
     * 注意：marker 放在 filesDir 根（webapp 目录【外】），而不是 webapp 目录内——
     * 否则热更新 atomicSwap 整目录替换 webapp 时会把 marker 一并删掉，
     * 导致下次启动误判「未拷贝」而重拷内置资源，覆盖掉热更新内容。
     */
    private void ensureWebAppCopied(File webRoot) throws IOException {
        File marker = new File(webRoot.getParentFile(), ".app_version");
        String current = String.valueOf(BuildConfig.VERSION_CODE);
        if (webRoot.isDirectory() && new File(webRoot, "index.html").isFile()
                && marker.isFile() && current.equals(readText(marker).trim())) {
            return;
        }
        if (webRoot.exists()) {
            deleteRecursively(webRoot);
        }
        copyAssetDir(AppConfig.ASSET_WEBAPP_DIR, webRoot);
        writeText(marker, current);
    }

    private static String readText(File f) throws IOException {
        java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(f));
        try {
            return r.readLine();
        } finally {
            r.close();
        }
    }

    private static void writeText(File f, String s) throws IOException {
        FileOutputStream out = new FileOutputStream(f);
        try {
            out.write(s.getBytes("UTF-8"));
        } finally {
            out.close();
        }
    }

    private static void deleteRecursively(File f) {
        if (f.isDirectory()) {
            File[] children = f.listFiles();
            if (children != null) {
                for (File c : children) {
                    deleteRecursively(c);
                }
            }
        }
        //noinspection ResultOfMethodCallIgnored
        f.delete();
    }

    private void copyAssetDir(String assetPath, File dest) throws IOException {
        String[] list = getAssets().list(assetPath);
        if (list != null && list.length > 0) {
            // 是目录
            if (!dest.exists() && !dest.mkdirs()) {
                throw new IOException("Cannot create dir: " + dest);
            }
            for (String child : list) {
                copyAssetDir(assetPath + "/" + child, new File(dest, child));
            }
        } else {
            // 是文件（或空目录）
            copyAssetFile(assetPath, dest);
        }
    }

    private void copyAssetFile(String assetPath, File dest) throws IOException {
        File parent = dest.getParentFile();
        if (parent != null && !parent.exists()) {
            parent.mkdirs();
        }
        try (InputStream in = getAssets().open(assetPath);
             FileOutputStream out = new FileOutputStream(dest)) {
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
            }
        }
    }

    // ------------------------------------------------------------------ 热更新

    private void checkForUpdates() {
        updater.check(new WebAppUpdater.Callback() {
            @Override
            public void onUpdateReady(int newVersion) {
                Log.i(TAG, "Web app updated to version " + newVersion);
                // 内部热更新：资源已原子替换，若页面已加载则自动刷新立即生效，无需重启 App
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        if (webView != null && pageLoaded) {
                            report("hotreload", "v" + newVersion);
                            // 先清 HTTP 缓存再 reload：否则 WebView 可能仍用缓存的旧 index.html，
                            // 旧 JS 去加载已被原子替换删除的旧 hash 资源 -> 404「Unable to preload CSS」
                            webView.clearCache(true);
                            webView.reload();
                        }
                        Toast.makeText(MainActivity.this, "内容已更新", Toast.LENGTH_SHORT).show();
                    }
                });
            }

            @Override
            public void onNoUpdate() {
                Log.i(TAG, "No update available");
            }

            @Override
            public void onError(String message) {
                Log.w(TAG, "Update error: " + message);
            }

            @Override
            public void onAppUpdateRequired(int requiredVersion) {
                Log.i(TAG, "App update required, min version " + requiredVersion);
                // 节流：同一（或更低）版本已提醒过就不再打扰，避免每次启动都弹窗
                SharedPreferences sp = getSharedPreferences("webapp_updater", MODE_PRIVATE);
                if (sp.getInt("reminded_required_version", 0) >= requiredVersion) {
                    return;
                }
                sp.edit().putInt("reminded_required_version", requiredVersion).apply();
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        showAppUpdateDialog();
                    }
                });
            }
        });
    }

    /** 热更新不够（需升级 App）时弹窗，引导用户下载最新 APK。 */
    private void showAppUpdateDialog() {
        try {
            new androidx.appcompat.app.AlertDialog.Builder(this)
                    .setTitle("发现新版本")
                    .setMessage("当前版本过低，部分新内容无法使用。是否下载最新版 App？")
                    .setPositiveButton("立即下载", (dialog, which) -> downloadApk())
                    .setNegativeButton("稍后再说", null)
                    .show();
        } catch (Exception e) {
            Log.w(TAG, "showAppUpdateDialog fail: " + e);
        }
    }

    /** 用系统 DownloadManager 下载最新 APK 到下载目录，完成后点通知即可安装；失败兜底跳浏览器。 */
    private void downloadApk() {
        try {
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(AppConfig.APK_DOWNLOAD_URL));
            req.setTitle("SoloPalX 更新");
            req.setDescription("正在下载最新版 App");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setMimeType("application/vnd.android.package-archive");
            req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "SoloPalX-v" + BuildConfig.VERSION_NAME + ".apk");
            DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            if (dm != null) {
                dm.enqueue(req);
                Toast.makeText(this, "开始下载，完成后点击通知即可安装", Toast.LENGTH_SHORT).show();
                return;
            }
        } catch (Exception e) {
            Log.w(TAG, "downloadApk fail: " + e);
        }
        // 兜底：DownloadManager 不可用时跳系统浏览器打开下载页
        openExternal(AppConfig.APK_DOWNLOAD_URL);
    }

    /** 手动检查更新（设置页触发）：与启动自动检查不同，结果都弹提示；App 升级则总是弹下载框（不节流）。 */
    private void manualCheckForUpdate() {
        Toast.makeText(this, "正在检查更新…", Toast.LENGTH_SHORT).show();
        updater.check(new WebAppUpdater.Callback() {
            @Override
            public void onUpdateReady(int newVersion) {
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        if (webView != null && pageLoaded) {
                            webView.clearCache(true);
                            webView.reload();
                        }
                        Toast.makeText(MainActivity.this, "已更新到最新版本", Toast.LENGTH_SHORT).show();
                    }
                });
            }

            @Override
            public void onNoUpdate() {
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        Toast.makeText(MainActivity.this, "当前已是最新版本", Toast.LENGTH_SHORT).show();
                    }
                });
            }

            @Override
            public void onError(String message) {
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        Toast.makeText(MainActivity.this, "检查更新失败，请稍后重试", Toast.LENGTH_SHORT).show();
                    }
                });
            }

            @Override
            public void onAppUpdateRequired(int requiredVersion) {
                Log.i(TAG, "Manual check: app update required, min " + requiredVersion);
                mainHandler.post(new Runnable() {
                    @Override
                    public void run() {
                        showAppUpdateDialog();
                    }
                });
            }
        });
    }

    // ------------------------------------------------------------------ 返回键

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    /** 系统当前是否处于深色模式（供网页「跟随系统」使用）。 */
    private boolean isSystemDark() {
        return (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
    }

    /**
     * 系统深浅色切换时（manifest 已声明 configChanges=uiMode，Activity 不重建）：
     * 通知网页刷新主题（仅在网页「跟随系统」模式生效）；原生状态栏/窗口背景由
     * values-night 资源自动跟随。
     */
    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        if (webView != null) {
            webView.evaluateJavascript(
                    "window.__setSystemDark && window.__setSystemDark(" + isSystemDark() + ")",
                    null);
        }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (server != null) {
            server.stop();
            server = null;
        }
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        executor.shutdownNow();
    }
}
