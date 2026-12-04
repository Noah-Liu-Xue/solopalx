package com.example.webappshell;

import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileNotFoundException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;

import fi.iki.elonen.NanoHTTPD;

/**
 * 基于 NanoHTTPD 的本地 HTTP 服务器。
 *
 * 特性：
 * - 只监听 127.0.0.1，端口用 0 让系统自动分配。
 * - 根目录为 filesDir/webapp。
 * - 支持常见 MIME 类型。
 * - SPA 回退：请求的文件不存在时返回 index.html。
 * - 路径穿越防护。
 */
public class LocalWebServer extends NanoHTTPD {

    private static final String TAG = "LocalWebServer";

    private final File webRoot;

    /** 常见 MIME 类型映射。 */
    private static final Map<String, String> MIME = new HashMap<>();
    static {
        MIME.put("html", "text/html; charset=utf-8");
        MIME.put("htm", "text/html; charset=utf-8");
        MIME.put("css", "text/css; charset=utf-8");
        MIME.put("js", "application/javascript; charset=utf-8");
        MIME.put("mjs", "application/javascript; charset=utf-8");
        MIME.put("json", "application/json; charset=utf-8");
        MIME.put("map", "application/json; charset=utf-8");
        MIME.put("png", "image/png");
        MIME.put("jpg", "image/jpeg");
        MIME.put("jpeg", "image/jpeg");
        MIME.put("gif", "image/gif");
        MIME.put("svg", "image/svg+xml");
        MIME.put("webp", "image/webp");
        MIME.put("ico", "image/x-icon");
        MIME.put("woff", "font/woff");
        MIME.put("woff2", "font/woff2");
        MIME.put("ttf", "font/ttf");
        MIME.put("otf", "font/otf");
        MIME.put("eot", "application/vnd.ms-fontobject");
        MIME.put("txt", "text/plain; charset=utf-8");
        MIME.put("xml", "application/xml; charset=utf-8");
        MIME.put("pdf", "application/pdf");
        MIME.put("mp4", "video/mp4");
        MIME.put("webm", "video/webm");
        MIME.put("mp3", "audio/mpeg");
        MIME.put("wav", "audio/wav");
        MIME.put("ogg", "audio/ogg");
    }

    public LocalWebServer(File webRoot, int port) {
        super(AppConfig.LOCAL_HOST, port);
        this.webRoot = webRoot;
    }

    /** 原生录音文件：MainActivity 录完后经 setLatestRecording 注入，前端用 /__native_recording__ 读取。 */
    private static volatile File latestRecording;
    public static void setLatestRecording(File f) { latestRecording = f; }

    @Override
    public Response serve(IHTTPSession session) {
        String uri = session.getUri();

        // 去掉 query string
        int q = uri.indexOf('?');
        if (q >= 0) {
            uri = uri.substring(0, q);
        }

        // 原生录音：优先于静态文件映射，直接返回最近一次录音（微信式语音消息的数据通道）
        if ("/__native_recording__".equals(uri)) {
            File rec = latestRecording;
            if (rec != null && rec.isFile()) {
                try {
                    Response r = newChunkedResponse(Response.Status.OK, "audio/mp4", new FileInputStream(rec));
                    r.addHeader("Cache-Control", "no-cache");
                    return r;
                } catch (FileNotFoundException e) {
                    Log.w(TAG, "recording read fail: " + e);
                }
            }
            return newFixedLengthResponse(Response.Status.NOT_FOUND, MIME_PLAINTEXT, "no recording");
        }

        // 规范化：根路径 -> index.html；以 / 结尾 -> 目录下的 index.html
        if ("".equals(uri) || "/".equals(uri)) {
            uri = "/index.html";
        } else if (uri.endsWith("/")) {
            uri = uri + "index.html";
        }

        // 去掉开头的 /，映射到 webRoot 下的文件
        String rel = uri.startsWith("/") ? uri.substring(1) : uri;
        File file = new File(webRoot, rel);

        // 路径穿越防护 + SPA 回退：
        // - 静态资源（js/css/png 等带扩展名）缺失 -> 404（否则浏览器拿到 HTML 会报 MIME 错误）
        // - 无扩展名或 html 的路径（SPA 路由，如 /login）-> 回退 index.html
        if (!isInside(webRoot, file) || !file.isFile()) {
            String ext = extOf(uri);
            if (ext.length() > 0 && !"html".equals(ext) && !"htm".equals(ext)) {
                return newFixedLengthResponse(Response.Status.NOT_FOUND, MIME_PLAINTEXT, "404 Not Found");
            }
            file = new File(webRoot, "index.html");
        }

        try {
            InputStream is = new FileInputStream(file);
            Response resp = newChunkedResponse(Response.Status.OK, mimeFor(uri), is);
            // 缓存控制（关键）：
            // - index.html / SPA 路由：no-cache。否则 WebView 会缓存旧入口页，热更新/覆盖安装后
            //   仍运行旧 JS，去加载已被原子替换删除的旧 hash 资源 -> 404「Unable to preload CSS」。
            // - /assets/ 下带内容 hash 的文件：长缓存 immutable（文件名即指纹，内容永不变化）。
            if (isHashedAsset(uri)) {
                resp.addHeader("Cache-Control", "public, max-age=31536000, immutable");
            } else {
                resp.addHeader("Cache-Control", "no-cache");
            }
            return resp;
        } catch (FileNotFoundException e) {
            Log.w(TAG, "Not found: " + uri);
            return newFixedLengthResponse(Response.Status.NOT_FOUND, MIME_PLAINTEXT, "404 Not Found");
        }
    }

    /** Vite 构建产物：/assets/ 下的文件名都带内容 hash，可永久缓存。 */
    private static boolean isHashedAsset(String uri) {
        return uri.startsWith("/assets/");
    }

    /** 判断 file 是否在 root 目录内（防 ../ 穿越）。 */
    private static boolean isInside(File root, File file) {
        try {
            String rp = root.getCanonicalPath();
            String fp = file.getCanonicalPath();
            return fp.equals(rp) || fp.startsWith(rp + File.separator);
        } catch (Exception e) {
            return false;
        }
    }

    private static String mimeFor(String uri) {
        String ext = extOf(uri);
        String mime = MIME.get(ext);
        return mime != null ? mime : "application/octet-stream";
    }

    /** 取小写扩展名（不含点）。 */
    private static String extOf(String uri) {
        int dot = uri.lastIndexOf('.');
        int slash = uri.lastIndexOf('/');
        if (dot < 0 || dot < slash) return "";
        return uri.substring(dot + 1).toLowerCase();
    }
}
