"""稳定的项目路径；移动模块不改变数据库、模型与钥匙串身份。"""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
