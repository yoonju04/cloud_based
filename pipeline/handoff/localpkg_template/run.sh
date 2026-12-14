#!/usr/bin/env bash
# 맥·리눅스: esmini v3.12.1이 없으면 공식 GitHub 릴리스에서 받아서 이 케이스를 돌려요.
#   ./run.sh              화면 없이 로컬 조건 + SIL 조건 둘 다
#   ./run.sh --window     esmini 창을 띄워서
#   ./run.sh --level sil  SIL 조건만
set -euo pipefail
cd "$(dirname "$0")"
ESMINI_VERSION="v3.12.1"
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || { echo "python3가 없어요. Python 3.9 이상을 설치해 주세요."; exit 2; }

case "$(uname -s)" in
  Linux)  ASSET="esmini-bin_Linux.zip"; LIB="esmini/bin/libesminiLib.so" ;;
  Darwin) ASSET="esmini-bin_macOS.zip"; LIB="esmini/bin/libesminiLib.dylib" ;;
  *) echo "이 스크립트는 맥·리눅스용이에요. 윈도우는 run_windows.ps1을 쓰세요."; exit 2 ;;
esac

if [ -n "${ESMINI_LIB_PATH:-}" ] && [ -f "${ESMINI_LIB_PATH}" ]; then
  LIB="${ESMINI_LIB_PATH}"
  echo "ESMINI_LIB_PATH의 esmini를 써요: ${LIB}"
elif [ ! -f "${LIB}" ]; then
  URL="https://github.com/esmini/esmini/releases/download/${ESMINI_VERSION}/${ASSET}"
  echo "esmini ${ESMINI_VERSION}이 없어서 받는 중이에요 (한 번만): ${URL}"
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 -o esmini.zip "${URL}"
  elif command -v wget >/dev/null 2>&1; then
    wget -O esmini.zip "${URL}"
  else
    echo "curl도 wget도 없어요. 위 주소에서 직접 받아 이 폴더에 풀어 주세요 (esmini/bin/...)."; exit 2
  fi
  "$PY" -c "import zipfile; zipfile.ZipFile('esmini.zip').extractall('.')"
  rm -f esmini.zip
  [ -f "${LIB}" ] || { echo "받은 압축에 ${LIB}가 없어요."; exit 2; }
fi

if grep -qvE '^[[:space:]]*(#|$)' requirements.txt; then
  "$PY" -m pip install -q -r requirements.txt
fi
exec "$PY" run_case.py --esmini "${LIB}" "$@"
