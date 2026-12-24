#!/bin/bash
# Build new environments and checkout-local commands only.
set -euo pipefail
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "${1:-install}" = uninstall ]; then
    python3 "$PROJECT_DIR/linux/deploy-local.py" uninstall
    exit
fi
if [ "${1:-install}" != install ]; then echo '用法: install.sh [install|uninstall]' >&2; exit 2; fi
command -v uv >/dev/null || { echo '请先安装 uv；本脚本不会修改原项目环境。' >&2; exit 2; }
for item in .:linux/requirements.txt linux/mcp/matplotlib:linux/mcp/matplotlib/requirements.txt linux/mcp/vesta:linux/mcp/vesta/requirements.txt; do
    folder="${item%%:*}";requirements="${item#*:}"
    env_dir="$PROJECT_DIR/$folder/.venv"
    if [ ! -x "$env_dir/bin/python" ]; then uv venv --python "${VASP_PYTHON:-python3}" "$env_dir"; fi
    uv pip install --python "$env_dir/bin/python" -r "$PROJECT_DIR/$requirements"
done
uv pip install --python "$PROJECT_DIR/linux/mcp/vesta/.venv/bin/python" --no-deps -e "$PROJECT_DIR/linux/mcp/vesta"
if command -v cc >/dev/null && command -v pkg-config >/dev/null && pkg-config --exists libpng; then
    mkdir -p "$PROJECT_DIR/linux/mcp/vesta/offscreen"
    cc -shared -fPIC -O2 -o "$PROJECT_DIR/linux/mcp/vesta/offscreen/vesta_offscreen.so" "$PROJECT_DIR/linux/mcp/vesta/native/vesta_offscreen.c" $(pkg-config --cflags --libs libpng) -ldl -pthread
else
    printf '%s\n' 'SKIP: 通用 VESTA offscreen 本地编译需要 cc、pkg-config 和 libpng 开发库；可使用已部署 VESTA 运行组件，ELF/差分使用各自原生辅助源码。'
fi
"$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/linux/deploy-local.py" install
printf '%s\n' '环境与本地入口已建立。凭据、计算数据和客户端注册需要显式配置，未自动接入原工作区。'
