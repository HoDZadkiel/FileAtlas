#!/usr/bin/env bash
# 建置 Linux x64 免安裝版（tar.gz）並做冒煙測試。需要 Docker；Windows 上在 WSL 執行。
#
#     bash src/scripts/build_linux.sh <輸出資料夾>
#
# 固定在 Debian 11 容器裡建置：PyInstaller 會帶入建置環境的 libgcc_s、libstdc++，在新的發行版上建置時，
# 產出的執行檔無法在較舊的系統啟動（glibc 版本不足）。
set -euo pipefail

out=${1:?用法：bash src/scripts/build_linux.sh <輸出資料夾>}
mkdir -p "$out"
out=$(cd "$out" && pwd)
cd "$(dirname "$0")/../.."

python=$(sed -n 's/^PYTHON = "\(.*\)".*/\1/p' src/scripts/build_exe.py)
[ -n "$python" ] || { echo "讀不到 build_exe.py 的 PYTHON" >&2; exit 1; }

# 只送需要的檔案進容器：不含 node_modules，也不在專案資料夾留下 root 擁有的檔案
tar -c --exclude=__pycache__ pyproject.toml uv.lock README.md LICENSE config migrations deploy src/fileatlas src/scripts |
  docker run --rm -i -v "$out:/out" -e OWNER="$(id -u):$(id -g)" -e PYTHON="$python" python:3.12-bullseye bash -euo pipefail -c '
    mkdir /b && cd /b && tar -x
    pip install -q --root-user-action=ignore --disable-pip-version-check uv
    export UV_PROJECT_ENVIRONMENT=/venv
    uv sync -q --locked --managed-python --python "$PYTHON" --no-dev --group build --extra pg
    /venv/bin/python src/scripts/build_exe.py --out /dist
    mkdir /t && tar -xzf /dist/*.tar.gz -C /t
    python src/scripts/smoke_exe.py /t/fileatlas
    cp /dist/*.tar.gz /out/ && chown "$OWNER" /out/fileatlas-*-linux-*.tar.gz'
