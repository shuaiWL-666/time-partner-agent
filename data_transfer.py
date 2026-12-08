"""兼容原有命令；实现位于 scripts/data_transfer.py。"""
import runpy

if __name__ == "__main__":
    runpy.run_module("scripts.data_transfer", run_name="__main__")
