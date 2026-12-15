#!/usr/bin/env bash
# 맥·리눅스: esmini v3.12.1이 없으면 공식 GitHub 릴리스에서 받아서 컨트롤러를 돌려요.
#   ./run.sh                     controller.py
#   ./run.sh my_fix.py --window  다른 파일, esmini 창
set -eo pipefail
cd "$(dirname "$0")"
ESMINI_VERSION="v3.12.1"
PY="python3"
if [ -n "$PYTHON_BIN" ] 2>/dev/null; then PY="$PYTHON_BIN"; fi
case "$(uname -s)" in
  Linux)  ASSET="esmini-bin_Linux.zip"; LIB="esmini/bin/libesminiLib.so" ;;
  Darwin) ASSET="esmini-bin_macOS.zip"; LIB="esmini/bin/libesminiLib.dylib" ;;
  *) echo "윈도우는 run_windows.ps1을 쓰세요."; exit 2 ;;
esac
if [ -n "$ESMINI_LIB_PATH" ] && [ -f "$ESMINI_LIB_PATH" ]; then
  LIB="$ESMINI_LIB_PATH"
elif [ ! -f "$LIB" ]; then
  URL="https://github.com/esmini/esmini/releases/download/$ESMINI_VERSION/$ASSET"
  echo "esmini $ESMINI_VERSION 받는 중 (한 번만): $URL"
  curl -fL --retry 3 -o esmini.zip "$URL"
  "$PY" -c "import zipfile; zipfile.ZipFile('esmini.zip').extractall('.')"
  rm -f esmini.zip
fi
CODE="controller.py"
if [ $# -gt 0 ] && [[ "$1" != --* ]]; then CODE="$1"; shift; fi
exec "$PY" run_local.py "$CODE" --esmini "$LIB" "$@"
