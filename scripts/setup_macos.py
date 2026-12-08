"""Compile the two included Swift bridges on this Mac; does not request permissions."""
from time_partner.paths import PROJECT_ROOT
import argparse
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

ROOT=PROJECT_ROOT

def build(reminders=False):
    if sys.platform!='darwin':raise SystemExit('此桥接仅用于 macOS，其他平台仍可使用计划表/聊天/资料库。')
    if not shutil.which('swiftc'):raise SystemExit('需要 Apple Command Line Tools。请先自行安装（xcode-select --install），再运行本脚本。')
    local=ROOT/'.local';local.mkdir(exist_ok=True)
    key_binary=local/'chatbox-credentials'
    source=ROOT/'native/macos/credentials_bridge.swift'
    if not key_binary.exists() or key_binary.stat().st_mtime<source.stat().st_mtime:
        subprocess.run(['swiftc',str(source),'-o',str(key_binary)],check=True)
    if not reminders:return
    contents=local/'TimeAgentReminders.app/Contents'
    binary=contents/'MacOS/time-agent-reminders';binary.parent.mkdir(parents=True,exist_ok=True)
    plist={'CFBundleExecutable':'time-agent-reminders','CFBundleIdentifier':'local.chatbox.lmi.reminders','CFBundleName':'Chatbox LMI Reminders','CFBundlePackageType':'APPL','CFBundleVersion':'1','LSUIElement':True,'NSRemindersFullAccessUsageDescription':'将你确认的时间计划同步到专用提醒清单，并读取你标记的完成状态。'}
    (contents/'Info.plist').write_bytes(plistlib.dumps(plist))
    subprocess.run(['swiftc','-parse-as-library',str(ROOT/'native/macos/reminders_bridge.swift'),'-o',str(binary)],check=True)
    subprocess.run(['codesign','--force','--deep','--sign','-',str(contents.parent)],check=True)
    print('Mac 桥接已编译。首次使用提醒功能时，在系统弹窗中授权。')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--reminders',action='store_true')
    build(parser.parse_args().reminders)
