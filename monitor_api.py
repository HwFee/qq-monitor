#!/usr/bin/env python3
"""qq_monitor 的本地封装接口。"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import qq_monitor


@dataclass
class MonitorPaths:
    project_dir: Path
    script_file: Path
    json_export_dir: Path
    state_file: Path


class QQMonitorAPI:
    """提供本地调用接口，不依赖服务器上传。"""

    def __init__(self, project_dir: str | Path | None = None):
        base = Path(project_dir) if project_dir else Path(__file__).resolve().parent
        self.paths = MonitorPaths(
            project_dir=base,
            script_file=base / "qq_monitor.py",
            json_export_dir=base / "message_exports_json",
            state_file=Path(qq_monitor.STATE_FILE),
        )

    def run_local(self, backfill_days: int = 7) -> int:
        """本地运行主流程（不上传服务器）。"""
        cmd = [
            sys.executable,
            str(self.paths.script_file),
            "--local-only",
            "--backfill-days",
            str(backfill_days),
        ]
        return subprocess.run(cmd, cwd=str(self.paths.project_dir)).returncode

    def list_tracked_groups(self) -> list[str]:
        return qq_monitor.load_tracked_groups()

    def extract_group_recent(self, group_id: str, days: int = 30, limit: int = 10) -> list[dict[str, Any]]:
        """提取某个群最近消息（基于已解密临时库）。"""
        state = qq_monitor.load_state()
        plain_db = state.get("msg_db_plain")
        if not plain_db:
            return []

        msgs = qq_monitor.fetch_messages_since_v2(
            plain_db,
            [group_id],
            datetime.now() - timedelta(days=days),
        )
        msgs.sort(key=lambda x: x.get("time", ""))
        return msgs[-limit:]

    def save_group_recent_json(self, group_id: str, days: int = 30, limit: int = 10) -> Path:
        data = self.extract_group_recent(group_id, days=days, limit=limit)
        self.paths.json_export_dir.mkdir(parents=True, exist_ok=True)
        out = self.paths.json_export_dir / f"group_{group_id}_recent_{limit}.json"
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return out
