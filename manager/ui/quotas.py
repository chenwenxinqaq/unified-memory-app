"""Compact Agent Usage view (Codex, Antigravity, Claude Code, DeepSeek Harness).

Single-screen scannable overview with inline expandable per-model details.
Strict CSP compliance: zero inline style attributes (uses native <progress> and .quota-h0..20).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from html import escape
import math
import json
import time

import agent_quota
from markdown_render import hidden, query


def _fixed(value: float, digits: int = 1) -> str:
    """Match quota.js Number.toFixed, including ties on the actual binary float."""
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        return f"{Decimal.from_float(float(value)):.{digits}f}"


def format_tokens(count: int) -> str:
    n = max(0, int(count or 0))
    if n >= 1_000_000_000:
        return _fixed(n / 1_000_000_000, 2) + "B"
    if n >= 1_000_000:
        return _fixed(n / 1_000_000, 2) + "M"
    if n >= 10_000:
        return _fixed(n / 1_000) + "K"
    return f"{n:,}"


def _format_pct(val: float) -> str:
    return _fixed(val).removesuffix(".0") + "%"


def _quota_percent(window: dict | None, metric: str) -> float | None:
    value = window.get(metric + "_percent") if window else None
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _quota_label(value: float | None, metric: str) -> str:
    if value is None:
        return "—"
    return ("已用 " if metric == "used" else "剩余 ") + _format_pct(value)


def _window_label(days: int) -> str:
    if days == 0:
        return "全部"
    return f"近 {days} 天"


def _relative_past_zh(iso_ts: str | None, now_ts: float | None = None) -> str:
    if not iso_ts:
        return "无记录"
    epoch = agent_quota.parse_iso_epoch(iso_ts)
    if epoch is None:
        return "无记录"
    diff = max(0, int((now_ts or time.time()) - epoch))
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{diff // 60} 分钟前"
    if diff < 86400:
        return f"{diff // 3600} 小时前"
    return f"{diff // 86400} 天前"


def format_reset_short(iso_ts: str | None, *, passed_reset: bool = False, now_ts: float | None = None) -> tuple[str, str]:
    if not iso_ts:
        return "", ""
    epoch = agent_quota.parse_iso_epoch(iso_ts)
    if epoch is None:
        return "", ""
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return "", ""
    short_dt = dt.strftime("%m-%d %H:%M")
    full_dt = f"{dt.strftime('%Y-%m-%d %H:%M')} 重置"
    diff = epoch - (now_ts or time.time())
    if passed_reset or diff <= 0:
        return "已过重置", f"已过重置时间（{short_dt}），待下次对话更新"
    mins = int(math.ceil(diff / 60.0))
    if mins < 60:
        return f"{mins}m后重置", full_dt
    if mins < 1440:
        return f"{mins // 60}h后重置", full_dt
    return f"{mins // 1440}d后重置", full_dt


def _poll_label(poll_sec: int) -> str:
    return {
        0: "仅手动",
        30: "30 秒轮询",
        60: "60 秒轮询",
        300: "5 分钟轮询",
    }.get(poll_sec, f"{poll_sec} 秒轮询")


def _render_agent_row(item: dict, *, days: int, metric: str, now_ts: float) -> str:
    pid = item["provider"]
    enabled = bool(item.get("enabled"))
    today = item["today"]
    period = item["period"]
    quota = item.get("quota")
    plan_html = f'<span class="quota-plan-tag">{escape(quota["plan"])}</span>' if (quota and quota.get("plan")) else ""

    cache_pct = "—" if item.get("cache_hit_rate") is None else _fixed(item["cache_hit_rate"] * 100, 0) + "%"
    today_txt = format_tokens(today["total_tokens"]) if today["total_tokens"] else "0"
    period_txt = format_tokens(period["total_tokens"]) if period["total_tokens"] else "0"

    # Rightmost column: tightest current window, or crisp activity/status pill.
    w = quota.get("tightest") if quota else None
    percent = _quota_percent(w, metric)
    if not enabled:
        right_html = '<span class="quota-dim">已关闭</span>'
    elif item["status"] == "not_installed":
        right_html = '<span class="quota-dim">未检测到</span>'
    elif percent is not None:
        sev = w.get("severity", "ok")
        passed = bool(w.get("passed_reset"))
        bar_w = max(0.0, min(100.0, percent))
        pct_txt = ("用 " if metric == "used" else "剩 ") + _format_pct(percent)
        rst_short, rst_title = format_reset_short(w.get("reset_at"), passed_reset=passed, now_ts=now_ts)
        rst_html = f'<small title="{escape(rst_title)}">{escape(rst_short)}</small>' if rst_short else ""
        right_html = (
            f'<span class="quota-inline-bar quota-sev-{escape(sev)}{" is-passed" if passed else ""}" '
            f'      title="{escape(w["group"])} · {escape(w["label"])} · {escape(rst_title)}">'
            f'  <progress class="quota-progress quota-fill-{escape(sev)}" aria-label="{escape(item["display_name"])} · {escape(pct_txt)}" max="100" value="{_fixed(bar_w)}"></progress>'
            f'  <b>{escape(pct_txt)}</b>{rst_html}'
            f'</span>'
        )
    else:
        right_html = (f'<span class="quota-dim" title="{escape(item["quota_hint"])}">'
                      f'{escape(item.get("quota_status") or "—")}</span>')

    # Expandable detail body (hidden by default so all 4 agents stay on one screen).
    detail_parts = []
    if not enabled:
        detail_parts.append(f'<p class="quota-detail-meta">未启用 · 日志：<code>{escape(item.get("source_label", ""))}</code></p>')
    elif item["status"] == "not_installed":
        detail_parts.append(f'<p class="quota-detail-meta">本机未检测到目录：<code>{escape(item.get("source_label", ""))}</code></p>')
    else:
        if quota:
            when = _relative_past_zh(quota.get("observed_at"), now_ts)
            source = "AGY CLI 账号" if quota["source"] == "agy_cli" else "额度快照"
            detail_parts.append(f'<p class="quota-detail-meta">{source} · {escape(when)}更新</p>')
            if item["quota_hint"]:
                detail_parts.append(f'<p class="quota-detail-meta">{escape(item["quota_hint"])}</p>')
            for group in quota["groups"]:
                for w in group["windows"]:
                    _, reset = format_reset_short(w.get("reset_at"), now_ts=now_ts)
                    pct = _quota_label(_quota_percent(w, metric), metric)
                    value = "已过重置，待更新" if w["passed_reset"] else pct
                    detail_parts.append(
                        f'<div class="quota-detail-strip"><span>{escape(group["name"])} · {escape(w["label"])}</span>'
                        f'<b>{escape(value)}</b><span>{escape(reset if not w["passed_reset"] else "")}</span></div>')
        else:
            detail_parts.append(f'<p class="quota-detail-meta">{escape(item["quota_hint"])}</p>')
        detail_parts.append(f'<p class="quota-detail-meta">最近活动 · {escape(_relative_past_zh(item.get("latest_activity_at"), now_ts))}</p>')
        detail_parts.append(
            f'<div class="quota-detail-strip">'
            f'  <span>输入 <b>{escape(format_tokens(period["input_tokens"]))}</b></span>'
            f'  <span>缓存命中 <b>{escape(format_tokens(period["cached_input_tokens"]))}</b></span>'
            f'  <span>输出 <b>{escape(format_tokens(period["output_tokens"]))}</b></span>'
            f'  <span>共 <b>{period["turns"]}</b> 轮 · <b>{item["sessions_period"]}</b> 会话</span>'
            f'  <span class="quota-detail-src"><code>{escape(item.get("source_label", ""))}</code></span>'
            f'</div>'
        )
        models = item.get("by_model") or []
        if models:
            m_rows = []
            for m in models:
                m_in = int(m.get("input_tokens", 0))
                m_c = _fixed(m.get("cached_input_tokens", 0) * 100 / m_in, 0) + "%" if m_in > 0 else "—"
                m_rows.append(
                    f'<tr><td><code>{escape(m["model"])}</code></td>'
                    f'<td>{m["turns"]}</td>'
                    f'<td title="{m["total_tokens"]:,}">{escape(format_tokens(m["total_tokens"]))}</td>'
                    f'<td>{escape(format_tokens(m["output_tokens"]))}</td>'
                    f'<td>{escape(m_c)}</td></tr>'
                )
            detail_parts.append(
                '<table class="usage-table quota-model-table">'
                '<thead><tr><th>模型</th><th>轮次</th><th>总 Token</th><th>输出</th><th>缓存</th></tr></thead>'
                f'<tbody>{"".join(m_rows)}</tbody></table>'
            )
        else:
            detail_parts.append(f'<p class="quota-detail-meta">{escape(_window_label(days))}暂无本地对话记录。</p>')

    row_cls = "quota-row"
    if not enabled or item["status"] == "not_installed":
        row_cls += " is-muted"
    elif item.get("severity") == "critical":
        row_cls += " is-critical"
    elif item.get("severity") == "warn":
        row_cls += " is-warn"

    return (
        f'<details class="{row_cls}" data-quota-row="{escape(pid)}">'
        f'  <summary class="quota-row-summary">'
        f'    <span class="qr-name"><strong>{escape(item["display_name"])}</strong>{plan_html}</span>'
        f'    <span class="qr-num" title="今日 {today["total_tokens"]:,} tokens ({today["turns"]} 轮)">{escape(today_txt)}</span>'
        f'    <span class="qr-num qr-strong" data-period="{escape(_window_label(days))}" title="{escape(_window_label(days))} {period["total_tokens"]:,} tokens">{escape(period_txt)}</span>'
        f'    <span class="qr-num qr-dim">{escape(cache_pct)}</span>'
        f'    <span class="qr-status">{right_html}</span>'
        f'  </summary>'
        f'  <div class="quota-row-detail">{"".join(detail_parts)}</div>'
        f'</details>'
    )


def _render_daily_trend(daily_trend: list[dict], trend_days: int) -> str:
    if not daily_trend:
        return ""
    peak = max((int(d.get("total_tokens", 0)) for d in daily_trend), default=0)
    total = sum(int(d.get("total_tokens", 0)) for d in daily_trend)
    cols = []
    for d in daily_trend:
        toks = int(d.get("total_tokens", 0))
        step = max(1, min(20, round(toks * 20 / peak))) if peak and toks > 0 else 0
        by_p = d.get("by_provider") or {}
        parts = [f"{agent_quota.PROVIDER_SPECS[p]['display_name']} {format_tokens(v)}"
                 for p, v in sorted(by_p.items(), key=lambda kv: -kv[1]) if p in agent_quota.PROVIDER_SPECS and v > 0]
        tip = f'{d.get("iso_date", "")}：{format_tokens(toks)}' + (f'（{" · ".join(parts)}）' if parts else "")
        cols.append(
            f'<div class="quota-trend-col" title="{escape(tip)}">'
            f'  <div class="quota-trend-bar-wrap"><span class="quota-trend-bar quota-h{step}"></span></div>'
            f'  <span class="quota-trend-val">{escape(format_tokens(toks) if toks else "")}</span>'
            f'  <span class="quota-trend-day">{escape(d.get("date", ""))}</span>'
            f'</div>'
        )
    return (
        f'<section class="quota-trend-box" aria-label="近 {trend_days} 天合计 Token 趋势">'
        f'  <div class="quota-section-head">'
        f'    <h2>近 {trend_days} 天趋势</h2>'
        f'    <span>合计 {escape(format_tokens(total))}</span>'
        f'  </div>'
        f'  <div class="quota-trend-grid">{"".join(cols)}</div>'
        f'</section>'
    )


def _agy_toggle(cfg):
    checked = " checked" if cfg["agy_usage_enabled"] else ""
    return (
        '<label class="quota-check-row">'
        f'<input type="checkbox" name="agy_usage_enabled" value="1"{checked}>'
        '<span><strong>联网查询 Antigravity 额度</strong>'
        '<small>用量页在前台时每 15 分钟运行 agy usage --json，读取 CLI 当前账号。</small></span></label>'
    )


def _render_opt_in_view(data: dict, *, token: str, key: str) -> str:
    checks = []
    for item in data["providers"]:
        pid = item["provider"]
        detected_txt = "已检测到" if item.get("detected") else "未检测到"
        checked = " checked" if item.get("detected") else ""
        checks.append(
            f'<label class="quota-check-row">'
            f'  <input type="checkbox" name="provider_{escape(pid)}" value="1"{checked}>'
            f'  <span><strong>{escape(item["display_name"])}</strong>'
            f'  <small>{detected_txt} · <code>{escape(item["source_label"])}</code></small></span>'
            f'</label>'
        )
    return f"""
    <section class="quotas-page quotas-optin" id="quotas-root" data-enabled="0" data-csrf="{escape(token)}" data-library="{escape(key)}">
      <div class="ops-callout ops-callout-info quota-intro-card">
        <div class="ops-callout-head">
          <div>
            <strong>查看各 Agent 用量</strong>
            <p>默认只读本机日志和额度快照。可单独开启 Antigravity 联网查询。用量数据不写入记忆库或同步仓库。</p>
          </div>
        </div>
        <form class="quota-enable-form" method="post" action="/api/quotas/config">
          {hidden("csrf", token)}{hidden("library", key)}{hidden("enabled", "1")}{hidden("providers_present", "1")}
          {hidden("poll_interval_sec", str(data["config"]["poll_interval_sec"]))}
          {hidden("lookback_days", str(data["config"]["lookback_days"]))}
          {hidden("warn_used_percent", str(data["config"]["warn_used_percent"]))}
          {hidden("display_metric", data["config"]["display_metric"])}
          <fieldset class="quota-check-group">
            <legend>选择统计的本机 Agent</legend>
            {"".join(checks)}
          </fieldset>
          {_agy_toggle(data["config"])}
          <div class="quota-enable-actions">
            <button class="btn btn-primary" type="submit">启用统计</button>
          </div>
        </form>
      </div>
    </section>"""


def _plan_view(quota):
    """Initial view needs only the values displayed on screen, never the provider logs."""
    if not quota:
        return None
    fields = ("label", "remaining_percent", "used_percent", "passed_reset", "reset_at", "severity")
    return {
        "source": quota.get("source"),
        "observed_at": quota.get("observed_at"),
        "plan": quota.get("plan"),
        "groups": [
            {"name": group["name"], "windows": [
                {key: window.get(key) for key in fields} for window in group["windows"]
            ]} for group in quota["groups"]
        ],
    }


def render_quotas_panel(key: str, token: str, *, service=None, agent_home=None) -> str:
    svc = service if service is not None else agent_quota.QuotaService(home=agent_home)
    data = svc.status_payload(chart_period=True, scan=True)
    cfg = data["config"]
    if not cfg["enabled"]:
        return _render_opt_in_view(data, token=token, key=key)

    now_ts = time.time()
    summary = data["summary"]
    days = cfg["lookback_days"]
    metric = cfg["display_metric"]
    w_label = _window_label(days)

    tight = summary.get("tightest_quota") or {}
    percent = _quota_percent(tight, metric)
    tight_meter = f' data-percent="{_fixed(percent)}"' if percent is not None else ""
    t_val = _quota_label(percent, metric)
    parts = (tight[k] for k in ("display_name", "group", "window") if tight.get(k))
    t_sub = " · ".join(dict.fromkeys(parts)) or "暂无本地套餐记录"
    t_cls = "quota-kpi"
    if percent is not None:
        t_cls += f" quota-stat-{escape(tight.get('severity') or 'ok')}"

    cache_rate = summary.get("period_cache_hit_rate")
    cache_percent = _fixed(cache_rate * 100) if cache_rate is not None else None
    cache_val = f"{cache_percent}%" if cache_percent is not None else "—"
    cache_meter = f' data-percent="{cache_percent}"' if cache_percent is not None else ""

    range_btns = []
    for d_val in agent_quota.ALLOWED_LOOKBACK_DAYS:
        active = " is-active" if days == d_val else ""
        range_label = f"统计近 {d_val} 天" if d_val else "全部时间"
        range_btns.append(
            f'<form class="quota-inline-form" method="post" action="/api/quotas/config" data-quota-range-form="{d_val}">'
            f'{hidden("csrf", token)}{hidden("library", key)}{hidden("enabled", "1")}{hidden("lookback_days", str(d_val))}'
            f'<button class="quota-seg-btn{active}" type="submit" aria-pressed="{str(days == d_val).lower()}" '
            f'aria-description="{range_label}">{escape(_window_label(d_val))}</button>'
            f'</form>'
        )

    chart_data = {
        "daily_trend": data["daily_trend"],
        **({"period_trend": data["period_trend"]} if "period_trend" in data else {}),
        "providers": [
            {"provider": item["provider"], "display_name": item["display_name"],
             "enabled": item["enabled"], "period": {"total_tokens": item["period"]["total_tokens"]},
             "status": item["status"], "quota": _plan_view(item.get("quota")),
             "quota_hint": item.get("quota_hint", ""), "quota_status": item.get("quota_status", "")}
            for item in data["providers"]
        ],
        "config": {"lookback_days": days},
    }
    rows_html = "".join(
        _render_agent_row(item, days=days, metric=metric, now_ts=now_ts)
        for item in data["providers"]
    )

    provider_toggles = "".join(
        f'<label class="quota-check-row">'
        f'  <input type="checkbox" name="provider_{escape(item["provider"])}" value="1"{" checked" if item["enabled"] else ""}>'
        f'  <span><strong>{escape(item["display_name"])}</strong></span>'
        f'</label>'
        for item in sorted(data["providers"], key=lambda x: agent_quota.PROVIDER_ORDER.index(x["provider"]))
    )
    poll_options = "".join(
        f'<option value="{sec}"{" selected" if cfg["poll_interval_sec"] == sec else ""}>{escape(_poll_label(sec))}</option>'
        for sec in agent_quota.ALLOWED_POLL_INTERVALS
    )
    warn_options = "".join(
        f'<option value="{pct}"{" selected" if cfg["warn_used_percent"] == pct else ""}>已用 ≥ {pct}% 预警</option>'
        for pct in (70, 80, 90)
    )
    metric_options = (
        f'<option value="remaining"{" selected" if metric == "remaining" else ""}>剩余 %</option>'
        f'<option value="used"{" selected" if metric == "used" else ""}>已用 %</option>'
    )
    activity_href = escape(query(library=key, view="activity"))
    agy_live = agent_quota.agy_enabled(cfg)
    agy_hint = ('<span class="quota-live-hint" id="quota-agy-hint" role="status">AGY 前台每 15 分钟刷新</span>'
                if agy_live else "")
    note = ("AGY 额度来自 CLI 当前账号，其他用量只读本机文件。" if agy_live
            else "仅轮询本地文件，缺少快照时只显示 Token。")

    return f"""
    <section class="quotas-page" id="quotas-root"
             data-enabled="1"
             data-chart="{escape(json.dumps(chart_data, ensure_ascii=False))}"
             data-csrf="{escape(token)}"
             data-library="{escape(key)}"
             data-poll-sec="{cfg['poll_interval_sec']}"
             data-days="{days}"
             data-metric="{escape(metric)}">
      <div class="quota-toolbar">
        <div class="quota-seg" role="group" aria-label="统计时间窗">{"".join(range_btns)}</div>
        <div class="quota-toolbar-right">
          {agy_hint}
          <span class="quota-live-hint" id="quota-live-hint" role="status" aria-live="polite">{escape(_poll_label(cfg["poll_interval_sec"]))}</span>
          <form class="quota-inline-form" method="post" action="/api/quotas/refresh" id="quota-refresh-all-form">
            {hidden("csrf", token)}{hidden("library", key)}
            <button class="btn btn-primary btn-compact" type="submit" id="quota-refresh-all">刷新</button>
          </form>
          <details class="quota-settings-pop" id="quota-settings-details">
            <summary class="btn btn-secondary btn-compact">设置</summary>
            <div class="quota-settings-panel" role="region" aria-label="统计设置">
              <h2>用量与额度设置</h2>
              <form method="post" action="/api/quotas/config" class="quota-settings-form">
                {hidden("csrf", token)}{hidden("library", key)}{hidden("enabled", "1")}{hidden("providers_present", "1")}
                <fieldset class="quota-check-group">
                  <legend>统计范围</legend>
                  {provider_toggles}
                </fieldset>
                {_agy_toggle(cfg)}
                <div class="quota-settings-grid">
                  <label><span>本地文件轮询</span><select name="poll_interval_sec">{poll_options}</select></label>
                  <label><span>额度预警</span><select name="warn_used_percent">{warn_options}</select></label>
                  <label><span>额度口径</span><select name="display_metric">{metric_options}</select></label>
                </div>
                <div class="quota-settings-actions">
                  <button class="btn btn-primary btn-compact" type="submit">保存</button>
                </div>
              </form>
              <div class="quota-danger-row">
                <form method="post" action="/api/quotas/clear">
                  {hidden("csrf", token)}{hidden("library", key)}
                  <button class="btn btn-ghost btn-compact" type="submit">清除用量缓存</button>
                </form>
                <form method="post" action="/api/quotas/config">
                  {hidden("csrf", token)}{hidden("library", key)}{hidden("enabled", "0")}
                  <button class="btn btn-danger-ghost btn-compact" type="submit">停用统计</button>
                </form>
              </div>
            </div>
          </details>
        </div>
      </div>

      <div class="quota-kpis" id="quota-summary">
        <div class="quota-kpi">
          <span>今日 Token</span>
          <strong title="{summary['today_tokens']:,}">{escape(format_tokens(summary['today_tokens']))}</strong>
          <small>{summary['today_turns']} 轮</small>
        </div>
        <div class="quota-kpi">
          <span>{escape(w_label)} Token</span>
          <strong title="{summary['period_tokens']:,}">{escape(format_tokens(summary['period_tokens']))}</strong>
          <small>{summary['active_count']} / {summary['enabled_count']} 端活跃</small>
        </div>
        <div class="quota-kpi"{cache_meter}>
          <span>缓存命中</span>
          <strong>{escape(cache_val)}</strong>
          <small>命中 {escape(format_tokens(summary['period_cached_input_tokens']))}</small>
        </div>
        <div class="{t_cls}"{tight_meter}>
          <span>最紧张的额度</span>
          <strong>{escape(t_val)}</strong>
          <small>{escape(t_sub)}</small>
        </div>
      </div>

      <div id="quota-trend-wrap">{_render_daily_trend(data["daily_trend"], data.get("trend_days", 7))}</div>

      <section class="quota-list-box" aria-label="各 Agent 用量明细">
        <div class="quota-list-head">
          <span>Agent</span>
          <span class="qr-num">今日</span>
          <span class="qr-num" id="quota-col-period">{escape(w_label)}</span>
          <span class="qr-num">缓存</span>
          <span class="qr-status">套餐 / 状态</span>
        </div>
        <div class="quota-list-body" id="quota-cards">{rows_html}</div>
      </section>

      <p class="quota-foot-line">
        {note}展开各行查看来源。 · <a href="{activity_href}">查看记忆上下文用量 →</a>
      </p>
    </section>"""
