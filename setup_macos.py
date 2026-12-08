"""兼容原有命令；实现位于 scripts/setup_macos.py。"""
import runpy

if __name__ == "__main__":
    runpy.run_module("scripts.setup_macos", run_name="__main__")
