package com.example.webappshell;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import com.google.gson.Gson;
import com.google.gson.annotations.SerializedName;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.security.MessageDigest;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

/**
 * 热更新：检查远程 version.json -> 下载 zip -> SHA256 校验 -> 解压 -> 原子替换。
 *
 * 全程后台线程（ExecutorService），结果通过 Handler 切回主线程。
 * 更新失败不影响旧版本；远程不可达时继续使用本地版本。
 * 全部使用内部存储，不申请任何存储权限。
 */
public class WebAppUpdater {

    private static final String TAG = "WebAppUpdater";

    private static final String PREFS = "webapp_updater";
    private static final String KEY_VERSION = "local_version";

    private final Context context;
    private final File webRoot;
    private final Gson gson = new Gson();
    private final OkHttpClient http = new OkHttpClient();
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    /** 更新结果回调（运行在主线程）。 */
    public interface Callback {
        /** 更新成功，newVersion 为新版本号，重启（或下次启动）后生效。 */
        void onUpdateReady(int newVersion);

        /** 无更新（远程版本不高于本地，或远程不可达）。 */
        void onNoUpdate();

        /** 更新失败（仍保留旧版本）。 */
        void onError(String message);

        /** 热更新不够：远程内容需要更高版本的 App（minAppVersion > 当前 versionCode），
         *  需引导用户升级 App（弹窗跳转下载链接）。 */
        void onAppUpdateRequired(int requiredVersion);
    }

    public WebAppUpdater(Context context) {
        this.context = context;
        this.webRoot = new File(context.getFilesDir(), AppConfig.WEBAPP_DIR_NAME);
    }

    /** 当前本地版本号（未更新过则为 APK 内置版本）。 */
    public int localVersion() {
        SharedPreferences sp = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        return sp.getInt(KEY_VERSION, AppConfig.BUNDLED_VERSION);
    }

    /** 后台检查并执行更新。 */
    public void check(final Callback cb) {
        executor.execute(new Runnable() {
            @Override
            public void run() {
                try {
                    VersionInfo info = fetchVersion();
                    if (info == null) {
                        mainHandler.post(new Runnable() { public void run() { cb.onNoUpdate(); } });
                        return;
                    }
                    if (info.version <= localVersion()) {
                        mainHandler.post(new Runnable() { public void run() { cb.onNoUpdate(); } });
                        return;
                    }
                    if (info.minAppVersion > buildVersionCode()) {
                        final int need = info.minAppVersion;
                        mainHandler.post(new Runnable() { public void run() { cb.onAppUpdateRequired(need); } });
                        return;
                    }

                    File zip = downloadZip(info.zipUrl);
                    if (zip == null) {
                        mainHandler.post(new Runnable() { public void run() { cb.onError("下载更新包失败"); } });
                        return;
                    }

                    if (!verifySha256(zip, info.sha256)) {
                        zip.delete();
                        mainHandler.post(new Runnable() { public void run() { cb.onError("更新包校验失败"); } });
                        return;
                    }

                    File tmp = new File(context.getFilesDir(), "webapp_tmp");
                    deleteRecursively(tmp);
                    if (!unzip(zip, tmp)) {
                        zip.delete();
                        deleteRecursively(tmp);
                        mainHandler.post(new Runnable() { public void run() { cb.onError("解压更新包失败"); } });
                        return;
                    }
                    zip.delete();

                    if (!atomicSwap(tmp)) {
                        deleteRecursively(tmp);
                        mainHandler.post(new Runnable() { public void run() { cb.onError("替换资源失败"); } });
                        return;
                    }

                    saveVersion(info.version);
                    final int newVersion = info.version;
                    mainHandler.post(new Runnable() { public void run() { cb.onUpdateReady(newVersion); } });
                } catch (final Exception e) {
                    Log.e(TAG, "update failed", e);
                    mainHandler.post(new Runnable() { public void run() { cb.onError(e.getMessage()); } });
                }
            }
        });
    }

    // ------------------------------------------------------------------ 私有方法

    private VersionInfo fetchVersion() throws IOException {
        Request req = new Request.Builder().url(AppConfig.VERSION_JSON_URL).build();
        Response resp = http.newCall(req).execute();
        try {
            if (!resp.isSuccessful() || resp.body() == null) {
                return null;
            }
            String body = resp.body().string();
            return gson.fromJson(body, VersionInfo.class);
        } finally {
            resp.close();
        }
    }

    private File downloadZip(String url) throws IOException {
        File tmp = new File(context.getCacheDir(), "update_" + System.currentTimeMillis() + ".zip");
        Request req = new Request.Builder().url(url).build();
        Response resp = http.newCall(req).execute();
        try {
            if (!resp.isSuccessful() || resp.body() == null) {
                return null;
            }
            try (InputStream in = resp.body().byteStream();
                 FileOutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                }
            }
        } finally {
            resp.close();
        }
        return tmp;
    }

    private boolean verifySha256(File file, String expected) {
        if (expected == null || expected.trim().isEmpty()) {
            return true; // 未提供则跳过校验
        }
        String actual = sha256(file);
        return actual != null && actual.equalsIgnoreCase(expected.trim());
    }

    private String sha256(File file) {
        try (InputStream in = new FileInputStream(file)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                md.update(buf, 0, n);
            }
            StringBuilder sb = new StringBuilder();
            for (byte b : md.digest()) {
                sb.append(String.format("%02x", b));
            }
            return sb.toString();
        } catch (Exception e) {
            Log.e(TAG, "sha256 failed", e);
            return null;
        }
    }

    /** 解压到 destDir，带 zip slip 防护。 */
    private boolean unzip(File zip, File destDir) throws IOException {
        if (!destDir.exists() && !destDir.mkdirs()) {
            return false;
        }
        try (ZipInputStream zis = new ZipInputStream(new FileInputStream(zip))) {
            ZipEntry entry;
            byte[] buf = new byte[8192];
            while ((entry = zis.getNextEntry()) != null) {
                File outFile = new File(destDir, entry.getName());
                if (!isInside(destDir, outFile)) {
                    return false; // zip slip
                }
                if (entry.isDirectory()) {
                    outFile.mkdirs();
                } else {
                    File parent = outFile.getParentFile();
                    if (parent != null && !parent.exists()) {
                        parent.mkdirs();
                    }
                    try (FileOutputStream out = new FileOutputStream(outFile)) {
                        int n;
                        while ((n = zis.read(buf)) > 0) {
                            out.write(buf, 0, n);
                        }
                    }
                }
                zis.closeEntry();
            }
        }
        return true;
    }

    /** 原子替换：webapp -> webapp_old，webapp_tmp -> webapp，删除 webapp_old。失败回滚。 */
    private boolean atomicSwap(File tmp) {
        File old = new File(context.getFilesDir(), "webapp_old");
        deleteRecursively(old);

        if (webRoot.exists() && !webRoot.renameTo(old)) {
            return false;
        }
        if (!tmp.renameTo(webRoot)) {
            // 回滚旧版本
            if (old.exists()) {
                old.renameTo(webRoot);
            }
            return false;
        }
        deleteRecursively(old);
        return true;
    }

    private void saveVersion(int version) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit().putInt(KEY_VERSION, version).apply();
    }

    private int buildVersionCode() {
        try {
            return context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), 0).versionCode;
        } catch (Exception e) {
            return 1;
        }
    }

    private void deleteRecursively(File f) {
        if (f == null) {
            return;
        }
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

    private static boolean isInside(File root, File file) {
        try {
            String rp = root.getCanonicalPath();
            String fp = file.getCanonicalPath();
            return fp.equals(rp) || fp.startsWith(rp + File.separator);
        } catch (Exception e) {
            return false;
        }
    }

    /** version.json 的字段映射。zipUrl 兼容 url/zip_url 写法（历史版本字段名不一致）。 */
    static class VersionInfo {
        int version;
        @SerializedName(value = "zipUrl", alternate = {"url", "zip_url"})
        String zipUrl;
        String sha256;
        boolean force;
        int minAppVersion;
    }
}
