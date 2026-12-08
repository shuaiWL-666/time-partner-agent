"""保留 Streamlit 启动入口；每次交互都重新执行界面。"""
import runpy

runpy.run_module("time_partner.ui.app", run_name="__main__")
