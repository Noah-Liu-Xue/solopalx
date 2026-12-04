# 本项目 release 默认 minifyEnabled=false，以下规则为将来开启混淆时备用。

# Gson：保留序列化字段
-keepattributes Signature
-keepattributes *Annotation*
-keep class com.example.webappshell.WebAppUpdater$VersionInfo { *; }

# OkHttp
-dontwarn okhttp3.**
-dontwarn okio.**
