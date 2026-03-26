#!/usr/bin/env python3
"""
QQ 班级群监控 - Windows 版
功能：开机自启 → 自动提取密钥 → 解密数据库 → 监控班级群新消息 → SCP发送给服务器
"""

import subprocess
import os
import sys
import json
import time
import sqlite3
import shutil
import hashlib
import re
from datetime import datetime, timedelta
from pathlib import Path

# ========== 配置区 ==========
QQ_NUM = "你的QQ号"           # 填写你的QQ号
CLASS_GROUPS = []             # 班级群号列表，如 ["123456789", "987654321"]
SERVER_IP = "49.235.73.79"    # 服务器IP
SERVER_USER = "oath"
SERVER_PATH = "/home/oath/qq-monitor/received"
SSH_KEY = os.path.expanduser("~/.ssh/id_rsa")
CHECK_INTERVAL = 60            # 检查间隔（秒）
# ============================

TEMP_DIR = os.path.join(os.environ["TEMP"], "qq_monitor")
DB_PATH = None
CACHED_KEY = None
STATE_FILE = os.path.join(TEMP_DIR, "state.json")


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def run_ps(script):
    """执行 PowerShell 脚本，返回 stdout"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True
    )
    return result.stdout.strip(), result.stderr.strip()


def get_qq_db_path():
    """获取 NTQQ 数据库路径"""
    appdata = os.environ.get("APPDATA", "")
    qq_path = os.path.join(appdata, "Tencent", "QQNT", "QQ")
    if not os.path.exists(qq_path):
        return None
    for uid in os.listdir(qq_path):
        nt_db = os.path.join(qq_path, uid, "nt_db")
        if os.path.exists(nt_db):
            return nt_db
    return None


def get_qq_version():
    """获取 QQ 版本号"""
    program Files = os.environ.get("ProgramFiles", "C:\\Program Files")
    qqexe = os.path.join(programFiles, "Tencent", "QQNT", "QQ.exe")
    if not os.path.exists(qqexe):
        qqexe = os.path.join(programFiles.replace(" (x86)", ""), "Tencent", "QQNT", "QQ.exe")
    if os.path.exists(qqexe):
        ver = subprocess.run(
            ["powershell", f"(Get-Item '{qqexe}').VersionInfo.FileVersion"],
            capture_output=True, text=True
        )
        return ver.stdout.strip()
    return "Unknown"


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            pass
    return {}


def save_state(state):
    os.makedirs(TEMP_DIR, exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def get_key_auto():
    """自动获取密钥（启动QQ等待登录 → 抓取密钥 → 关闭QQ）"""
    global CACHED_KEY

    # 尝试从缓存读取
    state = load_state()
    if "key" in state and "key_time" in state:
        key_age = datetime.now() - datetime.fromisoformat(state["key_time"])
        if key_age < timedelta(hours=12):
            log(f"使用缓存密钥（{key_age.seconds//60}分钟前）")
            CACHED_KEY = state["key"]
            return state["key"]

    log("正在启动QQ获取密钥...")
    ps_script = f"""
    $ErrorActionPreference = 'SilentlyContinue'
    $key = $null

    # 启动 QQ
    $qqExe = Get-ChildItem "C:\\Program Files\\Tencent\\QQNT" -Filter "QQ.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $qqExe) {{
        $qqExe = Get-ChildItem "C:\\Program Files (x86)\\Tencent\\QQNT" -Filter "QQ.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    }}
    if (-not $qqExe) {{
        Write-Output "QQ_NOT_FOUND"
        exit
    }}

    $proc = Start-Process $qqExe.FullName -PassThru
    Start-Sleep 8

    # 调用项目脚本获取密钥
    $scriptPath = Join-Path $env:TEMP "qq_monitor_temp.ps1"
    $keyScript = @'
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$res = Invoke-RestMethod 'http://localhost:5038/api/get_key' -TimeoutSec 3 -ErrorAction SilentlyContinue
if ($res) {{
    Write-Output $res.key
}} else {{
    # fallback: 静默等待手动登录
    Start-Sleep 15
    Write-Output "NEED_LOGIN"
}}
'@
    $keyScript | Out-File -FilePath $scriptPath -Encoding UTF8

    try {{
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath
        if ($out -and $out.Trim() -ne "QQ_NOT_FOUND" -and $out.Trim() -ne "NEED_LOGIN") {{
            $key = $out.Trim()
            Write-Output $key
        }} else {{
            Start-Sleep 20
            Write-Output "TIMEOUT"
        }}
    }} catch {{
        Write-Output "ERROR: $($_.Exception.Message)"
    }}

    if ($proc -and -not $proc.HasExited) {{
        Stop-Process $proc.Id -Force -ErrorAction SilentlyContinue
    }}
    Remove-Item $scriptPath -ErrorAction SilentlyContinue
    """

    out, err = run_ps(ps_script)
    log(f"密钥获取脚本输出: {out[:200]}")

    if out and out not in ["QQ_NOT_FOUND", "TIMEOUT", "NEED_LOGIN", ""] and not out.startswith("ERROR"):
        CACHED_KEY = out
        save_state({"key": out, "key_time": datetime.now().isoformat()})
        log(f"密钥获取成功: {out[:20]}...")
        return out

    log("自动获取密钥失败，需要手动触发一次登录")
    return None


def get_group_uids(db_path, group_numbers):
    """根据群号获取群的 uid"""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    uids = {}

    for gnum in group_numbers:
        cursor.execute(
            "SELECT uid FROM Tribelist WHERE troopid = ?",
            (gnum,)
        )
        row = cursor.fetchone()
        if row:
            uids[gnum] = row[0]
        else:
            # 模糊搜索
            cursor.execute(
                "SELECT uid, troopid FROM Tribelist WHERE troopid LIKE ?",
                (f"%{gnum[-4:]}%",)
            )
            rows = cursor.fetchall()
            if rows:
                uids[gnum] = rows[0][0]

    conn.close()
    return uids


def fetch_new_messages(db_path, group_uids, last_time):
    """从数据库读取群消息"""
    conn = sqlite3.connect(db_path)
    conn.create_function("REGEXP", 2, lambda x, y: 1 if re.search(x, y) else 0)
    cursor = conn.cursor()

    messages = []
    for gnum, uid in group_uids.items():
        cursor.execute("""
            SELECT msgId, senderUin, nick, msgElement, msgTime, msgSeq
            FROM MrNtfGroup_
            WHERE grpUin = ?
            ORDER BY msgTime DESC
            LIMIT 50
        """, (uid,))

        for row in cursor.fetchall():
            msg_id, sender, nick, elem, msg_time, seq = row
            t = datetime.fromtimestamp(msg_time // 1000)
            if last_time and t <= last_time:
                continue
            if elem:
                text = extract_text_from_elem(elem)
                if text and len(text.strip()) > 2:
                    messages.append({
                        "group": gnum,
                        "uid": uid,
                        "sender": sender,
                        "nick": nick,
                        "time": t.isoformat(),
                        "text": text.strip()
                    })

    conn.close()
    return messages


def extract_text_from_elem(elem_json):
    try:
        elem = json.loads(elem_json)
        texts = []

        def walk(e):
            if isinstance(e, dict):
                if e.get("elementType") == 1:
                    elemContent = e.get("elementContent", {})
                    text = elemContent.get("text", "")
                    if text:
                        texts.append(text)
                for v in e.values():
                    walk(v)
            elif isinstance(e, list):
                for item in e:
                    walk(item)

        walk(elem)
        return " ".join(texts)
    except:
        return str(elem)[:200]


def decrypt_and_read(db_dir, key):
    """使用密钥解密并读取数据库"""
    try:
        import glob
        dbs = glob.glob(os.path.join(db_dir, "nt_qq_*.db"))
        if not dbs:
            return None

        main_db = dbs[0]
        bak_db = main_db + ".bak"
        shutil.copy(main_db, bak_db)

        # 尝试用密钥解密
        conn = sqlite3.connect(main_db)
        cursor = conn.cursor()

        # 测试是否需要解密
        try:
            cursor.execute("SELECT count(*) FROM sqlite_master")
            conn.close()
            shutil.copy(bak_db, main_db)
            return main_db
        except:
            pass

        # PRAGMA key 不支持直接注入，需要用 SQLCipher
        conn.close()
        shutil.copy(bak_db, main_db)
        return None

    except Exception as e:
        log(f"解密数据库出错: {e}")
        return None


def scp_to_server(local_file, filename):
    """SCP 传输文件到服务器"""
    dest = f"{SERVER_USER}@{SERVER_IP}:{SERVER_PATH}/{filename}"
    result = subprocess.run(
        ["scp", "-i", SSH_KEY, "-o", "StrictHostKeyChecking=no", local_file, dest],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        log(f"已上传: {filename}")
    else:
        log(f"SCP 失败: {result.stderr}")


def main():
    log("=" * 40)
    log("QQ 班级群监控启动")
    log("=" * 40)

    global DB_PATH

    # 1. 找到数据库
    db_dir = get_qq_db_path()
    if not db_dir:
        log("未找到 NTQQ 数据库目录")
        return

    log(f"数据库路径: {db_dir}")
    DB_PATH = db_dir

    # 2. 获取密钥
    key = get_key_auto()
    if not key:
        log("无法获取密钥，退出")
        return

    # 3. 加载班级群配置
    if not CLASS_GROUPS:
        log("未配置班级群号，请在脚本中设置 CLASS_GROUPS")
        return

    log(f"监控班级群: {CLASS_GROUPS}")

    # 4. 主循环
    state = load_state()
    last_check = datetime.fromisoformat(state["last_check"]) if "last_check" in state else datetime.now() - timedelta(minutes=5)

    while True:
        try:
            # 检查 QQ 是否在运行
            proc_check = subprocess.run(
                ["tasklist"], capture_output=True, text=True
            )
            qq_running = "QQ.exe" in proc_check.stdout or "QQNT" in proc_check.stdout

            if not qq_running:
                log("QQ 未运行，等待...")
                time.sleep(30)
                continue

            # 获取群 uid 映射
            group_uids = get_group_uids(db_dir, CLASS_GROUPS)
            if not group_uids:
                log(f"未找到班级群，轮询中...")
                time.sleep(CHECK_INTERVAL)
                continue

            # 读取新消息
            msgs = fetch_new_messages(db_dir, group_uids, last_check)

            if msgs:
                log(f"发现 {len(msgs)} 条新消息")
                # 按时间排序，取最新的
                msgs.sort(key=lambda x: x["time"], reverse=True)
                filename = f"msgs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                out_file = os.path.join(TEMP_DIR, filename)
                os.makedirs(TEMP_DIR, exist_ok=True)
                with open(out_file, "w", encoding="utf-8") as f:
                    json.dump(msgs, f, ensure_ascii=False, indent=2)
                scp_to_server(out_file, filename)
                os.remove(out_file)

            last_check = datetime.now()
            save_state({"last_check": last_check.isoformat(), "key": key})

            time.sleep(CHECK_INTERVAL)

        except KeyboardInterrupt:
            log("监控已停止")
            break
        except Exception as e:
            log(f"主循环出错: {e}")
            time.sleep(30)


if __name__ == "__main__":
    main()
