// Agent usage: local file polling plus optional foreground AGY quota queries.
// Zero inline style attributes (strict CSP style-src 'self' compliant).
(() => {
  const root = document.getElementById("quotas-root");
  if (!root || root.dataset.enabled !== "1") return;

  const csrf = root.dataset.csrf || "";
  const libraryKey = root.dataset.library || "primary";
  const pollSec = Number(root.dataset.pollSec || "60");
  const refreshForm = document.getElementById("quota-refresh-all-form");
  const refreshBtn = document.getElementById("quota-refresh-all");
  const liveHint = document.getElementById("quota-live-hint");
  const summaryEl = document.getElementById("quota-summary");
  const colPeriodEl = document.getElementById("quota-col-period");
  const trendWrap = document.getElementById("quota-trend-wrap");
  const cardsEl = document.getElementById("quota-cards");

  const PROVIDER_NAMES = {
    codex: "Codex",
    antigravity: "Antigravity",
    claude: "Claude Code",
    deepseek: "DeepSeek Harness",
  };
  let inflight = false;
  let queuedDays = null;
  let manualQueued = false;
  let lastPollAt = Date.now();

  function formatTokens(n) {
    const num = Math.max(0, Math.round(Number(n || 0)));
    if (num >= 1e9) return `${(num / 1e9).toFixed(2)}B`;
    if (num >= 1e6) return `${(num / 1e6).toFixed(2)}M`;
    if (num >= 1e4) return `${(num / 1e3).toFixed(1)}K`;
    return num.toLocaleString();
  }

  function formatPct(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return "—";
    return Math.abs(num - Math.round(num)) < 0.05 ? `${Math.round(num)}%` : `${num.toFixed(1)}%`;
  }

  function quotaLabel(value, metric) {
    if (!Number.isFinite(value)) return "—";
    return (metric === "used" ? "已用 " : "剩余 ") + formatPct(value);
  }

  function windowLabel(days) {
    return Number(days) === 0 ? "全部" : `近 ${days} 天`;
  }

  function pollLabel(sec) {
    if (sec === 0) return "仅手动";
    if (sec === 30) return "30 秒轮询";
    if (sec === 60) return "60 秒轮询";
    if (sec === 300) return "5 分钟轮询";
    return `${sec} 秒轮询`;
  }

  function relativePast(iso) {
    if (!iso) return "无记录";
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts)) return "无记录";
    const diff = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diff < 60) return "刚刚";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    return `${Math.floor(diff / 86400)} 天前`;
  }

  function formatResetShort(iso, passed) {
    if (!iso) return { text: "", title: "" };
    const ts = Date.parse(iso);
    if (!Number.isFinite(ts) || ts <= 0) return { text: "", title: "" };
    const dt = new Date(ts);
    const pad = (n) => String(n).padStart(2, "0");
    const shortDt = `${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
    const fullDt = `${dt.getFullYear()}-${shortDt} 重置`;
    const diffSec = (ts - Date.now()) / 1000;
    if (passed || diffSec <= 0) return { text: "已过重置", title: `已过重置时间（${shortDt}），待下次对话更新` };
    const mins = Math.ceil(diffSec / 60);
    if (mins < 60) return { text: `${mins}m后重置`, title: fullDt };
    if (mins < 1440) return { text: `${Math.floor(mins / 60)}h后重置`, title: fullDt };
    return { text: `${Math.floor(mins / 1440)}d后重置`, title: fullDt };
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderSummary(state) {
    if (!summaryEl) return;
    const s = state.summary || {};
    const cfg = state.config || {};
    const days = cfg.lookback_days ?? 7;
    const metric = cfg.display_metric || "remaining";
    const wLabel = windowLabel(days);
    if (colPeriodEl) colPeriodEl.textContent = wLabel;

    const makeKpi = (cls, label, val, sub, title, percent) => {
      const box = el("div", cls);
      if (Number.isFinite(percent)) box.dataset.percent = percent.toFixed(1);
      box.appendChild(el("span", "", label));
      const strong = el("strong", "", val);
      if (title) strong.title = title;
      box.appendChild(strong);
      box.appendChild(el("small", "", sub));
      return box;
    };

    const frag = document.createDocumentFragment();
    frag.appendChild(makeKpi("quota-kpi", "今日 Token", formatTokens(s.today_tokens), `${s.today_turns || 0} 轮`, Number(s.today_tokens || 0).toLocaleString()));
    frag.appendChild(makeKpi("quota-kpi", `${wLabel} Token`, formatTokens(s.period_tokens), `${s.active_count || 0} / ${s.enabled_count || 0} 端活跃`, Number(s.period_tokens || 0).toLocaleString()));
    const cache = s.period_cache_hit_rate == null ? null : s.period_cache_hit_rate * 100;
    const cacheVal = cache == null ? "—" : `${cache.toFixed(1)}%`;
    frag.appendChild(makeKpi("quota-kpi", "缓存命中", cacheVal, `命中 ${formatTokens(s.period_cached_input_tokens)}`, null, cache));

    const tight = s.tightest_quota || {};
    const percent = tight[metric + "_percent"];
    const parts = [tight.display_name, tight.group, tight.window].filter(Boolean);
    const cls = Number.isFinite(percent) ? `quota-kpi quota-stat-${tight.severity || "ok"}` : "quota-kpi";
    frag.appendChild(makeKpi(cls, "最紧张的额度", quotaLabel(percent, metric),
      [...new Set(parts)].join(" · ") || "暂无本地套餐记录", null, percent));
    summaryEl.replaceChildren(frag);
  }

  function renderRows(state) {
    if (!cardsEl) return;
    const cfg = state.config || {};
    const days = cfg.lookback_days ?? 7;
    const metric = cfg.display_metric || "remaining";
    const wLabel = windowLabel(days);
    const focusId = cardsEl.contains(document.activeElement)
      ? document.activeElement.closest('[data-quota-row]')?.dataset.quotaRow : null;
    const openIds = new Set(
      Array.from(cardsEl.querySelectorAll("details.quota-row[open]")).map((d) => d.dataset.quotaRow)
    );

    const frag = document.createDocumentFragment();
    for (const item of state.providers || []) {
      const cls = ["quota-row"];
      if (!item.enabled || item.status === "not_installed") cls.push("is-muted");
      else if (item.severity === "critical") cls.push("is-critical");
      else if (item.severity === "warn") cls.push("is-warn");

      const details = el("details", cls.join(" "));
      details.dataset.quotaRow = item.provider;
      if (openIds.has(item.provider)) {
        details.open = true;
        details.classList.add("persist-open");
        details.addEventListener("toggle", () => {
          if (!details.open) details.classList.remove("persist-open");
        });
      }

      const sum = el("summary", "quota-row-summary");
      const nameSpan = el("span", "qr-name");
      nameSpan.appendChild(el("strong", "", item.display_name));
      if (item.quota && item.quota.plan) nameSpan.appendChild(el("span", "quota-plan-tag", item.quota.plan));
      sum.appendChild(nameSpan);

      const today = item.today || {};
      const period = item.period || {};
      const tSpan = el("span", "qr-num", today.total_tokens ? formatTokens(today.total_tokens) : "0");
      tSpan.title = `今日 ${Number(today.total_tokens || 0).toLocaleString()} tokens (${today.turns || 0} 轮)`;
      sum.appendChild(tSpan);

      const pSpan = el("span", "qr-num qr-strong", period.total_tokens ? formatTokens(period.total_tokens) : "0");
      pSpan.dataset.period = wLabel;
      pSpan.title = `${wLabel} ${Number(period.total_tokens || 0).toLocaleString()} tokens`;
      sum.appendChild(pSpan);

      const cTxt = item.cache_hit_rate != null ? `${Math.round(item.cache_hit_rate * 100)}%` : "—";
      sum.appendChild(el("span", "qr-num qr-dim", cTxt));

      const stSpan = el("span", "qr-status");
      const w = item.quota?.tightest;
      const percent = w?.[metric + "_percent"];
      if (!item.enabled) {
        stSpan.appendChild(el("span", "quota-dim", "已关闭"));
      } else if (item.status === "not_installed") {
        stSpan.appendChild(el("span", "quota-dim", "未检测到"));
      } else if (Number.isFinite(percent)) {
        const sev = w.severity || "ok";
        const passed = Boolean(w.passed_reset);
        const barW = Math.max(0, Math.min(100, percent));
        const pctTxt = (metric === "used" ? "用 " : "剩 ") + formatPct(percent);
        const rst = formatResetShort(w.reset_at, passed);
        const wrap = el("span", `quota-inline-bar quota-sev-${sev}${passed ? " is-passed" : ""}`);
        wrap.title = `${w.group} · ${w.label || ""} · ${rst.title}`;
        const prog = el("progress", `quota-progress quota-fill-${sev}`);
        prog.setAttribute("aria-label", item.display_name + " · " + pctTxt);
        prog.max = 100;
        prog.value = Number(barW.toFixed(1));
        wrap.appendChild(prog);
        wrap.appendChild(el("b", "", pctTxt));
        if (rst.text) {
          const sm = el("small", "", rst.text);
          sm.title = rst.title;
          wrap.appendChild(sm);
        }
        stSpan.appendChild(wrap);
      } else {
        const status = el("span", "quota-dim", item.quota_status || "—");
        status.title = item.quota_hint || "";
        stSpan.appendChild(status);
      }
      sum.appendChild(stSpan);
      details.appendChild(sum);

      const body = el("div", "quota-row-detail");
      if (!item.enabled || item.status === "not_installed") {
        const p = el("p", "quota-detail-meta", item.enabled ? "本机未检测到目录：" : "未启用 · 日志：");
        p.appendChild(el("code", "", item.source_label || ""));
        body.appendChild(p);
      } else {
        if (item.quota) {
          const source = item.quota.source === "agy_cli" ? "AGY CLI 账号" : "额度快照";
          body.appendChild(el("p", "quota-detail-meta", `${source} · ${relativePast(item.quota.observed_at)}更新`));
          if (item.quota_hint) body.appendChild(el("p", "quota-detail-meta", item.quota_hint));
          for (const group of item.quota.groups) {
            for (const win of group.windows) {
              const line = el("div", "quota-detail-strip");
              const pct = quotaLabel(win[metric + "_percent"], metric);
              line.appendChild(el("span", "", `${group.name} · ${win.label}`));
              line.appendChild(el("b", "", win.passed_reset ? "已过重置，待更新" : pct));
              if (!win.passed_reset) line.appendChild(el("span", "", formatResetShort(win.reset_at, false).title));
              body.appendChild(line);
            }
          }
        } else {
          body.appendChild(el("p", "quota-detail-meta", item.quota_hint));
        }
        body.appendChild(el("p", "quota-detail-meta", `最近活动 · ${relativePast(item.latest_activity_at)}`));
        const strip = el("div", "quota-detail-strip");
        const addKv = (k, v) => {
          const sp = el("span", "", `${k} `);
          sp.appendChild(el("b", "", v));
          strip.appendChild(sp);
        };
        addKv("输入", formatTokens(period.input_tokens));
        addKv("缓存命中", formatTokens(period.cached_input_tokens));
        addKv("输出", formatTokens(period.output_tokens));
        const cntSp = el("span", "", "共 ");
        cntSp.appendChild(el("b", "", String(period.turns || 0)));
        cntSp.append(" 轮 · ");
        cntSp.appendChild(el("b", "", String(item.sessions_period || 0)));
        cntSp.append(" 会话");
        strip.appendChild(cntSp);
        const srcSp = el("span", "quota-detail-src");
        srcSp.appendChild(el("code", "", item.source_label || ""));
        strip.appendChild(srcSp);
        body.appendChild(strip);

        const models = Array.isArray(item.by_model) ? item.by_model : [];
        if (models.length) {
          const tbl = el("table", "usage-table quota-model-table");
          const thead = document.createElement("thead");
          const hr = document.createElement("tr");
          for (const h of ["模型", "轮次", "总 Token", "输出", "缓存"]) hr.appendChild(el("th", "", h));
          thead.appendChild(hr);
          tbl.appendChild(thead);
          const tbody = document.createElement("tbody");
          for (const m of models) {
            const tr = document.createElement("tr");
            const tdM = document.createElement("td");
            tdM.appendChild(el("code", "", m.model || "未标注模型"));
            tr.appendChild(tdM);
            tr.appendChild(el("td", "", String(m.turns || 0)));
            const tdT = el("td", "", formatTokens(m.total_tokens));
            tdT.title = Number(m.total_tokens || 0).toLocaleString();
            tr.appendChild(tdT);
            tr.appendChild(el("td", "", formatTokens(m.output_tokens)));
            const mc = m.input_tokens > 0 ? `${Math.round((m.cached_input_tokens * 100) / m.input_tokens)}%` : "—";
            tr.appendChild(el("td", "", mc));
            tbody.appendChild(tr);
          }
          tbl.appendChild(tbody);
          body.appendChild(tbl);
        } else {
          body.appendChild(el("p", "quota-detail-meta", `${wLabel}暂无本地对话记录。`));
        }
      }
      details.appendChild(body);
      frag.appendChild(details);
    }
    cardsEl.replaceChildren(frag);
    if (focusId) {
      const focused = [...cardsEl.querySelectorAll('[data-quota-row]')].find(row=>row.dataset.quotaRow===focusId);
      focused?.querySelector('summary')?.focus({preventScroll:true});
    }
  }

  function renderTrend(state) {
    if (trendWrap) window.drawQuotaCharts(trendWrap, state);
    window.__umemUi.renderPlans?.(state, { percent: formatPct, reset: formatResetShort, past: relativePast });
  }

  renderTrend(JSON.parse(root.dataset.chart));
  function updateRangeButtons(days) {
    for (const form of root.querySelectorAll("form[data-quota-range-form]")) {
      const btn = form.querySelector("button");
      if (!btn) continue;
      btn.setAttribute("aria-pressed", btn.classList.toggle("is-active", Number(form.dataset.quotaRangeForm) === Number(days)));
    }
  }

  function renderState(state, scanInfo) {
    if (!state || !state.config) return;
    if (!state.config.enabled) {
      window.location.reload();
      return;
    }
    root.dataset.days = String(state.config.lookback_days);
    updateRangeButtons(state.config.lookback_days);
    renderSummary(state);
    renderRows(state);
    renderTrend(state);
    if (liveHint) {
      const base = pollLabel(state.config.poll_interval_sec);
      if (scanInfo && typeof scanInfo.parsed === "number") {
        liveHint.textContent = scanInfo.parsed > 0 ? `已更新 ${scanInfo.parsed} 份日志` : `本地无变化 · ${base}`;
      } else {
        liveHint.textContent = base;
      }
    }
  }

  async function postForm(url, fields, showBusy) {
    // Serialize local requests. A busy file scan may absorb another automatic poll,
    // but it cannot consume a user's choice or overwrite a later configuration.
    const range = fields.lookback_days;
    if (inflight) {
      if (range != null) {
        queuedDays = range;
        if (liveHint) liveHint.textContent = "即将切换至" + windowLabel(range);
      } else if (showBusy) {
        manualQueued = true;
      }
      return;
    }
    inflight = true;
    if (range != null) {
      root.querySelector(".quota-seg").setAttribute("aria-busy", "true");
      if (liveHint) liveHint.textContent = "正在汇总" + windowLabel(range);
    }
    lastPollAt = Date.now();
    if (showBusy && refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "扫描中…";
    }
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
        body: new URLSearchParams(fields),
      });
      if (!res.ok) throw new Error("刷新未完成");
      const data = await res.json();
      renderState(data.state, showBusy ? data.refresh : null);
    } catch {
      if (showBusy && liveHint) liveHint.textContent = range != null ? "未能切换时段" : "扫描失败";
    } finally {
      inflight = false;
      if (showBusy && refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.textContent = "刷新";
      }
      if (range != null) root.querySelector(".quota-seg").removeAttribute("aria-busy");
      const next = queuedDays;
      queuedDays = null;
      if (next != null && (range == null || next !== root.dataset.days)) {
        requestRange(next);
      } else if (manualQueued) {
        manualQueued = false;
        postForm("/api/quotas/refresh", { csrf, library: libraryKey }, true);
      }
    }
  }

  function requestRange(days) {
    postForm("/api/quotas/config", {
      csrf, library: libraryKey, enabled: "1", lookback_days: days,
    }, true);
  }

  // Local scans run independently. Only a focused, visible usage page asks the
  // server to refresh AGY. Its cross-process lock and clock are authoritative.
  const agyHint = document.getElementById("quota-agy-hint");
  const foreground = () => !document.hidden && document.hasFocus();
  let agyPending = false;
  let agyDue = 0;
  let agyTimer;

  function scheduleAgy() {
    clearTimeout(agyTimer);
    if (!agyHint || agyPending || !foreground()) return;
    agyTimer = setTimeout(() => refreshAgy(false), Math.max(0, agyDue - Date.now()));
  }

  async function refreshAgy(manual) {
    if (!agyHint || agyPending || !foreground()) return;
    clearTimeout(agyTimer);
    agyPending = true;
    agyHint.textContent = "AGY 查询中…";
    let delay = 900;
    try {
      const res = await fetch("/api/quotas/agy", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
        body: new URLSearchParams({csrf, manual: manual ? "1" : "0"}),
      });
      if (!res.ok) throw new Error();
      const {refresh, state} = await res.json();
      if (refresh.status === "disabled" || state.mode !== "local_with_agy") {
        window.location.reload();
        return;
      }
      delay = refresh.retry_after;
      // A delayed AGY response must not revert a more recent range selection.
      if (String(state.config.lookback_days) === root.dataset.days) {
        renderState(state);
      }
      const agy = state.providers.find(p => p.provider === "antigravity");
      if (refresh.status === "busy") {
        agyHint.textContent = "AGY 查询中…";
      } else if (agy.quota_hint) {
        agyHint.textContent = agy.quota ? "AGY 更新失败 · 显示上次读数" : "AGY 更新失败";
      } else if (manual && refresh.status === "cached") {
        agyHint.textContent = "AGY 已在 30 秒内查询";
      } else {
        agyHint.textContent = "AGY 前台每 15 分钟刷新";
      }
      agyHint.title = agy.quota_hint || "agy usage --json · 使用 CLI 当前登录账号";
    } catch {
      agyHint.textContent = "AGY 刷新失败";
    } finally {
      agyDue = Date.now() + delay * 1000;
      agyPending = false;
      scheduleAgy();
    }
  }

  if (agyHint) {
    document.addEventListener("visibilitychange", scheduleAgy);
    window.addEventListener("focus", scheduleAgy);
    window.addEventListener("blur", scheduleAgy);
    window.addEventListener("pageshow", scheduleAgy);
    window.addEventListener("pagehide", () => clearTimeout(agyTimer));
    scheduleAgy();
  }

  if (refreshForm) {
    refreshForm.addEventListener("submit", (ev) => {
      ev.preventDefault();
      postForm("/api/quotas/refresh", { csrf, library: libraryKey }, true);
      refreshAgy(true);
    });
  }

  for (const form of root.querySelectorAll("form[data-quota-range-form]")) {
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      requestRange(form.dataset.quotaRangeForm || "7");
    });
  }

  if (pollSec > 0) {
    setInterval(() => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - lastPollAt < pollSec * 1000) return;
      postForm("/api/quotas/refresh", { csrf, library: libraryKey, auto: "1" }, false);
    }, Math.min(pollSec, 15) * 1000);

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - lastPollAt >= pollSec * 1000) {
        postForm("/api/quotas/refresh", { csrf, library: libraryKey, auto: "1" }, false);
      }
    });
  }
})();
