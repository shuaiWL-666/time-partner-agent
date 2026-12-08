#!/bin/zsh
set -e
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python bootstrap.py
fi
for task_python in python3.12 python3.13 python3.14 python3; do
  if command -v "$task_python" >/dev/null 2>&1; then
    if "$task_python" -c 'import sys;sys.exit(sys.version_info < (3,12))' 2>/dev/null; then
      exec "$task_python" bootstrap.py
    fi
  fi
done
print '请先安装 Python 3.12，然后再次打开。'
read 'task_reply?按回车关闭'
