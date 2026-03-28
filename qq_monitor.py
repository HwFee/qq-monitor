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
import re
import argparse
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
CONFIG_LOCAL_FILE = os.path.join(BASE_DIR, "config.local.json")


def load_json_file(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_runtime_config():
    config = {}
    config.update(load_json_file(CONFIG_FILE))
    config.update(load_json_file(CONFIG_LOCAL_FILE))
    return config


RUNTIME_CONFIG = load_runtime_config()

# ========== 配置区 ==========
QQ_NUM = str(RUNTIME_CONFIG.get("qq_num", "你的QQ号"))  # 填写你的QQ号
CLASS_GROUPS = list(RUNTIME_CONFIG.get("class_groups", ["123456789"]))  # 班级群号列表
SERVER_IP = str(RUNTIME_CONFIG.get("server_ip", "127.0.0.1"))
SERVER_USER = str(RUNTIME_CONFIG.get("server_user", "your-user"))
SERVER_PATH = str(RUNTIME_CONFIG.get("server_path", "/home/your-user/receive"))
SSH_KEY = os.path.expanduser(str(RUNTIME_CONFIG.get("ssh_key", "~/.ssh/id_rsa")))
SSH_PORT = int(RUNTIME_CONFIG.get("ssh_port", 22))
SERVER_APPEND_FILE = str(RUNTIME_CONFIG.get("server_append_file", f"{SERVER_PATH}/messages.jsonl"))
SERVER_GROUP_REF_FILE = str(RUNTIME_CONFIG.get("server_group_ref_file", f"{SERVER_PATH}/group_reference.json"))
CHECK_INTERVAL = 60              # 检查间隔（秒）
FIRST_RUN_DAYS = 7               # 首次运行时读取最近多少天的消息
KEY_CACHE_HOURS = 12             # 密钥缓存小时数
REMOTE_KEY_SCRIPT_URL = "https://raw.githubusercontent.com/QQBackup/qq-win-db-key/master/windows_ntqq_get_key.ps1"
SQLCIPHER_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "tools", "sqlcipher-x64.exe"))
# ============================

TEMP_DIR = os.path.join(os.environ["TEMP"], "qq_monitor")
LOCAL_NT_DB_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "nt_db"))
REAL_NT_DB_DIR = str(RUNTIME_CONFIG.get("real_nt_db_dir", ""))
GROUP_REGISTRY_DIR = os.path.join(BASE_DIR, "group_registry")
GROUP_REGISTRY_FILE = os.path.join(GROUP_REGISTRY_DIR, "tracked_groups.json")
GROUP_REGISTRY_LOCAL_FILE = os.path.join(GROUP_REGISTRY_DIR, "tracked_groups.local.json")
JSON_EXPORT_DIR = os.path.join(BASE_DIR, "message_exports_json")
LOCAL_PUSH_ARCHIVE_DIR = os.path.join(BASE_DIR, "push_archives")
DB_PATH = None
CACHED_KEY = None
STATE_FILE = os.path.join(TEMP_DIR, "state.json")
KEY_PATTERN = re.compile(r"^[\x20-\x7E]{16}$")
MAX_UPLOADED_KEYS = 50000


def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def run_ps(script):
    """执行 PowerShell 脚本，返回 stdout"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True
    )

    def _decode_output(data):
        if not data:
            return ""
        for enc in ("utf-8", "gbk", "cp936"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    out = _decode_output(result.stdout).strip()
    err = _decode_output(result.stderr).strip()
    return out, err


def is_valid_key(key):
    if not key:
        return False
    return KEY_PATTERN.match(key.strip()) is not None


def parse_key_from_output(output):
    if not output:
        return None

    # 优先匹配脚本包装后的显式前缀
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("KEY:"):
            candidate = line[4:].strip()
            if is_valid_key(candidate):
                return candidate

    # 兼容原脚本的终端输出，例如“加密密钥: xxxxxxxxxxxxxxxx”
    m = re.search(r"(?:加密密钥|Key)\s*[:：]\s*([\x20-\x7E]{16})", output, re.IGNORECASE)
    if m and is_valid_key(m.group(1)):
        return m.group(1)

    # 最后兜底：在每一行中寻找看起来像16位ASCII密钥的内容
    for line in output.splitlines():
        candidate = line.strip()
        if is_valid_key(candidate):
            return candidate

    return None


def get_qq_db_path():
    """获取 NTQQ 数据库路径（优先项目本地 nt_db，其次 APPDATA）。"""
    # 优先使用用户确认的真实 nt_db 路径
    if os.path.isdir(REAL_NT_DB_DIR):
        real_files = [f for f in os.listdir(REAL_NT_DB_DIR) if os.path.isfile(os.path.join(REAL_NT_DB_DIR, f))]
        if real_files:
            log(f"使用真实 NTDB 目录: {REAL_NT_DB_DIR} (文件数: {len(real_files)})")
            return REAL_NT_DB_DIR

    # 优先使用项目目录旁边的本地 nt_db（便于离线调试和样本复现）
    if os.path.isdir(LOCAL_NT_DB_DIR):
        local_files = [f for f in os.listdir(LOCAL_NT_DB_DIR) if os.path.isfile(os.path.join(LOCAL_NT_DB_DIR, f))]
        if local_files:
            log(f"使用本地 NTDB 目录: {LOCAL_NT_DB_DIR} (文件数: {len(local_files)})")
            return LOCAL_NT_DB_DIR

    appdata = os.environ.get("APPDATA", "")
    qq_path = os.path.join(appdata, "Tencent", "QQNT", "QQ")
    if not os.path.exists(qq_path):
        return None
    for uid in os.listdir(qq_path):
        nt_db = os.path.join(qq_path, uid, "nt_db")
        if os.path.exists(nt_db) and any(os.path.isfile(os.path.join(nt_db, n)) for n in os.listdir(nt_db)):
            log(f"找到 NTDB: {nt_db} (UID: {uid})")
            return nt_db
    return None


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


def make_message_key(msg):
    """构造消息唯一键，优先 msg_id，兜底使用组合字段。"""
    msg_id = (msg.get("msg_id") or "").strip()
    if msg_id:
        return f"id:{msg_id}"

    group = str(msg.get("group", ""))
    sender = str(msg.get("sender", ""))
    t = str(msg.get("time", ""))
    text = str(msg.get("text", ""))
    return f"row:{group}|{sender}|{t}|{text}"


def filter_new_messages(messages, state):
    """按历史已上传键去重，只保留新消息。"""
    uploaded_keys = set(state.get("uploaded_keys", []))
    new_msgs = []
    new_keys = []

    for m in messages:
        k = make_message_key(m)
        if k in uploaded_keys:
            continue
        new_msgs.append(m)
        new_keys.append(k)

    return new_msgs, new_keys


def update_uploaded_keys_in_state(state, new_keys):
    if not new_keys:
        return state

    merged = list(state.get("uploaded_keys", []))
    merged.extend(new_keys)

    # 去重并限制大小，避免状态文件无限增长
    dedup = []
    seen = set()
    for k in reversed(merged):
        if k in seen:
            continue
        seen.add(k)
        dedup.append(k)

    dedup.reverse()
    if len(dedup) > MAX_UPLOADED_KEYS:
        dedup = dedup[-MAX_UPLOADED_KEYS:]

    state["uploaded_keys"] = dedup
    return state


def update_state(patch):
    state = load_state()
    state.update(patch)
    save_state(state)


def parse_message_time(msg):
    """解析消息时间字段，失败时返回 None。"""
    raw = msg.get("time")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def print_run_summary(
    success,
    uploaded_count,
    append_ok,
    scp_ok,
    reason="",
    daily_total_count=None,
    local_snapshot_file="",
    local_snapshot_text_file="",
):
    """输出本次执行摘要，便于双击脚本后直接查看结果。"""
    log("=" * 50)
    if success:
        log("本次执行结果: 成功")
    else:
        log("本次执行结果: 失败")

    log(f"今天上传消息条数: {uploaded_count}")
    if daily_total_count is not None:
        log(f"今天读取消息总数: {daily_total_count}")
    log(f"追加上传目标: {SERVER_APPEND_FILE}")
    log(f"归档上传目录: {SERVER_PATH}")
    log(f"群参考文件目标: {SERVER_GROUP_REF_FILE}")
    if local_snapshot_file:
        log(f"本地留档文件: {local_snapshot_file}")
    if local_snapshot_text_file:
        log(f"本地文本清单: {local_snapshot_text_file}")

    if append_ok is not None:
        log(f"追加写入服务器: {'成功' if append_ok else '失败'}")
    if scp_ok is not None:
        log(f"归档文件上传: {'成功' if scp_ok else '失败'}")
    if reason:
        log(f"说明: {reason}")
    log("=" * 50)


def get_group_registry_file():
    """优先使用本地私有群清单，避免公开仓库泄露隐私。"""
    if os.path.isfile(GROUP_REGISTRY_LOCAL_FILE):
        return GROUP_REGISTRY_LOCAL_FILE
    return GROUP_REGISTRY_FILE


def load_tracked_groups():
    """优先从 group_registry/tracked_groups.json 读取监控群号。"""
    registry_file = get_group_registry_file()
    if not os.path.isfile(registry_file):
        return CLASS_GROUPS

    try:
        with open(registry_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        log(f"读取群清单失败，回退 CLASS_GROUPS: {e}")
        return CLASS_GROUPS

    groups = []

    # 支持两种格式：
    # 1) ["604812104", "1091783175"]
    # 2) [{"group_id":"604812104","enabled":true}, ...]
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                gid = item.strip()
                if gid:
                    groups.append(gid)
            elif isinstance(item, dict):
                if item.get("enabled", True):
                    gid = str(item.get("group_id", "")).strip()
                    if gid:
                        groups.append(gid)
    elif isinstance(data, dict):
        arr = data.get("groups", [])
        if isinstance(arr, list):
            for item in arr:
                if isinstance(item, dict) and item.get("enabled", True):
                    gid = str(item.get("group_id", "")).strip()
                    if gid:
                        groups.append(gid)

    # 去重保序
    dedup = []
    seen = set()
    for g in groups:
        if g not in seen:
            seen.add(g)
            dedup.append(g)

    if not dedup:
        log("群清单为空，回退 CLASS_GROUPS")
        return CLASS_GROUPS

    return dedup


def load_group_reference_map(groups_to_monitor=None):
    """读取群号到群名的映射，供消息和 AI 参考文件使用。"""
    fallback_groups = groups_to_monitor or []
    registry_file = get_group_registry_file()

    if not os.path.isfile(registry_file):
        return {gid: "" for gid in fallback_groups}

    try:
        with open(registry_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {gid: "" for gid in fallback_groups}

    ref = {}

    if isinstance(data, dict):
        groups = data.get("groups", [])
        if isinstance(groups, list):
            for item in groups:
                if isinstance(item, dict) and item.get("enabled", True):
                    gid = str(item.get("group_id", "")).strip()
                    gname = str(item.get("group_name", "")).strip()
                    if gid:
                        ref[gid] = gname
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("enabled", True):
                gid = str(item.get("group_id", "")).strip()
                gname = str(item.get("group_name", "")).strip()
                if gid:
                    ref[gid] = gname
            elif isinstance(item, str):
                gid = item.strip()
                if gid and gid not in ref:
                    ref[gid] = ""

    for gid in fallback_groups:
        ref.setdefault(gid, "")

    return ref


def write_group_reference_file(groups_to_monitor, group_ref_map):
    """写本地群参考文件，供 AI 识别群号对应关系。"""
    os.makedirs(JSON_EXPORT_DIR, exist_ok=True)
    local_file = os.path.join(JSON_EXPORT_DIR, "group_reference.json")

    groups = []
    for gid in groups_to_monitor:
        groups.append({
            "group_id": gid,
            "group_name": group_ref_map.get(gid, "")
        })

    payload = {
        "source": "qq-monitor",
        "generated_at": datetime.now().isoformat(),
        "count": len(groups),
        "groups": groups,
    }

    with open(local_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return local_file


def stamp_group_reference_upload_time(local_file):
    """写入群参考上传时间说明，便于服务端审计。"""
    try:
        with open(local_file, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            payload = {"source": "qq-monitor", "groups": []}

        payload["uploaded_at"] = datetime.now().isoformat()
        payload["upload_note"] = "group_reference uploaded by qq_monitor"

        with open(local_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"写入群参考上传时间失败: {e}")


def export_messages_json(messages, groups_to_monitor):
    """将提取结果导出为 AI 友好的 JSON 文件。"""
    if not messages:
        return None

    os.makedirs(JSON_EXPORT_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_file = os.path.join(JSON_EXPORT_DIR, f"messages_{ts}.json")

    payload = {
        "source": "qq-monitor",
        "generated_at": datetime.now().isoformat(),
        "groups": groups_to_monitor,
        "count": len(messages),
        "messages": messages,
    }

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return out_file


def write_local_daily_snapshot(messages, groups_to_monitor, day_start):
    """把当天完整消息额外留存在本地，便于人工核对。"""
    os.makedirs(LOCAL_PUSH_ARCHIVE_DIR, exist_ok=True)
    date_str = day_start.strftime("%Y%m%d")
    out_file = os.path.join(LOCAL_PUSH_ARCHIVE_DIR, f"daily_snapshot_{date_str}.json")
    txt_file = os.path.join(LOCAL_PUSH_ARCHIVE_DIR, f"daily_snapshot_{date_str}.txt")

    payload = {
        "source": "qq-monitor",
        "snapshot_date": day_start.strftime("%Y-%m-%d"),
        "generated_at": datetime.now().isoformat(),
        "groups": groups_to_monitor,
        "count": len(messages),
        "messages": messages,
    }

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    with open(txt_file, "w", encoding="utf-8") as f:
        f.write(f"日期: {day_start.strftime('%Y-%m-%d')}\n")
        f.write(f"生成时间: {datetime.now().isoformat()}\n")
        f.write(f"消息总数: {len(messages)}\n")
        f.write("\n")
        for msg in messages:
            f.write(f"[{msg.get('time', '')}] {msg.get('group_name', msg.get('group', ''))} | {msg.get('nick', '')}\n")
            f.write(f"{msg.get('text', '')}\n")
            quote_text = (msg.get("quote_text") or "").strip()
            if quote_text:
                f.write(f"引用: {quote_text}\n")
            f.write("\n")

    return out_file, txt_file


def get_key_from_remote_script():
    """通过已验证的远程脚本获取 AES 密钥。"""
    ps_script = rf"""
    $ProgressPreference = 'SilentlyContinue'
    $ErrorActionPreference = 'Stop'

    try {{
        $scriptText = Invoke-RestMethod -Uri '{REMOTE_KEY_SCRIPT_URL}'
        $result = Invoke-Expression $scriptText

        if ($result -is [array]) {{
            $result = $result[-1]
        }}

        if ($result -and $result.PSObject -and ($result.PSObject.Properties.Name -contains 'Key') -and $result.Key) {{
            Write-Output "KEY:$($result.Key)"
            exit 0
        }}

        if ($result -is [string] -and $result.Trim().Length -gt 0) {{
            Write-Output "KEY:$($result.Trim())"
            exit 0
        }}

        Write-Output "NO_KEY_OBJECT"
    }}
    catch {{
        Write-Output "ERROR:$($_.Exception.Message)"
    }}
    """

    out, err = run_ps(ps_script)
    output = "\n".join([x for x in [out, err] if x]).strip()
    key = parse_key_from_output(output)

    if key:
        return key, output

    return None, output


def get_key_from_local_api():
    """兼容旧逻辑：通过 localhost:5038 接口获取密钥。"""
    ps_script = """
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        $res = Invoke-RestMethod 'http://localhost:5038/api/get_key' -TimeoutSec 3 -ErrorAction SilentlyContinue
        if ($res -and $res.key) {
            Write-Output "KEY:$($res.key)"
        } else {
            Write-Output "NO_KEY"
        }
    } catch {
        Write-Output "NO_KEY"
    }
    """

    out, err = run_ps(ps_script)
    output = "\n".join([x for x in [out, err] if x]).strip()
    key = parse_key_from_output(output)
    if key:
        return key, output
    return None, output


def get_key_auto():
    """自动获取密钥：优先远程脚本，失败后尝试本地 API 兜底。"""
    global CACHED_KEY

    # 尝试从缓存读取
    state = load_state()
    if "key" in state and "key_time" in state:
        try:
            key_age = datetime.now() - datetime.fromisoformat(state["key_time"])
            if key_age < timedelta(hours=KEY_CACHE_HOURS) and is_valid_key(state.get("key", "")):
                log(f"使用缓存密钥（{key_age.seconds // 60}分钟前）")
                CACHED_KEY = state["key"]
                return state["key"]
        except Exception:
            log("缓存密钥时间格式异常，尝试重新获取")

    log("正在通过远程脚本获取 AES 密钥...")
    key, output = get_key_from_remote_script()
    if key:
        CACHED_KEY = key
        update_state({"key": key, "key_time": datetime.now().isoformat()})
        log(f"远程脚本获取密钥成功: {key[:4]}***{key[-4:]}")
        return key

    if output:
        log(f"远程脚本未获取到密钥，摘要: {output[:200].replace(chr(10), ' | ')}")

    log("尝试使用本地接口兜底获取密钥...")
    key, output = get_key_from_local_api()
    if key:
        CACHED_KEY = key
        update_state({"key": key, "key_time": datetime.now().isoformat()})
        log(f"本地接口获取密钥成功: {key[:4]}***{key[-4:]}")
        return key

    log("自动获取密钥失败，需要先登录 QQ 再重试")
    return None


def has_table(db_file, table_name):
    try:
        conn = sqlite3.connect(db_file)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)
        )
        row = cursor.fetchone()
        conn.close()
        return row is not None
    except sqlite3.Error:
        return False


def resolve_db_file(db_dir, candidates, required_table=None):
    """从 nt_db 目录中选择可用数据库文件。"""
    if os.path.isfile(db_dir):
        return db_dir

    if not os.path.isdir(db_dir):
        return None

    for name in candidates:
        p = os.path.join(db_dir, name)
        if os.path.isfile(p):
            if required_table:
                if has_table(p, required_table):
                    return p
            else:
                return p

    # 兜底：扫描目录里的 .db 文件
    for name in os.listdir(db_dir):
        if not name.endswith(".db"):
            continue
        p = os.path.join(db_dir, name)
        if required_table:
            if has_table(p, required_table):
                return p
        else:
            return p

    return None


def find_sqlcipher_executable():
    if os.path.isfile(SQLCIPHER_PATH):
        return SQLCIPHER_PATH

    result = shutil.which("sqlcipher")
    if result:
        return result

    return None


def build_sqlcipher_pragmas(key):
    safe_key = key.replace("'", "''")
    return (
        f"PRAGMA key = '{safe_key}';\n"
        "PRAGMA cipher_page_size = 4096;\n"
        "PRAGMA kdf_iter = 4000;\n"
        "PRAGMA cipher_hmac_algorithm = HMAC_SHA1;\n"
        "PRAGMA cipher_default_kdf_algorithm = PBKDF2_HMAC_SHA512;\n"
        "PRAGMA cipher = 'aes-256-cbc';\n"
    )


def decrypt_db_with_sqlcipher(db_file, key):
    """将 QQ 加密数据库解密为临时明文 sqlite 文件。"""
    sqlcipher = find_sqlcipher_executable()
    if not sqlcipher:
        log("未找到 sqlcipher 可执行文件，无法解密数据库")
        return None

    decrypt_dir = os.path.join(TEMP_DIR, "decrypted")
    os.makedirs(decrypt_dir, exist_ok=True)

    base_name = os.path.basename(db_file)
    clean_db = os.path.join(decrypt_dir, base_name + ".clean.db")
    plain_db = os.path.join(decrypt_dir, base_name + ".plain.db")

    # NTQQ 数据库通常有 1024 字节文件头，需要先剥离
    with open(db_file, "rb") as src, open(clean_db, "wb") as dst:
        data = src.read()
        if len(data) > 1024:
            dst.write(data[1024:])
        else:
            dst.write(data)

    try:
        if os.path.exists(plain_db):
            os.remove(plain_db)
    except OSError:
        pass

    sql_script = (
        build_sqlcipher_pragmas(key)
        + f"ATTACH DATABASE '{plain_db.replace("'", "''")}' AS plaintext KEY '';\n"
        + "SELECT sqlcipher_export('plaintext');\n"
        + "DETACH DATABASE plaintext;\n"
        + ".quit\n"
    )

    proc = subprocess.run(
        [sqlcipher, clean_db],
        input=sql_script,
        text=True,
        capture_output=True
    )

    if proc.returncode != 0:
        log(f"解密失败 {base_name}: {proc.stderr[:200]}")
        return None

    if not os.path.isfile(plain_db) or os.path.getsize(plain_db) == 0:
        log(f"解密输出为空: {plain_db}")
        return None

    return plain_db


def get_group_uids(db_path, group_numbers):
    """根据群号获取群的 uid"""
    if not db_path or not os.path.isfile(db_path):
        log(f"群信息数据库不可用: {db_path}")
        return {}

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
            # 模糊搜索（群号可能不全匹配）
            cursor.execute(
                "SELECT uid, troopid FROM Tribelist WHERE troopid LIKE ?",
                (f"%{gnum[-4:]}%",)
            )
            rows = cursor.fetchall()
            if rows:
                uids[gnum] = rows[0][0]

    conn.close()
    return uids


def fetch_messages_since(db_path, group_uids, since_time):
    """从数据库读取指定时间之后的所有消息"""
    if not db_path or not os.path.isfile(db_path):
        log(f"消息数据库不可用: {db_path}")
        return []

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    messages = []
    since_ts = int(since_time.timestamp() * 1000)

    for gnum, uid in group_uids.items():
        try:
            cursor.execute("""
                SELECT msgId, senderUin, nick, msgElement, msgTime, msgSeq
                FROM MrNtfGroup_
                WHERE grpUin = ? AND msgTime >= ?
                ORDER BY msgTime ASC
            """, (uid, since_ts))

            for row in cursor.fetchall():
                msg_id, sender, nick, elem, msg_time, seq = row
                t = datetime.fromtimestamp(msg_time / 1000)
                if elem:
                    text = extract_text_from_elem(elem)
                    if text and len(text.strip()) > 2:
                        messages.append({
                            "group": gnum,
                            "uid": uid,
                            "sender": str(sender),
                            "nick": nick or "",
                            "time": t.isoformat(),
                            "text": text.strip()
                        })
        except sqlite3.OperationalError as e:
            log(f"读取群 {gnum} 消息失败: {e}")
            continue

    conn.close()
    return messages


def extract_text_from_blob(blob_data):
    """从二进制消息体中尽量提取可读文本（兜底）。"""
    if not blob_data:
        return ""

    if not isinstance(blob_data, (bytes, bytearray)):
        return ""

    decoded = blob_data.decode("utf-8", errors="ignore")
    candidates = re.findall(r"[\u4e00-\u9fffA-Za-z0-9，。！？、：；（）()\-_=+]{2,}", decoded)

    filtered = []
    for c in candidates:
        # 过滤常见文件ID/内部标识噪声
        if c.startswith("u_"):
            continue
        if len(c) < 2:
            continue
        filtered.append(c)

    if not filtered:
        return ""

    # 优先取更像自然文本的最长片段
    filtered.sort(key=len, reverse=True)
    return filtered[0][:500]


def classify_message_text(text, blob):
    """把疑似乱码/二进制消息转换为可读标签。"""
    text = (text or "").strip()

    blob_text = ""
    if isinstance(blob, (bytes, bytearray)) and blob:
        blob_text = blob.decode("utf-8", errors="ignore").lower()

    is_media = (
        "fileid=" in blob_text
        or ".jpg" in blob_text
        or "download" in blob_text
        or "align=" in blob_text
    )

    if is_media:
        return "[图片/文件消息]"

    if not text or "�" in text:
        return "[富媒体消息]"

    return text


def is_media_blob(blob):
    blob_text = ""
    if isinstance(blob, (bytes, bytearray)) and blob:
        blob_text = blob.decode("utf-8", errors="ignore").lower()
    return any(x in blob_text for x in ["fileid=", ".jpg", ".png", ".gif", ".mp4", "download", "appid", "xlsx", "docx", ".pdf"])


def extract_content_from_blob_v2(blob):
    """从 40800 中提取更像正文的文本，过滤文件元数据与噪声。"""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return ""

    decoded = blob.decode("utf-8", errors="ignore")

    # 先提取可读片段，再保序合并，避免长消息只取到一段。
    segments = extract_text_candidates_from_blob(blob)
    if not segments:
        return ""

    merged_parts = []
    total_len = 0
    max_len = 3000
    for s in segments:
        if total_len >= max_len:
            break
        if s in merged_parts:
            continue
        merged_parts.append(s)
        total_len += len(s) + 1

    text = " ".join(merged_parts).strip()

    # URL 从原始文本补齐，避免被分词切碎成 https: / domain / path。
    urls = re.findall(r"https?://[^\s\"'<>]+", decoded, re.IGNORECASE)
    for u in urls:
        if u not in text:
            if len(text) + len(u) + 1 > max_len:
                break
            text = f"{text} {u}".strip()

    return text[:3000]


def extract_quote_from_blob_v2(blob, main_text=""):
    """提取被引用内容（回复/引用消息），用于 AI 上下文理解。"""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return ""

    decoded = blob.decode("utf-8", errors="ignore")

    # 1) 显式标记优先：如“回复: xxx”“引用: xxx”
    marker_patterns = [
        r"(?:回复|引用)\s*[:：]\s*([^\r\n]{2,200})",
        r"(?:reply|quote)\s*[:：]\s*([^\r\n]{2,200})",
    ]
    for pat in marker_patterns:
        m = re.search(pat, decoded, re.IGNORECASE)
        if not m:
            continue
        q = " ".join(m.group(1).split()).strip()
        if not q:
            continue
        if main_text and q == main_text:
            continue
        if is_meaningful_text(q):
            return q[:300]
    return ""


def normalize_text_part(text):
    return " ".join((text or "").split()).strip()


def merge_text_parts(a, b):
    a = normalize_text_part(a)
    b = normalize_text_part(b)
    if not a:
        return b
    if not b:
        return a
    if a == b:
        return a
    if a in b:
        return b
    if b in a:
        return a
    return f"{a} {b}"


def is_deadline_style_text(text):
    t = (text or "").strip()
    if not t:
        return False
    has_deadline_kw = any(k in t for k in ["截止", "截至"])
    has_date = bool(re.search(r"\d{1,2}月\d{1,2}日|\d{1,2}:\d{2}|\d{1,2}点", t))
    return has_deadline_kw and has_date


def extract_text_candidates_from_blob(blob):
    """提取按出现顺序排列的文本候选。"""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return []

    decoded = blob.decode("utf-8", errors="ignore")
    candidates = re.findall(r"[\u4e00-\u9fffA-Za-z0-9，。！？、：；（）()《》【】“”‘’\-_=+|｜:：\s./?&%#@]{2,400}", decoded)

    cleaned = []
    seen = set()
    for c in candidates:
        t = normalize_text_part(c)
        if not t or len(t) < 2:
            continue
        if t.startswith("u_"):
            continue
        if looks_like_nickname(t):
            continue
        if not is_meaningful_text(t):
            continue
        tl = t.lower()
        if any(x in tl for x in ["fileid=", "appid=", "download", "spec=", "m_resid="]):
            continue
        if re.fullmatch(r"[A-Za-z0-9_\-]{20,}", t):
            continue
        if t in seen:
            continue
        seen.add(t)
        cleaned.append(t)

    # 追加完整 URL 作为候选，保证链接不丢。
    for u in re.findall(r"https?://[^\s\"'<>]+", decoded, re.IGNORECASE):
        u = normalize_text_part(u)
        if u and u not in seen:
            seen.add(u)
            cleaned.append(u)

    return cleaned


def choose_main_and_quote_by_reply_marker(blob, text2_text):
    """基于真实回复标识拆分正文与引用。"""
    candidates = extract_text_candidates_from_blob(blob)
    t2 = normalize_text_part(text2_text)
    if t2 and t2 not in candidates and not looks_like_nickname(t2) and is_meaningful_text(t2):
        candidates.append(t2)

    if not candidates:
        return "", ""

    # 优先把“截止/截至 + 时间”短句作为当前消息正文
    deadline_candidates = [c for c in candidates if is_deadline_style_text(c)]
    if deadline_candidates:
        main = min(deadline_candidates, key=len)
        others = [c for c in candidates if c != main]
        quote = max(others, key=len)[:300] if others else ""
        return main, quote

    # 无截止特征时，通常最后一段是当前输入，前面较长段是引用
    main = candidates[-1]
    prev = [c for c in candidates[:-1] if c != main]
    quote = max(prev, key=len)[:300] if prev else ""
    return main, quote


def choose_main_and_quote(blob_text, text2_text, explicit_quote):
    """根据真实聊天习惯判断正文和引用。"""
    a = normalize_text_part(blob_text)
    b = normalize_text_part(text2_text)
    q = normalize_text_part(explicit_quote)

    # 显式引用优先
    if q:
        if b and b != q:
            return b, q
        if a and a != q:
            return a, q
        return (b or a), q

    # 无显式引用：默认视为同一条消息，合并，不做引用
    if a and b and a != b:
        return merge_text_parts(a, b), ""

    return (b or a), ""


def is_meaningful_text(text):
    t = (text or "").strip()
    if not t:
        return False
    # 长 token 基本不是正文
    if re.fullmatch(r"[A-Za-z0-9_\-]{20,}", t):
        return False
    # 至少有一定中文，或有明显自然语言特征
    zh = len(re.findall(r"[\u4e00-\u9fff]", t))
    if zh >= 2:
        return True
    if any(x in t for x in [" ", "，", "。", "！", "？", "：", "；"]) and len(t) >= 8:
        return True
    return False


def looks_like_nickname(text):
    """判断字符串是否更像昵称而非消息正文。"""
    text = (text or "").strip()
    if not text:
        return False

    # 有明显句子特征，通常是正文
    if any(ch in text for ch in [" ", "，", "。", "！", "？", ":", "：", "-", "｜", "|", "\n"]):
        return False

    # 太长通常不是昵称
    if len(text) > 16:
        return False

    # 只由常见昵称字符组成（中文/字母/数字/下划线）则视为昵称
    return re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{2,16}", text) is not None


def fetch_messages_since_v2(db_path, group_numbers, since_time):
    """适配新版 NTQQ 表结构：group_msg_table。"""
    if not db_path or not os.path.isfile(db_path):
        log(f"消息数据库不可用: {db_path}")
        return []

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    messages = []
    since_ts = int(since_time.timestamp())

    for gnum in group_numbers:
        try:
            gnum_int = int(gnum)
        except ValueError:
            log(f"群号不是数字，跳过: {gnum}")
            continue

        try:
            cursor.execute(
                """
                SELECT "40001", "40003", "40021", "40050", "40090", "40093", "40800", "40100", "40900"
                FROM group_msg_table
                WHERE "40021" = ? AND "40050" >= ?
                ORDER BY "40050" ASC
                """,
                (gnum_int, since_ts),
            )

            for row in cursor.fetchall():
                msg_id, sender, group_id, ts_sec, text1, text2, blob, msg_type, blob_40900 = row

                # 40090 在该结构中更像群名片/昵称，先单独存放
                nickname = (text1 or "").strip()
                media_blob = is_media_blob(blob)
                blob_text = extract_content_from_blob_v2(blob)
                text2_clean = normalize_text_part(text2 or "")
                if text2_clean and looks_like_nickname(text2_clean):
                    text2_clean = ""

                explicit_quote = extract_quote_from_blob_v2(blob, "")
                # 仅当命中真实回复标识时，才拆引用
                is_reply_marked = (msg_type == 2) or isinstance(blob_40900, (bytes, bytearray))
                if is_reply_marked:
                    text, quote_text = choose_main_and_quote_by_reply_marker(blob, text2_clean)
                    if not quote_text and explicit_quote:
                        quote_text = explicit_quote
                else:
                    text, quote_text = choose_main_and_quote(blob_text, text2_clean, explicit_quote)

                # 图文混发：保留正文，并在末尾补媒体标记
                if media_blob:
                    if text:
                        if not text.endswith("[图片/文件消息]"):
                            text = f"{text} [图片/文件消息]"
                        quote_text = ""
                    else:
                        text = "[图片/文件消息]"
                        quote_text = ""

                # 非媒体兜底
                if not text:
                    text = extract_text_from_blob(blob)
                if not text:
                    text = "[富媒体消息]"

                text = normalize_text_part(text)
                quote_text = normalize_text_part(quote_text)

                if not text:
                    continue

                t = datetime.fromtimestamp(ts_sec)
                messages.append(
                    {
                        "group": str(group_id),
                        "sender": str(sender),
                        "nick": nickname,
                        "time": t.isoformat(),
                        "text": text,
                        "quote_text": quote_text,
                        "is_reply": bool(quote_text),
                        "msg_id": str(msg_id),
                    }
                )
        except sqlite3.OperationalError as e:
            log(f"读取群 {gnum} 消息失败: {e}")
            continue

    conn.close()
    return messages


def extract_text_from_elem(elem_json):
    """从消息元素 JSON 中提取纯文本"""
    try:
        elem = json.loads(elem_json)
        texts = []

        def walk(e):
            if isinstance(e, dict):
                if e.get("elementType") == 1:
                    ec = e.get("elementContent", {})
                    text = ec.get("text", "") if isinstance(ec, dict) else ""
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
        return ""


def scp_to_server(local_file, filename):
    """SCP 传输文件到服务器"""
    dest = f"{SERVER_USER}@{SERVER_IP}:{SERVER_PATH}/{filename}"
    cmd = [
        "scp",
        "-q",  # 静默：关闭进度条输出
        "-B",  # 批处理模式：禁止交互
        "-P", str(SSH_PORT),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=2",
        "-o", "StrictHostKeyChecking=accept-new",
    ]

    if SSH_KEY and os.path.isfile(SSH_KEY):
        cmd.extend(["-i", SSH_KEY])

    cmd.extend([local_file, dest])

    # 先确保远端目录存在
    mkdir_cmd = [
        "ssh",
        "-p", str(SSH_PORT),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    if SSH_KEY and os.path.isfile(SSH_KEY):
        mkdir_cmd.extend(["-i", SSH_KEY])
    mkdir_cmd.extend([f"{SERVER_USER}@{SERVER_IP}", f"mkdir -p {SERVER_PATH}"])
    subprocess.run(mkdir_cmd, capture_output=True, text=True)

    result = subprocess.run(
        cmd,
        capture_output=True, text=True
    )
    if result.returncode == 0:
        log(f"已上传: {filename}")
        return True
    else:
        err = (result.stderr or "").strip()
        if err:
            log(f"SCP 失败: {err}")
        else:
            log("SCP 失败: 未返回错误详情")
        return False


def append_messages_to_server(messages):
    """追加写入到服务器 JSONL 文件。"""
    if not messages:
        return True

    payload_lines = []
    for m in messages:
        payload_lines.append(json.dumps(m, ensure_ascii=False))
    payload = "\n".join(payload_lines) + "\n"

    remote_dir = os.path.dirname(SERVER_APPEND_FILE)
    remote_cmd = f"mkdir -p {remote_dir} && cat >> {SERVER_APPEND_FILE}"

    cmd = [
        "ssh",
        "-p", str(SSH_PORT),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=2",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    if SSH_KEY and os.path.isfile(SSH_KEY):
        cmd.extend(["-i", SSH_KEY])
    cmd.extend([f"{SERVER_USER}@{SERVER_IP}", remote_cmd])

    result = subprocess.run(
        cmd,
        input=payload,
        text=True,
        encoding="utf-8",
        errors="ignore",
        capture_output=True,
    )
    if result.returncode == 0:
        log(f"已追加上传 {len(messages)} 条到 {SERVER_APPEND_FILE}")
        return True

    err = (result.stderr or "").strip()
    if err:
        log(f"追加上传失败: {err}")
    else:
        log("追加上传失败: 未返回错误详情")
    return False


def upload_group_reference(local_file):
    """上传群号-群名参考文件到服务器固定路径。"""
    remote_dir = os.path.dirname(SERVER_GROUP_REF_FILE)

    mkdir_cmd = [
        "ssh",
        "-p", str(SSH_PORT),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    if SSH_KEY and os.path.isfile(SSH_KEY):
        mkdir_cmd.extend(["-i", SSH_KEY])
    mkdir_cmd.extend([f"{SERVER_USER}@{SERVER_IP}", f"mkdir -p {remote_dir}"])
    subprocess.run(mkdir_cmd, capture_output=True, text=True)

    cmd = [
        "scp",
        "-q",
        "-B",
        "-P", str(SSH_PORT),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    if SSH_KEY and os.path.isfile(SSH_KEY):
        cmd.extend(["-i", SSH_KEY])
    cmd.extend([local_file, f"{SERVER_USER}@{SERVER_IP}:{SERVER_GROUP_REF_FILE}"])

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        log(f"已上传群参考文件: {SERVER_GROUP_REF_FILE}")
        return True

    err = (result.stderr or "").strip()
    if err:
        log(f"群参考文件上传失败: {err}")
    else:
        log("群参考文件上传失败: 未返回错误详情")
    return False


def parse_args():
    parser = argparse.ArgumentParser(description="QQ 群消息监控")
    parser.add_argument("--backfill-days", type=int, default=0, help="回填最近 N 天并立即上传")
    parser.add_argument("--local-only", action="store_true", help="仅本地处理，不进行任何服务器上传")
    parser.add_argument("--no-upload-group-reference", action="store_true", help="禁用上传群号-群名参考文件（默认开启上传）")
    return parser.parse_args()


def main():
    args = parse_args()
    summary_success = False
    summary_uploaded_count = 0
    summary_append_ok = None
    summary_scp_ok = None
    summary_reason = ""
    summary_daily_total_count = 0
    summary_local_snapshot_file = ""
    summary_local_snapshot_text_file = ""

    def fail_and_return(reason):
        nonlocal summary_reason
        summary_reason = reason
        print_run_summary(
            success=False,
            uploaded_count=summary_uploaded_count,
            append_ok=summary_append_ok,
            scp_ok=summary_scp_ok,
            reason=summary_reason,
            daily_total_count=summary_daily_total_count,
            local_snapshot_file=summary_local_snapshot_file,
            local_snapshot_text_file=summary_local_snapshot_text_file,
        )
        return

    log("=" * 50)
    log("QQ 班级群监控启动")
    log(f"首次运行读取最近 {FIRST_RUN_DAYS} 天消息")
    log("=" * 50)

    global DB_PATH

    # 1. 找到数据库
    db_dir = get_qq_db_path()
    if not db_dir:
        log("未找到 NTQQ 数据库目录，请确认 QQ 已安装并登录过")
        return fail_and_return("未找到 NTQQ 数据库目录")

    DB_PATH = db_dir

    # 2. 获取密钥
    key = get_key_auto()
    if not key:
        log("无法获取密钥，退出。请手动运行一次脚本完成登录授权。")
        return fail_and_return("无法获取数据库密钥")

    sqlcipher = find_sqlcipher_executable()
    if not sqlcipher:
        log("缺少 sqlcipher。请将 sqlcipher-x64.exe 放到 qq-monitor/tools/ 下后重试。")
        return fail_and_return("缺少 sqlcipher 解密工具")

    # 3. 读取监控群配置
    groups_to_monitor = load_tracked_groups()
    if not groups_to_monitor:
        log("未配置监控群，请检查 group_registry/tracked_groups.json 或 CLASS_GROUPS")
        return fail_and_return("未配置监控群")

    group_ref_map = load_group_reference_map(groups_to_monitor)
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    log(f"监控班级群: {groups_to_monitor}")

    # 启动时先生成本地群参考文件；默认上传群参考（可通过参数关闭）
    group_ref_local = write_group_reference_file(groups_to_monitor, group_ref_map)
    if args.local_only:
        log(f"local-only 模式：仅生成本地群参考文件 {group_ref_local}")
    elif args.no_upload_group_reference:
        log("已禁用群参考上传（--no-upload-group-reference）")
    else:
        stamp_group_reference_upload_time(group_ref_local)
        upload_group_reference(group_ref_local)

    # 4. 加载状态
    state = load_state()
    is_first_run = "last_check" not in state

    # 首次运行：读取最近 FIRST_RUN_DAYS 天的消息，不上传（只建锚点）
    # 日常运行：只读取上次之后的新消息，上传到服务器
    upload_cutoff = None

    if args.backfill_days and args.backfill_days > 0:
        last_check = datetime.now() - timedelta(days=args.backfill_days)
        should_upload = True
        if args.local_only:
            log(f"回填模式：读取最近 {args.backfill_days} 天（仅本地处理）")
        else:
            log(f"回填模式：读取最近 {args.backfill_days} 天并上传")
    elif is_first_run:
        last_check = datetime.now() - timedelta(days=FIRST_RUN_DAYS)
        upload_cutoff = today_start
        should_upload = True
        log(f"首次运行，读取最近 {FIRST_RUN_DAYS} 天的消息，并补传今天（{upload_cutoff.strftime('%Y-%m-%d')}）的消息...")
    else:
        last_check = datetime.fromisoformat(state["last_check"])
        should_upload = True
        if not state.get("uploaded_keys"):
            if last_check > today_start:
                upload_cutoff = today_start
                last_check = today_start
                log(f"检测到上传状态缺失，回退到今天 00:00 重新补传 {today_start.strftime('%Y-%m-%d')} 的消息")
        log(f"日常运行，只读取自 {last_check.strftime('%m-%d %H:%M')} 以来的新消息")

    # 5. 自动解析具体数据库文件（目录 -> 文件）
    group_db = resolve_db_file(
        db_dir,
        candidates=["group_info.db", "nt_msg.db", "msg_fts.db"]
    )
    msg_db = resolve_db_file(
        db_dir,
        candidates=["nt_msg.db", "group_msg_fts.db", "msg_fts.db"]
    )

    if not msg_db:
        log("未找到可用消息数据库文件")
        return fail_and_return("未找到可用消息数据库文件")

    if group_db:
        log(f"群信息库(加密): {group_db}")
    log(f"消息库(加密): {msg_db}")

    group_db_plain = decrypt_db_with_sqlcipher(group_db, key) if group_db else None
    msg_db_plain = decrypt_db_with_sqlcipher(msg_db, key)

    if not msg_db_plain:
        log("消息库解密失败，请确认密钥有效且 sqlcipher 参数匹配")
        return fail_and_return("消息数据库解密失败")

    if group_db_plain:
        log(f"群信息库(明文): {group_db_plain}")
    log(f"消息库(明文): {msg_db_plain}")

    # 6. 根据数据库结构选择读取策略（兼容旧版/新版）
    use_legacy_schema = bool(group_db_plain) and has_table(group_db_plain, "Tribelist") and has_table(msg_db_plain, "MrNtfGroup_")
    use_v2_schema = has_table(msg_db_plain, "group_msg_table")

    if use_legacy_schema:
        group_uids = get_group_uids(group_db_plain, groups_to_monitor)
        if not group_uids:
            log(f"未找到班级群 {groups_to_monitor}，请检查群号是否正确")
            return fail_and_return("未在数据库中找到配置的监控群")

        log(f"已找到 {len(group_uids)} 个群（旧版结构）")
        msgs = fetch_messages_since(msg_db_plain, group_uids, last_check)
        daily_msgs = fetch_messages_since(msg_db_plain, group_uids, today_start)
    elif use_v2_schema:
        log("检测到新版 NTQQ 表结构，按 group_msg_table 读取")
        msgs = fetch_messages_since_v2(msg_db_plain, groups_to_monitor, last_check)
        daily_msgs = fetch_messages_since_v2(msg_db_plain, groups_to_monitor, today_start)
    else:
        log("未识别到可用消息表结构，当前仅支持 MrNtfGroup_ 或 group_msg_table")
        return fail_and_return("未识别到可用消息表结构")

    log(f"共读取到 {len(msgs)} 条消息")

    for m in msgs:
        gid = str(m.get("group", ""))
        m["group_name"] = group_ref_map.get(gid, "")

    for m in daily_msgs:
        gid = str(m.get("group", ""))
        m["group_name"] = group_ref_map.get(gid, "")

    summary_daily_total_count = len(daily_msgs)

    if daily_msgs:
        summary_local_snapshot_file, summary_local_snapshot_text_file = write_local_daily_snapshot(daily_msgs, groups_to_monitor, today_start)
        log(f"已写入本地每日留档: {summary_local_snapshot_file}")
        log(f"已写入本地每日文本清单: {summary_local_snapshot_text_file}")

    # 7.5 本地 JSON 导出（AI 可直接消费）
    if msgs:
        json_file = export_messages_json(msgs, groups_to_monitor)
        if json_file:
            log(f"已导出 JSON: {json_file}")

    # 8. 上报（首次不上报，只建锚点）
    if msgs and should_upload and not args.local_only:
        upload_state = load_state()
        new_msgs, new_keys = filter_new_messages(msgs, upload_state)

        if upload_cutoff is not None:
            filtered_msgs = []
            filtered_keys = []
            for msg, msg_key in zip(new_msgs, new_keys):
                msg_time = parse_message_time(msg)
                if msg_time and msg_time >= upload_cutoff:
                    filtered_msgs.append(msg)
                    filtered_keys.append(msg_key)
            new_msgs, new_keys = filtered_msgs, filtered_keys

        if not new_msgs:
            log("本次无新增消息（已自动去重），跳过上传")
            summary_success = True
            summary_reason = "今天没有相对上次推送的新增消息，本地副本已更新"
        else:
            append_ok = append_messages_to_server(new_msgs)
            summary_append_ok = append_ok

            # 保留归档文件，便于审计和回溯
            filename = f"msgs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            out_file = os.path.join(TEMP_DIR, filename)
            os.makedirs(TEMP_DIR, exist_ok=True)
            with open(out_file, "w", encoding="utf-8") as f:
                json.dump({
                    "source": "qq-monitor",
                    "captured_at": datetime.now().isoformat(),
                    "count": len(new_msgs),
                    "messages": new_msgs
                }, f, ensure_ascii=False, indent=2)

            scp_ok = scp_to_server(out_file, filename)
            summary_scp_ok = scp_ok
            os.remove(out_file)

            if append_ok or scp_ok:
                upload_state = update_uploaded_keys_in_state(upload_state, new_keys)
                update_state({"uploaded_keys": upload_state.get("uploaded_keys", [])})
                log(f"本次新增上传 {len(new_msgs)} 条消息")
                summary_success = True
                summary_uploaded_count = len(new_msgs)
                if append_ok and scp_ok:
                    summary_reason = "新增消息已追加写入服务器，归档文件也已上传，本地副本已更新"
                elif append_ok:
                    summary_reason = "新增消息已追加写入服务器，归档文件上传失败，本地副本已更新"
                else:
                    summary_reason = "归档文件已上传，但追加写入失败，本地副本已更新"
            else:
                summary_uploaded_count = len(new_msgs)
                summary_reason = "服务器拒绝连接或认证失败，新增消息未成功上传，本地副本已更新"

    elif msgs and args.local_only:
        log("local-only 模式：已完成本地提取与导出，跳过服务器上传")
        summary_success = True
        summary_reason = "local-only 模式未执行服务器上传"
    elif not msgs:
        log("没有新消息")
        summary_success = True
        summary_reason = "今天没有读取到相对上次推送的新增消息，本地副本已更新"

    # 9. 保存状态
    now = datetime.now()
    final_state = load_state()
    final_state.update({
        "last_check": now.isoformat(),
        "key": key,
        "key_time": state.get("key_time", now.isoformat()),
        "db_dir": db_dir,
        "group_db": group_db,
        "msg_db": msg_db,
        "group_db_plain": group_db_plain,
        "msg_db_plain": msg_db_plain
    })
    save_state(final_state)
    log("状态已保存")

    if is_first_run:
        log("首次初始化完成，下次运行将只上报新增消息")

    print_run_summary(
        success=summary_success,
        uploaded_count=summary_uploaded_count,
        append_ok=summary_append_ok,
        scp_ok=summary_scp_ok,
        reason=summary_reason,
        daily_total_count=summary_daily_total_count,
        local_snapshot_file=summary_local_snapshot_file,
        local_snapshot_text_file=summary_local_snapshot_text_file,
    )


if __name__ == "__main__":
    main()
