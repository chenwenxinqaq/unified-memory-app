"""Local session log statistics with optional foreground Antigravity CLI quota lookup.

Reading status, scanning sessions, and MCP operations never launch the CLI.
The only live source is agy usage --json, explicitly enabled per machine.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple
import threading
import time

from library_paths import _try_lock, config_base_dir, global_state_dir, set_fd_mode, unlock_file

CONFIG_SCHEMA_VERSION = 4
CACHE_SCHEMA_VERSION = 2

DEFAULT_POLL_INTERVAL_SEC = 60
ALLOWED_POLL_INTERVALS = (0, 30, 60, 300)
DEFAULT_LOOKBACK_DAYS = 7
# 0 means all available local history.
ALLOWED_LOOKBACK_DAYS = (7, 30, 0)
DEFAULT_WARN_USED_PERCENT = 80
CRITICAL_USED_PERCENT = 95

PROVIDER_ORDER = ("codex", "antigravity", "claude", "deepseek")

PROVIDER_SPECS = {
    "codex": {
        "id": "codex",
        "display_name": "Codex",
        "source_label": "~/.codex/sessions/**/rollout-*.jsonl",
        "default_enabled": True,
    },
    "antigravity": {
        "id": "antigravity",
        "display_name": "Antigravity",
        "source_label": "~/.gemini/antigravity{,-cli,-ide}/brain/**/transcript.jsonl",
        "default_enabled": True,
    },
    "claude": {
        "id": "claude",
        "display_name": "Claude Code",
        "source_label": "~/.claude/projects/**/*.jsonl",
        "default_enabled": True,
    },
    "deepseek": {
        "id": "deepseek",
        "display_name": "DeepSeek Harness",
        "source_label": "~/.dsh/storages/session_projcache/sessions/*.json",
        "default_enabled": True,
    },
}


def quota_config_path(home=None) -> Path:
    return config_base_dir(home=home) / "agent_quota.json"


def quota_state_dir(home=None) -> Path:
    return global_state_dir(home=home) / "agent_quota"


def quota_cache_path(home=None) -> Path:
    return quota_state_dir(home=home) / "file_cache.json"


def quota_lock_path(name: str = "cache", home=None) -> Path:
    safe = "".join(ch for ch in str(name) if ch.isalnum() or ch in ("-", "_")) or "cache"
    return quota_state_dir(home=home) / "locks" / f"{safe}.lock"


def _resolved_home(home=None) -> Path:
    return Path(home).expanduser().resolve() if home else Path.home().resolve()


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def _atomic_write_json(path: Path, payload: dict) -> None:
    _ensure_private_dir(path.parent)
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, prefix=".quota-", suffix=".tmp") as tmp:
        set_fd_mode(tmp.fileno(), 0o600)
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _read_json_dict(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def _file_lock(lock_path: Path, *, timeout: float = 5.0):
    _ensure_private_dir(lock_path.parent)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        set_fd_mode(fd, 0o600)
        deadline = time.monotonic() + max(0.0, timeout)
        acquired = False
        while True:
            if _try_lock(fd):
                acquired = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.03)
        try:
            yield acquired
        finally:
            if acquired:
                unlock_file(fd)
    finally:
        os.close(fd)


def default_config() -> dict:
    return {
        "schema_version": CONFIG_SCHEMA_VERSION,
        "enabled": False,
        "agy_usage_enabled": False,
        "poll_interval_sec": DEFAULT_POLL_INTERVAL_SEC,
        "lookback_days": DEFAULT_LOOKBACK_DAYS,
        "warn_used_percent": DEFAULT_WARN_USED_PERCENT,
        "display_metric": "remaining",
        "providers": {
            pid: {"enabled": bool(spec["default_enabled"])}
            for pid, spec in PROVIDER_SPECS.items()
        },
    }


def normalize_config(raw: dict | None) -> dict:
    base = default_config()
    if not isinstance(raw, dict):
        return base
    base["enabled"] = bool(raw.get("enabled", False))
    base["agy_usage_enabled"] = raw.get("agy_usage_enabled") is True
    try:
        poll = int(raw.get("poll_interval_sec", DEFAULT_POLL_INTERVAL_SEC))
    except (TypeError, ValueError):
        poll = DEFAULT_POLL_INTERVAL_SEC
    base["poll_interval_sec"] = poll if poll in ALLOWED_POLL_INTERVALS else DEFAULT_POLL_INTERVAL_SEC
    try:
        days = int(raw.get("lookback_days", DEFAULT_LOOKBACK_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_LOOKBACK_DAYS
    base["lookback_days"] = days if days in ALLOWED_LOOKBACK_DAYS else DEFAULT_LOOKBACK_DAYS
    try:
        warn = int(raw.get("warn_used_percent", DEFAULT_WARN_USED_PERCENT))
    except (TypeError, ValueError):
        warn = DEFAULT_WARN_USED_PERCENT
    base["warn_used_percent"] = max(50, min(99, warn))
    metric = str(raw.get("display_metric") or "remaining").strip().lower()
    base["display_metric"] = metric if metric in ("remaining", "used") else "remaining"
    raw_providers = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
    for pid, spec in PROVIDER_SPECS.items():
        p_raw = raw_providers.get(pid)
        if isinstance(p_raw, dict):
            base["providers"][pid]["enabled"] = bool(p_raw.get("enabled", spec["default_enabled"]))
    return base


def load_config(home=None) -> dict:
    return normalize_config(_read_json_dict(quota_config_path(home=home)))


def save_config(cfg: dict, home=None) -> dict:
    normalized = normalize_config(cfg)
    _atomic_write_json(quota_config_path(home=home), normalized)
    return normalized


def update_config(
    *,
    enabled: bool | None = None,
    agy_usage_enabled: bool | None = None,
    poll_interval_sec: int | None = None,
    lookback_days: int | None = None,
    warn_used_percent: int | None = None,
    display_metric: str | None = None,
    providers: dict[str, bool] | None = None,
    home=None,
) -> dict:
    cfg = load_config(home=home)
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if agy_usage_enabled is not None:
        cfg["agy_usage_enabled"] = agy_usage_enabled
    if poll_interval_sec is not None:
        cfg["poll_interval_sec"] = int(poll_interval_sec)
    if lookback_days is not None:
        cfg["lookback_days"] = int(lookback_days)
    if warn_used_percent is not None:
        cfg["warn_used_percent"] = int(warn_used_percent)
    if display_metric is not None:
        cfg["display_metric"] = str(display_metric)
    if providers:
        for pid, flag in providers.items():
            if pid in cfg["providers"]:
                cfg["providers"][pid]["enabled"] = bool(flag)
    return save_config(cfg, home=home)


def clear_cache(home=None) -> bool:
    with _file_lock(quota_lock_path("cache", home=home)):
        # Cancel publication of an older lookup without waiting on the AGY process.
        _agy_cache_path(home).with_suffix(".pending").unlink(missing_ok=True)
        existed = False
        for path in (quota_cache_path(home=home), _agy_cache_path(home), quota_state_dir(home=home) / "snapshots.json"):
            if path.exists():
                existed = True
                path.unlink(missing_ok=True)
        return existed


clear_snapshots = clear_cache


def now_iso(now_dt: datetime | None = None) -> str:
    return (now_dt or datetime.now().astimezone()).isoformat(timespec="seconds")


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def parse_iso_epoch(value: str | None) -> float | None:
    dt = parse_iso_dt(value)
    return dt.timestamp() if dt is not None else None


def normalize_reset_at(value) -> str | None:
    if value is None or value == "" or value == 0:
        return None
    try:
        if isinstance(value, (int, float)):
            if value <= 0:
                return None
            ts = float(value) / 1000.0 if value > 10**12 else float(value)
            dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if text.isdigit():
                return normalize_reset_at(int(text))
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        else:
            return None
        if dt.timestamp() <= 0 or dt.year <= 1970:
            return None
        return dt.astimezone().isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return None


def format_plan_name(raw_plan: str | None) -> str | None:
    if not raw_plan or not isinstance(raw_plan, str):
        return None
    cleaned = raw_plan.strip()
    if not cleaned:
        return None
    known = {
        "prolite": "Pro Lite",
        "pro_lite": "Pro Lite",
        "pro": "Pro",
        "plus": "Plus",
        "team": "Team",
        "enterprise": "Enterprise",
        "free": "Free",
        "max": "Max",
    }
    return known.get(cleaned.lower(), cleaned.replace("_", " ").title())


def format_window_label(raw_label: str | None, duration_mins: int | None = None) -> tuple[str, str]:
    if duration_mins == 300:
        return "5h", "5 小时"
    if duration_mins == 10080:
        return "weekly", "每周"
    if duration_mins and duration_mins > 0:
        if duration_mins % 1440 == 0:
            days = duration_mins // 1440
            return f"{days}d", f"{days} 天"
        if duration_mins % 60 == 0:
            hours = duration_mins // 60
            return f"{hours}h", f"{hours} 小时"
        return f"{duration_mins}m", f"{duration_mins} 分钟"
    raw = str(raw_label or "").strip()
    low = raw.lower()
    if low in ("5h", "5hr", "five_hour", "primary"):
        return "5h", "5 小时"
    if low in ("weekly", "7d", "seven_day", "secondary"):
        return "weekly", "每周"
    return (low or "window"), (raw or "额度窗口")


def compute_severity(used_percent: float, warn_used_percent: int = DEFAULT_WARN_USED_PERCENT) -> str:
    if used_percent >= CRITICAL_USED_PERCENT:
        return "critical"
    if used_percent >= warn_used_percent:
        return "warn"
    return "ok"


def _empty_bucket() -> dict:
    return {
        "turns": 0,
        "input_tokens": 0,
        "uncached_input_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    }


def _add_counts(dst: dict, *, turns=0, input_tokens=0, uncached_input_tokens=0, cached_input_tokens=0,
                cache_write_tokens=0, output_tokens=0, reasoning_tokens=0, total_tokens=0) -> None:
    dst["turns"] += int(turns)
    dst["input_tokens"] += int(input_tokens)
    dst["uncached_input_tokens"] += int(uncached_input_tokens)
    dst["cached_input_tokens"] += int(cached_input_tokens)
    dst["cache_write_tokens"] += int(cache_write_tokens)
    dst["output_tokens"] += int(output_tokens)
    dst["reasoning_tokens"] += int(reasoning_tokens)
    dst["total_tokens"] += int(total_tokens)


def _merge_buckets(dst: dict, src: dict) -> None:
    _add_counts(
        dst,
        turns=src.get("turns", 0),
        input_tokens=src.get("input_tokens", 0),
        uncached_input_tokens=src.get("uncached_input_tokens", 0),
        cached_input_tokens=src.get("cached_input_tokens", 0),
        cache_write_tokens=src.get("cache_write_tokens", 0),
        output_tokens=src.get("output_tokens", 0),
        reasoning_tokens=src.get("reasoning_tokens", 0),
        total_tokens=src.get("total_tokens", 0),
    )


def _int_val(mapping: dict, key: str) -> int:
    val = mapping.get(key)
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    return 0


def _local_date_str(iso_ts: str | None, fallback_epoch: float) -> str:
    dt = parse_iso_dt(iso_ts)
    if dt is None:
        dt = datetime.fromtimestamp(fallback_epoch).astimezone()
    return dt.strftime("%Y-%m-%d")


def _extract_codex_rate_limit(rl: dict, observed_iso: str | None) -> dict | None:
    if not isinstance(rl, dict):
        return None
    windows = []
    for slot in ("primary", "secondary"):
        w = rl.get(slot)
        if not isinstance(w, dict):
            continue
        used = w.get("used_percent")
        if used is None:
            used = w.get("usedPercent")
        if not isinstance(used, (int, float)) or not 0 <= used <= 100:
            continue
        mins = w.get("window_minutes")
        if mins is None:
            mins = w.get("windowDurationMins")
        duration_mins = int(mins) if isinstance(mins, (int, float)) and mins > 0 else None
        wid, label = format_window_label(slot, duration_mins=duration_mins)
        used_pct = round(max(0.0, min(100.0, float(used))), 2)
        rem_pct = round(max(0.0, min(100.0, 100.0 - used_pct)), 2)
        windows.append({
            "id": wid,
            "label": label,
            "duration_mins": duration_mins,
            "remaining_percent": rem_pct,
            "used_percent": used_pct,
            "reset_at": normalize_reset_at(w.get("resets_at") or w.get("resetsAt")),
        })
    if not windows:
        return None
    limit_id = str(rl.get("limit_id") or rl.get("limitId") or "codex")
    return {
        "limit_id": limit_id,
        "group_name": "Codex" if limit_id.lower() == "codex" else limit_id,
        "plan": format_plan_name(rl.get("plan_type") or rl.get("planType")),
        "observed_at": observed_iso,
        "windows": windows,
    }


def parse_codex_rollout(path: Path) -> dict:
    """Parse one Codex rollout-*.jsonl file into daily token totals and latest local rate_limits."""
    stat = path.stat()
    daily: dict[str, dict] = {}
    daily_models: dict[str, dict[str, dict]] = {}
    current_model = "未标注模型"
    prev_total: dict | None = None
    latest_rl: dict | None = None
    latest_ts: str | None = None

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"turn_context"' not in line and '"token_count"' not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            ev_type = obj.get("type")
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue
            if ev_type == "turn_context":
                model = payload.get("model")
                if isinstance(model, str) and model.strip():
                    current_model = model.strip()
                continue
            if ev_type != "event_msg" or payload.get("type") != "token_count":
                continue

            ts = obj.get("timestamp") if isinstance(obj.get("timestamp"), str) else None
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts

            rl_parsed = _extract_codex_rate_limit(payload.get("rate_limits"), ts)
            if rl_parsed is not None:
                latest_rl = rl_parsed

            info = payload.get("info")
            if not isinstance(info, dict):
                continue
            tot = info.get("total_token_usage")
            last = info.get("last_token_usage")

            if isinstance(tot, dict):
                cur_tot = {
                    "input": _int_val(tot, "input_tokens"),
                    "cached": _int_val(tot, "cached_input_tokens"),
                    "cache_write": _int_val(tot, "cache_write_input_tokens"),
                    "output": _int_val(tot, "output_tokens"),
                    "reasoning": _int_val(tot, "reasoning_output_tokens"),
                    "total": _int_val(tot, "total_tokens"),
                }
                if prev_total is not None:
                    d_in = cur_tot["input"] - prev_total["input"]
                    d_cached = cur_tot["cached"] - prev_total["cached"]
                    d_cwrite = cur_tot["cache_write"] - prev_total["cache_write"]
                    d_out = cur_tot["output"] - prev_total["output"]
                    d_reason = cur_tot["reasoning"] - prev_total["reasoning"]
                    d_total = cur_tot["total"] - prev_total["total"]
                    if d_in == 0 and d_out == 0 and d_total == 0:
                        continue
                    if d_in < 0 or d_out < 0:
                        d_in = _int_val(last or {}, "input_tokens")
                        d_cached = _int_val(last or {}, "cached_input_tokens")
                        d_cwrite = _int_val(last or {}, "cache_write_input_tokens")
                        d_out = _int_val(last or {}, "output_tokens")
                        d_reason = _int_val(last or {}, "reasoning_output_tokens")
                else:
                    d_in = cur_tot["input"]
                    d_cached = cur_tot["cached"]
                    d_cwrite = cur_tot["cache_write"]
                    d_out = cur_tot["output"]
                    d_reason = cur_tot["reasoning"]
                prev_total = cur_tot
            elif isinstance(last, dict):
                d_in = _int_val(last, "input_tokens")
                d_cached = _int_val(last, "cached_input_tokens")
                d_cwrite = _int_val(last, "cache_write_input_tokens")
                d_out = _int_val(last, "output_tokens")
                d_reason = _int_val(last, "reasoning_output_tokens")
            else:
                continue

            if d_in <= 0 and d_out <= 0:
                continue
            d_cached = max(0, min(d_in, d_cached))
            d_uncached = max(0, d_in - d_cached)
            d_cwrite = max(0, d_cwrite)
            d_reason = max(0, d_reason)
            d_total = d_in + d_out

            day = _local_date_str(ts, stat.st_mtime)
            bucket = daily.setdefault(day, _empty_bucket())
            _add_counts(
                bucket,
                turns=1,
                input_tokens=d_in,
                uncached_input_tokens=d_uncached,
                cached_input_tokens=d_cached,
                cache_write_tokens=d_cwrite,
                output_tokens=d_out,
                reasoning_tokens=d_reason,
                total_tokens=d_total,
            )
            mbucket = daily_models.setdefault(day, {}).setdefault(current_model, _empty_bucket())
            _add_counts(
                mbucket,
                turns=1,
                input_tokens=d_in,
                uncached_input_tokens=d_uncached,
                cached_input_tokens=d_cached,
                cache_write_tokens=d_cwrite,
                output_tokens=d_out,
                reasoning_tokens=d_reason,
                total_tokens=d_total,
            )

    return {
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "latest_ts": latest_ts,
        "daily": daily,
        "daily_models": daily_models,
        "latest_rate_limit": latest_rl,
    }


def parse_antigravity_transcript(path: Path) -> dict:
    """Parse one Antigravity Desktop / CLI / IDE transcript.jsonl (deduplicated by step_index)."""
    stat = path.stat()
    by_step: dict[object, dict] = {}
    fallback_idx = 0
    latest_ts: str | None = None

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"input_tokens"' not in line and '"output_tokens"' not in line and '"cache_read_tokens"' not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            uncached_in = _int_val(obj, "input_tokens")
            cached_in = _int_val(obj, "cache_read_tokens")
            out_tok = _int_val(obj, "output_tokens")
            if uncached_in <= 0 and cached_in <= 0 and out_tok <= 0:
                continue
            step_key = obj.get("step_index")
            if step_key is None:
                fallback_idx += 1
                step_key = f"anon-{fallback_idx}"
            ts = obj.get("created_at") if isinstance(obj.get("created_at"), str) else None
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
            raw_model = obj.get("model")
            model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else "未标注模型"
            by_step[step_key] = {
                "ts": ts,
                "model": model,
                "uncached_in": uncached_in,
                "cached_in": cached_in,
                "out": out_tok,
            }

    daily: dict[str, dict] = {}
    daily_models: dict[str, dict[str, dict]] = {}
    for rec in by_step.values():
        day = _local_date_str(rec["ts"], stat.st_mtime)
        total_in = rec["uncached_in"] + rec["cached_in"]
        total = total_in + rec["out"]
        bucket = daily.setdefault(day, _empty_bucket())
        _add_counts(
            bucket,
            turns=1,
            input_tokens=total_in,
            uncached_input_tokens=rec["uncached_in"],
            cached_input_tokens=rec["cached_in"],
            output_tokens=rec["out"],
            total_tokens=total,
        )
        mbucket = daily_models.setdefault(day, {}).setdefault(rec["model"], _empty_bucket())
        _add_counts(
            mbucket,
            turns=1,
            input_tokens=total_in,
            uncached_input_tokens=rec["uncached_in"],
            cached_input_tokens=rec["cached_in"],
            output_tokens=rec["out"],
            total_tokens=total,
        )

    return {
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "latest_ts": latest_ts,
        "daily": daily,
        "daily_models": daily_models,
        "latest_rate_limit": None,
    }


def parse_claude_project_log(path: Path) -> dict:
    """Parse one Claude Code projects/**/*.jsonl (deduplicated by message.id)."""
    stat = path.stat()
    by_msg: dict[str, dict] = {}
    anon_idx = 0
    latest_ts: str | None = None

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"usage"' not in line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict):
                continue
            uncached_in = _int_val(usage, "input_tokens")
            cached_in = _int_val(usage, "cache_read_input_tokens")
            cache_write = _int_val(usage, "cache_creation_input_tokens")
            out_tok = _int_val(usage, "output_tokens")
            if uncached_in <= 0 and cached_in <= 0 and cache_write <= 0 and out_tok <= 0:
                continue

            msg_id = msg.get("id") or obj.get("requestId")
            if not isinstance(msg_id, str) or not msg_id.strip():
                anon_idx += 1
                msg_id = f"anon-{anon_idx}"
            ts = obj.get("timestamp") if isinstance(obj.get("timestamp"), str) else None
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
            raw_model = msg.get("model")
            model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else "未标注模型"

            prev = by_msg.get(msg_id)
            if prev is None:
                by_msg[msg_id] = {
                    "ts": ts,
                    "model": model,
                    "uncached_in": uncached_in,
                    "cached_in": cached_in,
                    "cache_write": cache_write,
                    "out": out_tok,
                }
            else:
                prev["ts"] = ts or prev["ts"]
                if model != "未标注模型":
                    prev["model"] = model
                prev["uncached_in"] = max(prev["uncached_in"], uncached_in)
                prev["cached_in"] = max(prev["cached_in"], cached_in)
                prev["cache_write"] = max(prev["cache_write"], cache_write)
                prev["out"] = max(prev["out"], out_tok)

    daily: dict[str, dict] = {}
    daily_models: dict[str, dict[str, dict]] = {}
    for rec in by_msg.values():
        day = _local_date_str(rec["ts"], stat.st_mtime)
        total_in = rec["uncached_in"] + rec["cached_in"] + rec["cache_write"]
        total = total_in + rec["out"]
        bucket = daily.setdefault(day, _empty_bucket())
        _add_counts(
            bucket,
            turns=1,
            input_tokens=total_in,
            uncached_input_tokens=rec["uncached_in"],
            cached_input_tokens=rec["cached_in"],
            cache_write_tokens=rec["cache_write"],
            output_tokens=rec["out"],
            total_tokens=total,
        )
        mbucket = daily_models.setdefault(day, {}).setdefault(rec["model"], _empty_bucket())
        _add_counts(
            mbucket,
            turns=1,
            input_tokens=total_in,
            uncached_input_tokens=rec["uncached_in"],
            cached_input_tokens=rec["cached_in"],
            cache_write_tokens=rec["cache_write"],
            output_tokens=rec["out"],
            total_tokens=total,
        )

    return {
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "latest_ts": latest_ts,
        "daily": daily,
        "daily_models": daily_models,
        "latest_rate_limit": None,
    }


def parse_deepseek_session_cache(path: Path) -> dict:
    """Parse one DeepSeek Harness ~/.dsh/storages/session_projcache/sessions/*.json file."""
    stat = path.stat()
    daily: dict[str, dict] = {}
    daily_models: dict[str, dict[str, dict]] = {}
    latest_ts: str | None = None

    raw = _read_json_dict(path)
    rec = raw.get("record") if isinstance(raw.get("record"), dict) else raw
    rows = rec.get("rows") if isinstance(rec.get("rows"), dict) else {}

    tu_val = (rows.get("tokenUsage") or {}).get("val") if isinstance(rows.get("tokenUsage"), dict) else None
    totals = tu_val.get("totals") if isinstance(tu_val, dict) else None
    if isinstance(totals, dict):
        uncached_in = _int_val(totals, "uncachedInputTokens")
        cached_in = _int_val(totals, "cacheReadTokens")
        cache_write = _int_val(totals, "cacheWriteTokens")
        out_tok = _int_val(totals, "outputTokens")
    else:
        uncached_in = cached_in = cache_write = out_tok = 0

    total_in = uncached_in + cached_in + cache_write
    total = total_in + out_tok

    stats_val = (rows.get("sessionStats") or {}).get("val") if isinstance(rows.get("sessionStats"), dict) else None
    turns = _int_val(stats_val, "steps") or _int_val(stats_val, "turns") if isinstance(stats_val, dict) else 0
    if total > 0 and turns <= 0:
        turns = 1

    ms_val = (rows.get("modelSelection") or {}).get("val") if isinstance(rows.get("modelSelection"), dict) else None
    last_used = ms_val.get("lastUsed") if isinstance(ms_val, dict) else None
    raw_model = last_used.get("model") if isinstance(last_used, dict) else None
    model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else "deepseek"

    tc_val = (rows.get("timeContext") or {}).get("val") if isinstance(rows.get("timeContext"), dict) else None
    slm_val = (rows.get("sessionListMetadata") or {}).get("val") if isinstance(rows.get("sessionListMetadata"), dict) else None
    ident = rec.get("identity") if isinstance(rec.get("identity"), dict) else {}

    ts_ms = None
    for cand in (
        tc_val.get("lastMessageTime") if isinstance(tc_val, dict) else None,
        slm_val.get("lastPromptAt") if isinstance(slm_val, dict) else None,
        ident.get("createdAt"),
    ):
        if isinstance(cand, (int, float)) and cand > 0:
            ts_ms = cand
            break

    if ts_ms:
        dt = datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=timezone.utc).astimezone()
        latest_ts = dt.isoformat(timespec="seconds")
        day = dt.strftime("%Y-%m-%d")
    else:
        dt = datetime.fromtimestamp(stat.st_mtime).astimezone()
        latest_ts = dt.isoformat(timespec="seconds")
        day = dt.strftime("%Y-%m-%d")

    if total > 0:
        bucket = daily.setdefault(day, _empty_bucket())
        _add_counts(
            bucket,
            turns=turns,
            input_tokens=total_in,
            uncached_input_tokens=uncached_in,
            cached_input_tokens=cached_in,
            cache_write_tokens=cache_write,
            output_tokens=out_tok,
            total_tokens=total,
        )
        mbucket = daily_models.setdefault(day, {}).setdefault(model, _empty_bucket())
        _add_counts(
            mbucket,
            turns=turns,
            input_tokens=total_in,
            uncached_input_tokens=uncached_in,
            cached_input_tokens=cached_in,
            cache_write_tokens=cache_write,
            output_tokens=out_tok,
            total_tokens=total,
        )

    return {
        "mtime_ns": stat.st_mtime_ns,
        "size": stat.st_size,
        "latest_ts": latest_ts,
        "daily": daily,
        "daily_models": daily_models,
        "latest_rate_limit": None,
    }


def detect_provider_local(provider: str, home=None) -> bool:
    base = _resolved_home(home)
    if provider == "codex":
        return (base / ".codex").is_dir()
    if provider == "antigravity":
        return any((base / ".gemini" / d).is_dir() for d in ("antigravity", "antigravity-cli", "antigravity-ide"))
    if provider == "claude":
        return (base / ".claude").is_dir()
    if provider == "deepseek":
        return (base / ".dsh").is_dir()
    return False


def _discover_provider_files(provider: str, *, home=None, cutoff_epoch: float) -> list[Path]:
    base = _resolved_home(home)
    files: list[Path] = []
    if provider == "codex":
        root = base / ".codex" / "sessions"
        if root.is_dir():
            for path in root.rglob("rollout-*.jsonl"):
                try:
                    if path.is_file() and (cutoff_epoch <= 0 or path.stat().st_mtime >= cutoff_epoch):
                        files.append(path)
                except OSError:
                    continue
    elif provider == "antigravity":
        # Scan Desktop (~/.gemini/antigravity), CLI (~/.gemini/antigravity-cli), and IDE (~/.gemini/antigravity-ide).
        seen_conv: set[str] = set()
        for folder in ("antigravity", "antigravity-cli", "antigravity-ide"):
            brain = base / ".gemini" / folder / "brain"
            if not brain.is_dir():
                continue
            try:
                for conv_dir in brain.iterdir():
                    if not conv_dir.is_dir():
                        continue
                    cand = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
                    try:
                        if cand.is_file() and (cutoff_epoch <= 0 or cand.stat().st_mtime >= cutoff_epoch):
                            key = f"{folder}/{conv_dir.name}"
                            if key not in seen_conv:
                                seen_conv.add(key)
                                files.append(cand)
                    except OSError:
                        continue
            except OSError:
                continue
    elif provider == "claude":
        root = base / ".claude" / "projects"
        if root.is_dir():
            for path in root.rglob("*.jsonl"):
                try:
                    if path.is_file() and (cutoff_epoch <= 0 or path.stat().st_mtime >= cutoff_epoch):
                        files.append(path)
                except OSError:
                    continue
    elif provider == "deepseek":
        root = base / ".dsh" / "storages" / "session_projcache" / "sessions"
        if root.is_dir():
            for path in root.glob("*.json"):
                try:
                    if path.is_file() and (cutoff_epoch <= 0 or path.stat().st_mtime >= cutoff_epoch):
                        files.append(path)
                except OSError:
                    continue
    return files


_PARSERS = {
    "codex": parse_codex_rollout,
    "antigravity": parse_antigravity_transcript,
    "claude": parse_claude_project_log,
    "deepseek": parse_deepseek_session_cache,
}


# Optional inputs are small, untrusted local exports. Do not copy the raw
# status line (which can contain account, session and workspace information).
_QUOTA_HELP = {
    "codex": "等待会话日志中的 rate_limits。",
    "antigravity": "会话日志只有 Token。可读取本地 usage 导出的模型组和额度窗口。",
    "claude": "会话日志只有 Token。可读取状态栏导出的 rate_limits。",
    "deepseek": "会话缓存只有 Token。可读取单独导入的 API 余额，余额不折算成百分比。",
}


def snapshot_path(provider, home=None):
    if provider not in PROVIDER_ORDER or provider == "codex":
        raise ValueError("Unsupported snapshot provider")
    return config_base_dir(home=home) / "quota" / (provider + ".json")


def _objects(value):
    return [x for x in value[:64] if isinstance(x, dict)] if isinstance(value, list) else []


def _window(key, used, reset):
    if type(used) not in (int, float) or not 0 <= used <= 100:
        return None
    wid, label = format_window_label(key)
    normalized = normalize_reset_at(reset)
    if reset not in (None, "", 0, "1970-01-01T00:00:00Z") and not normalized:
        return None
    return {"id": wid, "label": label, "duration_mins": {"5h": 300, "weekly": 10080}.get(wid),
            "used_percent": round(used, 2), "remaining_percent": round(100 - used, 2),
            "reset_at": normalized}


def _import_groups(pid, raw):
    groups = []
    if pid == "antigravity":
        cmd = raw.get("command")
        if isinstance(raw.get("quota"), dict) and cmd is None:
            # agy statusLine uses bucket IDs, without a reliable duration or model mapping.
            # Preserve the IDs instead of guessing from the active model or context window.
            for key, bucket in list(raw["quota"].items())[:64]:
                if not isinstance(bucket, dict) or bucket.get("disabled"):
                    continue
                frac = bucket.get("remaining_fraction")
                if type(frac) not in (int, float) or not 0 <= frac <= 1:
                    continue
                win = _window("quota", (1 - frac) * 100, bucket.get("reset_time"))
                if win:
                    win["label"] = str(key)[:64]
                    groups.append({"id": win["label"], "name": "Antigravity", "windows": [win]})
            return groups
        if not isinstance(cmd, dict) or cmd.get("name") != "usage" or raw.get("status", "SUCCESS") != "SUCCESS":
            return []
        if not isinstance(cmd.get("data"), dict):
            return []
        for idx, group in enumerate(_objects(cmd["data"].get("groups"))):
            windows = []
            for bucket in _objects(group.get("buckets")):
                frac = bucket.get("remaining_fraction")
                if bucket.get("disabled") or type(frac) not in (int, float) or not 0 <= frac <= 1:
                    continue
                key = bucket.get("window") or bucket.get("name")
                if not isinstance(key, str) or not key:
                    continue
                win = _window(key[:48], (1 - frac) * 100, bucket.get("reset_time"))
                if win:
                    windows.append(win)
            name = group.get("name")
            if windows and isinstance(name, str) and name.strip():
                groups.append({"id": str(idx), "name": name.strip()[:80], "windows": windows})
    if pid == "claude":
        limits = raw.get("rate_limits")
        windows = []
        for key in ("five_hour", "seven_day"):
            data = limits.get(key) if isinstance(limits, dict) else None
            if isinstance(data, dict):
                win = _window(key, data.get("used_percentage"), data.get("resets_at"))
                if win:
                    windows.append(win)
        if windows:
            groups.append({"id": pid, "name": "Claude Code", "windows": windows})
    return groups


# Keep the existing CLI text. The web client uses stable codes and treats file
# names, balances and labels from providers as data, never as translation keys.
_STATUS_TEXT = {
    "missing_quota": "缺额度快照", "missing_status": "缺状态栏快照", "missing_balance": "未导入余额",
    "expired": "快照已过期", "invalid": "快照无效", "query_failed": "查询失败", "waiting": "等待刷新",
    "not_recorded": "未记录额度", "reset_passed": "已过重置，待更新", "balance": "API 余额",
}
_HINT_TEXT = {
    "codex": _QUOTA_HELP["codex"],
    "expired": "本地快照时间异常或已超过 24 小时，等待更新。",
    "invalid": "快照无法读取或不含有效额度。",
    "agy_waiting": "额度页在前台时通过 agy usage --json 查询。",
    "agy_expired": "上次成功查询已超过 24 小时。",
    "agy_missing": "找不到 agy，请检查 Antigravity CLI 安装。",
    "agy_timeout": "AGY 查询超时。",
    "agy_failed": "AGY 查询失败，请检查 CLI 登录状态和网络。",
    "agy_invalid": "AGY 未返回有效额度，请检查 CLI 版本和账号。",
}


class _Notice(NamedTuple):
    status: str = ""
    hint: str = ""
    file: str = ""

    def legacy_text(self, provider, quota):
        status = _STATUS_TEXT.get(self.status, "")
        if self.status == "balance":
            status += " " + " / ".join(quota["balances"])
        hint = _HINT_TEXT.get(self.hint, "")
        if self.file:
            hint += _QUOTA_HELP[provider] + " 文件：" + self.file
        return status, hint


def _snapshot(pid, home, now_ts):
    path = snapshot_path(pid, home)
    file = str(path).replace(str(_resolved_home(home)) + "/", "~/", 1)
    missing = {"antigravity": "missing_quota", "claude": "missing_status", "deepseek": "missing_balance"}
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return None, _Notice(missing[pid], file=file)
        with path.open("rb") as f:
            observed = os.fstat(f.fileno()).st_mtime
            data = f.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            raise ValueError()
        raw = json.loads(data)
        if not isinstance(raw, dict):
            raise ValueError()
        if raw.get("observed_at") is not None:
            ts = parse_iso_epoch(raw["observed_at"])
            if ts is None or ts > now_ts + 300:
                raise ValueError()
            observed = min(observed, ts)
        if observed > now_ts + 300 or now_ts - observed > 86400:
            return None, _Notice("expired", "expired", file)
        groups = _import_groups(pid, raw)
        balances = []
        if pid == "deepseek":
            for entry in _objects(raw.get("balance_infos")):
                currency = entry.get("currency")
                value = entry.get("total_balance")
                if type(value) not in (str, float, int):
                    continue
                try:
                    amount = float(value)
                except (ValueError, OverflowError):
                    continue
                if currency in ("CNY", "USD") and math.isfinite(amount):
                    balances.append(f"{currency} {amount:,.2f}")
        if groups or balances:
            return {"source": "local_snapshot", "observed_at": normalize_reset_at(observed),
                    "plan": None, "groups": groups, "balances": balances}, _Notice("balance" if balances else "")
    except (OSError, ValueError, TypeError, OverflowError, AttributeError, RecursionError):
        pass
    return None, _Notice("invalid", "invalid", file)


AGY_INTERVAL = 15 * 60
AGY_MANUAL_COOLDOWN = 30
AGY_TIMEOUT = 25


def agy_enabled(cfg):
    return cfg["enabled"] and cfg["providers"]["antigravity"]["enabled"] and cfg["agy_usage_enabled"]


def _agy_cache_path(home):
    return quota_state_dir(home=home) / "agy_usage.json"


def _query_agy(home):
    """Only invoked by the foreground POST. Never log or cache the CLI envelope."""
    base = _resolved_home(home)
    # Finder-launched apps often lack ~/.local/bin in PATH. Ignore relative PATH entries.
    dirs = [p for p in os.get_exec_path() if os.path.isabs(p)]
    dirs.extend([str(base / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    exe = shutil.which("agy", path=os.pathsep.join(dirs))
    if not exe:
        return None, "missing"
    try:
        result = subprocess.run(
            [exe, "usage", "--json"], cwd=base, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=AGY_TIMEOUT,
            env={**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "true"},
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "failed"
    if result.returncode:
        return None, "failed"
    try:
        raw = json.loads(result.stdout)
        if isinstance(raw, dict) and not raw.get("num_turns") and isinstance(raw.get("command"), dict):
            groups = _import_groups("antigravity", raw)
            if groups:
                return groups, None
    except (ValueError, RecursionError, OverflowError):
        pass
    return None, "invalid"


def refresh_agy(*, manual=False, home=None):
    """Serialize across windows and managers, independently of local file scans."""
    if not agy_enabled(load_config(home)):
        return {"status": "disabled"}
    path = _agy_cache_path(home)
    with _file_lock(quota_lock_path("agy", home), timeout=0) as acquired:
        if not acquired:
            return {"status": "busy", "retry_after": 3}
        state = _read_json_dict(path)
        last = parse_iso_epoch(state.get("attempted_at"))
        age = time.time() - last if last is not None else None
        if age is not None and 0 <= age < (AGY_MANUAL_COOLDOWN if manual else AGY_INTERVAL):
            return {"status": "cached", "retry_after": math.ceil(AGY_INTERVAL - age)}
        # The AGY lock guarantees a single in-flight request across managers.
        # Never hold the local cache lock across the (potentially slow) query.
        pending = path.with_suffix(".pending")
        # Replace a stale marker after an interrupted process without following links.
        pending.unlink(missing_ok=True)
        pending.touch(mode=0o600, exist_ok=False)
        started = now_iso()
        try:
            groups, error = _query_agy(home)
            with _file_lock(quota_lock_path("cache", home)) as writable:
                if not pending.exists():
                    return {"status": "cleared", "retry_after": AGY_INTERVAL}
                if not agy_enabled(load_config(home)):
                    return {"status": "disabled"}
                if not writable:
                    return {"status": "failed", "retry_after": AGY_INTERVAL}
                # A failure may retain a previous reading only if it still exists.
                state = {"groups": groups, "observed_at": now_iso()} if groups else _read_json_dict(path)
                state.update(attempted_at=started, error=error)
                _atomic_write_json(path, state)
        finally:
            pending.unlink(missing_ok=True)
        elapsed = max(0, time.time() - parse_iso_epoch(started))
        return {"status": "failed" if error else "ok", "retry_after": max(1, math.ceil(AGY_INTERVAL - elapsed))}


def _agy_reading(state, now_ts):
    observed = parse_iso_epoch(state.get("observed_at"))
    error = "agy_" + state["error"] if state.get("error") in ("missing", "timeout", "failed", "invalid") else ""
    if observed is None:
        return None, _Notice("query_failed" if error else "waiting", error or "agy_waiting")
    if not -300 <= now_ts - observed <= 86400:
        return None, _Notice("expired", error or "agy_expired")
    groups = []
    for group in _objects(state.get("groups")):
        name = group.get("name")
        if not isinstance(name, str) or not name:
            continue
        windows = []
        for w in _objects(group.get("windows")):
            if not isinstance(w.get("id"), str):
                continue
            win = _window(w["id"], w.get("used_percent"), w.get("reset_at"))
            if win:
                windows.append(win)
        if windows:
            groups.append({"id": str(len(groups)), "name": name[:80], "windows": windows})
    if not groups:
        return None, _Notice("invalid", "agy_invalid")
    return {"source": "agy_cli", "groups": groups, "plan": None,
            "observed_at": state["observed_at"]}, _Notice(hint=error)


def _quota_for_provider(pid, latest, home, now_ts, warn_threshold, agy_state=None):
    if pid == "codex":
        if not latest:
            return None, _Notice("not_recorded", "codex")
        notice = _Notice()
        quota = {"source": "local_log", "observed_at": latest.get("observed_at"), "plan": latest.get("plan"),
                 "groups": [{"id": latest["limit_id"], "name": latest["group_name"],
                             "windows": latest["windows"]}]}
    else:
        if pid == "antigravity" and agy_state is not None:
            quota, notice = _agy_reading(agy_state, now_ts)
        else:
            quota, notice = _snapshot(pid, home, now_ts)
        if not quota:
            return None, notice
    active = []
    for group in quota["groups"]:
        for win in group["windows"]:
            reset = parse_iso_epoch(win.get("reset_at"))
            win["passed_reset"] = reset is not None and now_ts >= reset
            win["severity"] = "ok" if win["passed_reset"] else compute_severity(win["used_percent"], warn_threshold)
            if not win["passed_reset"]:
                active.append((group, win))
    if active:
        group, win = max(active, key=lambda pair: pair[1]["used_percent"])
        quota["tightest"] = dict(win, group=group["name"])
    elif not notice.status:
        notice = notice._replace(status="reset_passed")
    return quota, notice


class QuotaService:
    """Local-only session totals and independently refreshed quota snapshots."""

    def __init__(self, *, home=None):
        self.home = home
        self._lock = threading.RLock()

    def _load_cache(self) -> dict:
        raw = _read_json_dict(quota_cache_path(home=self.home))
        if raw.get("schema_version") != CACHE_SCHEMA_VERSION or not isinstance(raw.get("files"), dict):
            return {"schema_version": CACHE_SCHEMA_VERSION, "files": {}}
        return raw

    def _scan_incremental(self, cfg: dict, *, now_dt: datetime) -> tuple[dict, int, int]:
        """Incrementally parse only modified local log files within the configured window."""
        lookback = cfg["lookback_days"]
        # 0 means scan all available local history.
        cutoff_epoch = 0.0 if lookback == 0 else (now_dt - timedelta(days=max(lookback, 7) + 1)).timestamp()
        parsed_count = 0
        cached_count = 0

        with _file_lock(quota_lock_path("cache", home=self.home)):
            cache = self._load_cache()
            cache_files: dict[str, dict] = cache["files"]
            active_keys: set[str] = set()
            dirty = False

            for pid in PROVIDER_ORDER:
                if not cfg["enabled"] or not cfg["providers"].get(pid, {}).get("enabled"):
                    continue
                parser = _PARSERS[pid]
                for path in _discover_provider_files(pid, home=self.home, cutoff_epoch=cutoff_epoch):
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    key = f"{pid}:{path}"
                    active_keys.add(key)
                    existing = cache_files.get(key)
                    if (
                        isinstance(existing, dict)
                        and existing.get("mtime_ns") == st.st_mtime_ns
                        and existing.get("size") == st.st_size
                    ):
                        cached_count += 1
                        continue
                    try:
                        cache_files[key] = parser(path)
                        parsed_count += 1
                        dirty = True
                    except OSError:
                        continue

            # Keep cached entries for existing files so switching 30d -> 7d -> 30d stays instant.
            missing_keys = [k for k in cache_files if k not in active_keys and not Path(k.split(":", 1)[1]).exists()]
            if missing_keys:
                for k in missing_keys:
                    cache_files.pop(k, None)
                dirty = True

            if dirty:
                cache["updated_at"] = now_iso(now_dt)
                _atomic_write_json(quota_cache_path(home=self.home), cache)

            return cache_files, parsed_count, cached_count

    def trigger_refresh(self, providers=None, *, manual: bool = True, force: bool = False, wait: bool = False) -> dict:
        cfg = load_config(home=self.home)
        if not cfg["enabled"] and not force:
            return {"started": [], "parsed": 0, "cached": 0, "reason": "disabled"}
        now_dt = datetime.now().astimezone()
        _, parsed, cached = self._scan_incremental(cfg, now_dt=now_dt)
        return {
            "started": [p for p in PROVIDER_ORDER if cfg["providers"].get(p, {}).get("enabled")],
            "parsed": parsed,
            "cached": cached,
        }

    def web_payload(self, *, scan: bool) -> dict:
        """One projection for the first GET and every POST. Keep the CLI schema intact."""
        data = self.status_payload(scan=scan, chart_period=True, include_notices=True)
        badge = _alert_badge(data["providers"]) if data["config"]["enabled"] else None
        data["alert_badge"] = {"count": badge[0], "tone": badge[1]} if badge else None
        data["options"] = {"lookback_days": list(ALLOWED_LOOKBACK_DAYS),
                           "poll_intervals": list(ALLOWED_POLL_INTERVALS),
                           "provider_order": list(PROVIDER_ORDER)}
        return data

    def status_payload(self, *, now_dt: datetime | None = None, scan: bool = True,
                       chart_period: bool = False, include_notices: bool = False) -> dict:
        now_dt = now_dt or datetime.now().astimezone()
        now_ts = now_dt.timestamp()
        cfg = load_config(home=self.home)
        days = cfg["lookback_days"]  # 7, 30, or 0 (all)
        warn_threshold = cfg["warn_used_percent"]

        today_key = now_dt.strftime("%Y-%m-%d")
        date_set = (
            None
            if days == 0
            else {(now_dt - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(days - 1, -1, -1)}
        )
        trend_days = 7
        trend_keys = [(now_dt - timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(trend_days - 1, -1, -1)]
        trend_set = set(trend_keys)

        parsed_count = 0
        cached_count = 0
        if cfg["enabled"] and scan:
            cache_files, parsed_count, cached_count = self._scan_incremental(cfg, now_dt=now_dt)
        else:
            cache_files = self._load_cache()["files"]

        agy_state = _read_json_dict(_agy_cache_path(self.home)) if agy_enabled(cfg) else None
        provider_rows = []
        total_today = _empty_bucket()
        total_period = _empty_bucket()
        combined_daily = {d: {"date": d[5:], "iso_date": d, "total_tokens": 0, "by_provider": {}} for d in trend_keys}
        # Preserve daily_trend for the CLI. The manager can also ask for the selected
        # window, using the same pass over the already-parsed local token counts.
        chart = None
        if chart_period and days != trend_days:
            chart = {d: {"date": d[5:], "iso_date": d, "total_tokens": 0, "by_provider": {}}
                     for d in (date_set or ())}
        tightest = None
        active_providers = 0
        enabled_count = 0

        for pid in PROVIDER_ORDER:
            spec = PROVIDER_SPECS[pid]
            p_enabled = bool(cfg["providers"].get(pid, {}).get("enabled", False))
            detected = detect_provider_local(pid, home=self.home)

            p_today = _empty_bucket()
            p_period = _empty_bucket()
            p_models: dict[str, dict] = {}
            sessions_today = 0
            sessions_period = 0
            latest_activity_ts: str | None = None
            latest_rl: dict | None = None
            latest_rl_ts: str | None = None

            prefix = f"{pid}:"
            if cfg["enabled"] and p_enabled:
                enabled_count += 1
                for key, rec in cache_files.items():
                    if not key.startswith(prefix) or not isinstance(rec, dict):
                        continue
                    rec_daily = rec.get("daily") or {}
                    rec_models = rec.get("daily_models") or {}
                    has_today = False
                    has_period = False
                    for day, counts in rec_daily.items():
                        if not isinstance(counts, dict):
                            continue
                        if date_set is not None and day not in date_set:
                            continue
                        if counts.get("total_tokens", 0) > 0:
                            has_period = True
                            if day == today_key:
                                has_today = True
                        _merge_buckets(p_period, counts)
                        if chart is not None:
                            # A month is a single category for the unbounded window.
                            # Date keys originate from parser output, never session text.
                            bucket = day if days else day[:7]
                            if bucket not in chart:
                                chart[bucket] = {"date": bucket, "iso_date": bucket, "total_tokens": 0,
                                                 "by_provider": {}}
                            chunk = chart[bucket]
                            amount = int(counts.get("total_tokens", 0))
                            chunk["total_tokens"] += amount
                            chunk["by_provider"][pid] = chunk["by_provider"].get(pid, 0) + amount
                        if day in trend_set:
                            combined_daily[day]["total_tokens"] += int(counts.get("total_tokens", 0))
                            combined_daily[day]["by_provider"][pid] = (
                                combined_daily[day]["by_provider"].get(pid, 0) + int(counts.get("total_tokens", 0))
                            )
                        if day == today_key:
                            _merge_buckets(p_today, counts)
                    for day, m_map in rec_models.items():
                        if not isinstance(m_map, dict):
                            continue
                        if date_set is not None and day not in date_set:
                            continue
                        for m_name, m_counts in m_map.items():
                            if not isinstance(m_counts, dict):
                                continue
                            _merge_buckets(p_models.setdefault(m_name, _empty_bucket()), m_counts)
                    if has_today:
                        sessions_today += 1
                    if has_period:
                        sessions_period += 1
                    lts = rec.get("latest_ts")
                    if has_period and isinstance(lts, str) and (latest_activity_ts is None or lts > latest_activity_ts):
                        latest_activity_ts = lts
                    rl = rec.get("latest_rate_limit")
                    if isinstance(rl, dict):
                        rl_ts = rl.get("observed_at") or lts or ""
                        if latest_rl is None or (parse_iso_epoch(rl_ts) or 0) >= (parse_iso_epoch(latest_rl_ts) or 0):
                            latest_rl = rl
                            latest_rl_ts = rl_ts

            _merge_buckets(total_today, p_today)
            _merge_buckets(total_period, p_period)

            quota_block, notice = None, _Notice()
            row_severity = "ok"
            if cfg["enabled"] and p_enabled:
                quota_block, notice = _quota_for_provider(
                    pid, latest_rl, self.home, now_ts, warn_threshold, agy_state)
                detected = detected or bool(quota_block) or (pid == "antigravity" and agy_state is not None)
                focus = (quota_block or {}).get("tightest")
                if focus:
                    row_severity = focus["severity"]
                    if tightest is None or focus["used_percent"] > tightest["used_percent"]:
                        tightest = dict(focus, provider=pid, display_name=spec["display_name"], window=focus["label"])

            if not cfg["enabled"] or not p_enabled:
                status = "disabled"
            elif not detected:
                status = "not_installed"
            elif p_period["total_tokens"] > 0 or quota_block is not None:
                status = "ok"
                active_providers += 1
            else:
                status = "idle"

            models_sorted = [
                {"model": m_name, **m_counts}
                for m_name, m_counts in sorted(p_models.items(), key=lambda kv: -kv[1]["total_tokens"])
            ]
            cache_rate = (
                round(p_period["cached_input_tokens"] / p_period["input_tokens"], 4)
                if p_period["input_tokens"] > 0
                else None
            )

            quota_status, quota_hint = notice.legacy_text(pid, quota_block)
            provider_rows.append({
                "provider": pid,
                "display_name": spec["display_name"],
                "source_label": spec["source_label"],
                "has_local_quota": bool(quota_block),
                "quota_hint": quota_hint,
                "quota_status": quota_status,
                **({"notice": notice._asdict()} if include_notices else {}),
                "enabled": p_enabled,
                "detected": detected,
                "status": status,
                "severity": row_severity,
                "latest_activity_at": latest_activity_ts,
                "sessions_today": sessions_today,
                "sessions_period": sessions_period,
                "cache_hit_rate": cache_rate,
                "today": p_today,
                "period": p_period,
                "by_model": models_sorted[:8],
                "quota": quota_block,
            })

        def _sort_key(item):
            if not cfg["enabled"] or not item["enabled"]:
                return (3, 0, PROVIDER_ORDER.index(item["provider"]))
            if item["status"] == "ok":
                return (0, -item["period"]["total_tokens"], PROVIDER_ORDER.index(item["provider"]))
            if item["status"] == "idle":
                return (1, 0, PROVIDER_ORDER.index(item["provider"]))
            return (2, 0, PROVIDER_ORDER.index(item["provider"]))

        provider_rows.sort(key=_sort_key)

        period_cache_rate = (
            round(total_period["cached_input_tokens"] / total_period["input_tokens"], 4)
            if total_period["input_tokens"] > 0
            else None
        )

        return {
            "schema_version": CACHE_SCHEMA_VERSION,
            "mode": "local_with_agy" if agy_state is not None else "local_only",
            "server_time": now_iso(now_dt),
            "config": cfg,
            "any_refreshing": False,
            "scan": {"parsed_files": parsed_count, "cached_files": cached_count},
            "summary": {
                "enabled_count": enabled_count,
                "active_count": active_providers,
                "today_tokens": total_today["total_tokens"],
                "today_turns": total_today["turns"],
                "period_tokens": total_period["total_tokens"],
                "period_turns": total_period["turns"],
                "period_input_tokens": total_period["input_tokens"],
                "period_cached_input_tokens": total_period["cached_input_tokens"],
                "period_output_tokens": total_period["output_tokens"],
                "period_cache_hit_rate": period_cache_rate,
                "tightest_quota": tightest,
            },
            "trend_days": trend_days,
            "daily_trend": [combined_daily[d] for d in trend_keys],
            **({"period_trend": [chart[d] for d in sorted(chart)]} if chart is not None else {}),
            "providers": provider_rows,
        }


def _alert_badge(rows) -> tuple[int, str] | None:
    hits = [row["severity"] for row in rows if row["severity"] in ("warn", "critical")]
    return (len(hits), "danger" if "critical" in hits else "warn") if hits else None


def sidebar_alert_badge(home=None) -> tuple[int, str] | None:
    """No session scans. Share window expiry and warning policy with the main view."""
    try:
        if not load_config(home=home)["enabled"]:
            return None
        rows = QuotaService(home=home).status_payload(scan=False)["providers"]
        return _alert_badge(rows)
    except (OSError, ValueError, KeyError, TypeError):
        return None
