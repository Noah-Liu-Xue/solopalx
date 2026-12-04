#!/bin/bash
# =============================================================
# 网站热更新发布脚本
# 用法：./release.sh
# 功能：构建网站 -> 打包 zip -> 计算 SHA256 -> 生成 version.json -> 上传服务器
# =============================================================
set -euo pipefail

# ---------- 配置区（按需修改） ----------
# 网站构建输出目录（相对项目根，或绝对路径）
DIST_DIR="${DIST_DIR:-dist}"

# 服务器信息
REMOTE_USER="${REMOTE_USER:-root}"
REMOTE_HOST="${REMOTE_HOST:-YOUR_SERVER_IP}"
REMOTE_DIR="${REMOTE_DIR:-/opt/solopalx/app-updates}"

# 更新包公网地址（对应 Nginx 的 /updates/ 映射）
BASE_URL="${BASE_URL:-http://YOUR_SERVER_IP/updates}"

# 是否需要在打包前执行构建命令
DO_BUILD="${DO_BUILD:-0}"
BUILD_CMD="${BUILD_CMD:-cd ../frontend && npm run build}"
# ------------------------------------------

ZIP_NAME="app.zip"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "==> 1. 构建网站"
if [ "$DO_BUILD" = "1" ]; then
    echo "    执行：$BUILD_CMD"
    eval "$BUILD_CMD"
fi

if [ ! -d "$DIST_DIR" ]; then
    echo "错误：找不到构建目录 $DIST_DIR" >&2
    exit 1
fi

echo "==> 2. 打包 $DIST_DIR -> $ZIP_NAME"
(
    cd "$DIST_DIR"
    zip -r "$TMP_DIR/$ZIP_NAME" .
)

echo "==> 3. 计算 SHA256"
SHA=$(sha256sum "$TMP_DIR/$ZIP_NAME" | awk '{print $1}')
echo "    sha256=$SHA"

echo "==> 4. 生成版本号（时间戳）"
VERSION=$(date +%s)
echo "    version=$VERSION"

echo "==> 5. 生成 version.json"
cat > "$TMP_DIR/version.json" <<EOF
{
  "version": $VERSION,
  "zipUrl": "$BASE_URL/$ZIP_NAME",
  "sha256": "$SHA",
  "force": false,
  "minAppVersion": 1
}
EOF

echo "==> 6. 上传到服务器"
scp "$TMP_DIR/$ZIP_NAME" "$TMP_DIR/version.json" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"

echo ""
echo "发布完成：version=$VERSION -> $BASE_URL/$ZIP_NAME"
echo "App 下次启动（或重启）会自动检测并更新。"
