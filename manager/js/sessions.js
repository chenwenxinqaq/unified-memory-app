// Transient evidence only. Do not store queries, references, file paths or messages in browser storage.
(() => {
  "use strict";
  const root = document.querySelector("#session-evidence");
  if (!root) return;
  const $ = id => root.querySelector("#ev-" + id);
  const names = {codex:"Codex", claude:"Claude Code", antigravity:"Antigravity", deepseek:"DeepSeek Harness",
    "antigravity-cli":"Antigravity CLI", "antigravity-ide":"Antigravity IDE"};
  const user = role => role === "user" ? "用户" : "助手";
  const time = iso => new Date(iso).toLocaleString("zh-CN", {
    year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hour12:false
  });
  let state = JSON.parse(root.dataset.state), project = "", generation = 0, pending, selected, expanded = false;
  let terms = [], adding = false, revoking = false;
  const grant = () => state.projects.find(g => g.project === project);
  const sources = Array.from(root.querySelectorAll('input[name="source"]'));
  const title = $("empty-title").textContent, hint = $("empty-text").textContent;
  const node = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text != null) item.textContent = text;
    return item;
  };
  for (const place of root.querySelectorAll("[data-source-icon]")) {
    const path = window.__umemUi.agentSymbols[place.dataset.sourceIcon];
    if (!path) continue;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [k,v] of Object.entries({viewBox:"0 0 24 24",fill:"none",stroke:"currentColor",
      "stroke-width":1.7,"stroke-linejoin":"round","stroke-linecap":"round","aria-hidden":"true"})) svg.setAttribute(k, v);
    const icon = document.createElementNS(svg.namespaceURI,"path");
    icon.setAttribute("d", path);svg.append(icon);place.append(svg);
  }
  function showMessage(text, warning=false) {
    $("feedback").textContent = text;
    $("feedback").hidden = !text;
    $("feedback").classList.toggle("ev-warning",warning);
  }
  function warn(data) {
    $("warnings").hidden = !data.partial;
    $("warnings").textContent = (data.warnings || []).join(" ");
  }
  function empty(heading=title, body=hint) {
    $("empty").hidden = false;
    $("empty-title").textContent = heading;
    $("empty-text").textContent = body;
    $("board").hidden = true;
    $("hits").replaceChildren();$("thread").replaceChildren();
    $("more").hidden = true;selected = null;
  }
  function stop() {
    generation++;
    pending?.abort();pending = null;
    $("submit").disabled = false;
    $("submit").textContent = "查找原话";
    $("thread").removeAttribute("aria-busy");
  }
  function describeFilters() {
    const role = $("role").selectedOptions[0]?.textContent || "用户";
    const parts = ["筛选条件",role];
    if ($("source").value) parts.push(names[$("source").value]);
    if ($("since").value || $("until").value) parts.push("日期");
    $("filter-toggle").textContent = parts.join(" · ");
  }
  $("filter-toggle").onclick = () => {
    const button = $("filter-toggle");
    button.setAttribute("aria-expanded",String(button.getAttribute("aria-expanded") !== "true"));
  };
  function clear(reset=false) {
    stop();terms=[];empty();warn({});showMessage("");
    if (reset) {
      $("search").reset();
      $("source").value = "";
      $("query").value = "";
      $("filter-toggle").setAttribute("aria-expanded","false");
    }
  }
  async function post(action, fields, signal) {
    const body = new URLSearchParams({
      csrf:root.dataset.csrf, library:"primary", environment:root.dataset.environment,
      project, revision:state.revision, ...fields
    });
    const resp = await fetch("/api/sessions/"+action, {
      method:"POST", body, signal, cache:"no-store", redirect:"error", headers:{Accept:"application/json"}
    });
    const data = await resp.json().catch(()=>({}));
    if (!resp.ok) {
      if (resp.status === 409 && !signal?.aborted) {
        clear(true);
        $("header").hidden = $("settings").hidden = $("find").hidden = true;
        showMessage(data.error || "项目授权已变化，请刷新后重新确认。",true);
        const reload = node("button","刷新页面","btn btn-secondary btn-compact");
        reload.type = "button";
        reload.onclick = () => location.reload();
        $("feedback").append(" ",reload);
      }
      throw Error(data.error || "页面状态已变化，请刷新后重试。");
    }
    return data;
  }
  function start() {
    stop();pending = new AbortController();
    return {id:generation,signal:pending.signal};
  }

  function choose(target) {
    clear(true);
    const rows = state.projects;
    project = rows.find(g=>g.project===target)?.project || rows.find(g=>g.active)?.project || rows[0]?.project || "";
    const selector = $("project");
    selector.replaceChildren();
    for (const row of rows) {
      const name = row.project.split("/").pop();
      const label = rows.some(g=>g!==row && g.project.split("/").pop()===name) ? row.project : name;
      selector.add(new Option(label + (row.active ? "" : " · 已失效"),row.project));
    }
    selector.value = project;selector.title = project;
    const current = grant();
    $("header").hidden = !current;
    $("access").textContent = current?.allow_mcp ? "本机与 MCP" : "仅本机";
    $("source").replaceChildren(new Option("全部已授权",""));
    for (const id of current?.sources || []) $("source").add(new Option(names[id],id));
    configure(!current?.active, !current);
  }
  function configure(open, isNew) {
    clear(true);describeFilters();adding = isNew;revoking = false;
    const existing = isNew ? undefined : grant();
    $("settings").hidden = !open;$("find").hidden = open;
    $("manage").setAttribute("aria-expanded",String(open && !adding));
    $("grant-title").textContent = existing ? "管理此项目的访问" : "选择要查证的项目";
    $("path").value = existing?.project || "";
    $("path").readOnly = Boolean(existing);
    $("pick").hidden = Boolean(existing) || !window.umemDesktop?.chooseSessionProject;
    for (const box of sources) box.checked = Boolean(existing?.sources.includes(box.value));
    $("mcp").checked = Boolean(existing?.allow_mcp);
    $("off").hidden = Boolean(existing);
    $("revoke").hidden = !existing;$("revoke").textContent = "撤销访问";
    $("cancel").hidden = !grant()?.active && !(adding && grant());
    $("save").textContent = existing ? "保存设置" : "开启本机查证";
    $("save").disabled = $("revoke").disabled = false;
    if (open && existing && !existing.active) showMessage("目录或环境已变更。请核对授权，或撤销后再添加项目。",true);
  }
  $("project").onchange = () => choose($("project").value);
  $("manage").onclick = () => configure($("settings").hidden || adding || !grant()?.active,false);
  $("cancel").onclick = () => choose(project);
  $("add").onclick = () => {configure(true,true);$("path").focus();};
  $("pick").onclick = async () => {
    try {
      const dir = await window.umemDesktop.chooseSessionProject();
      if (dir && adding) $("path").value = dir;
    } catch {showMessage("无法选择文件夹，请直接填写绝对路径。",true);}
  };
  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("umem-session-permissions") : null;
  if (channel) channel.onmessage = () => {clear(true);location.reload();};
  async function change(options) {
    const id = ++generation;
    for (const key of ["save","revoke","project","add","manage","cancel"]) $(key).disabled = true;
    try {
      const old = state;
      state = await post("change",{...options,confirm:"1"});
      channel?.postMessage("changed");
      const removed = options.operation === "remove";
      const created = state.projects.find(g=>!old.projects.some(o=>g.project===o.project));
      choose(removed ? "" : created?.project || options.project);
      showMessage(removed ? "已撤销访问，原有定位已失效。" : "本机设置已保存。");
    } catch (e) {
      if (id === generation && e.name !== "AbortError") showMessage(e.message,true);
    } finally {
      for (const key of ["save","revoke","project","add","manage","cancel"]) $(key).disabled = false;
    }
  }
  $("grant").onsubmit = event => {
    event.preventDefault();
    const dir = $("path").value, enabled = sources.filter(x=>x.checked);
    if (!dir.trim() || !enabled.length) return showMessage("请填写项目目录，并至少选择一个来源。",true);
    if (adding && state.projects.some(g=>g.project === dir)) return showMessage("该项目已添加，请在「管理访问」中修改。",true);
    change({operation:adding?"add":"save",project:dir,sources:enabled.map(x=>x.value).join(","),allow_mcp:$("mcp").checked?"1":"0"});
  };
  $("revoke").onclick = () => {
    if (!revoking) {
      revoking = true;$("revoke").textContent="确认撤销";
      showMessage("将移除当前项目的本机与 MCP 权限，保留原始对话文件。",true);
      return;
    }
    change({operation:"remove"});
  };
  $("grant").oninput = () => {
    revoking=false;$("revoke").textContent="撤销访问";showMessage("");
  };

  function highlight(target, text) {
    // Literal matching only. Render the original as text, never HTML or Markdown.
    const value = text.toLowerCase();
    let pos=0;
    while (pos<text.length) {
      let at=text.length, length=0;
      for (const term of terms) {
        const i=value.indexOf(term,pos);
        if (i>=0 && i<at) {at=i;length=term.length;}
      }
      target.append(text.slice(pos,at));
      if (!length) return;
      target.append(node("mark", text.slice(at,at+length)));pos=at+length;
    }
  }
  async function read(hit, full, focus) {
    const {id,signal}=start();selected=hit;expanded=full;
    for (const button of $("hits").children) button.setAttribute("aria-current",String(button.hit===hit));
    $("more").hidden=true;
    const pane=$("thread");pane.setAttribute("aria-busy","true");
    pane.replaceChildren(node("p","正在核对原文件…","ev-help"));
    try {
      const data=await post("read",{ref:hit.ref,before:full?"3":"1",after:full?"4":"2",follow_up:"1"},signal);
      if (id!==generation) return;
      pane.replaceChildren();
      for (const msg of data.messages) {
        const row=node("div",null,"ev-turn");row.dataset.relation=msg.relation;
        const head=node("div",null,"ev-turn-meta");
        head.append(node("strong",user(msg.role)),node("time",time(msg.timestamp)));
        if (msg.relation==="match") head.append(node("span","命中原话","ev-badge"));
        if (msg.relation==="later_user") head.append(node("span","最后一条用户消息 · 省略中间轮次","ev-badge"));
        const p=node("p");highlight(p,msg.text);row.append(head,p);
        if (msg.truncated) row.append(node("small","仅显示片段"));
        pane.append(row);
      }
      $("more").hidden=!(full || data.has_later || data.has_earlier);
      $("more").textContent=full?"收起上下文":"展开更多";
      if (data.partial) warn(data);
      if (focus && $("back").getClientRects().length) {
        $("reader-title").focus({preventScroll:true});
        root.querySelector(".ev-reader").scrollIntoView({block:"start"});
      }
    } catch (e) {
      if (e.name!=="AbortError" && id===generation) {
        empty("无法读取原话",e.message);showMessage(e.message,true);
      }
    } finally {if (id===generation) pane.removeAttribute("aria-busy");}
  }
  $("more").onclick=()=>{if(selected) read(selected,!expanded,false);};
  function results(data) {
    warn(data);
    if (!data.hits.length) {
      empty(data.partial?"已检查的会话中没有命中":"未找到匹配的原话",
            "可缩短关键词，或核对项目、来源、发言人和日期。没有找到片段也可能是原文件不可用。");
      return;
    }
    $("empty").hidden=true;$("board").hidden=false;
    $("count").textContent=data.hits.length+(data.has_more?"+":"")+" 条原话";
    $("hits").replaceChildren();
    for (const hit of data.hits) {
      const b=node("button");b.type="button";b.hit=hit;
      const meta=node("span",null,"ev-hit-meta");
      meta.append(node("strong",names[hit.variant || hit.source]),node("span",user(hit.role)));
      const text=node("span",null,"ev-snippet");highlight(text,hit.snippet);
      const line=node("span",null,"ev-hit-time");line.append(node("time",time(hit.timestamp)));
      if(hit.later_user) line.append(node("span","有后续"));
      b.append(meta,text,line);b.onclick=()=>read(hit,false,true);$("hits").append(b);
    }
    $("thread").replaceChildren(node("p","选择一条原话，核对当时的前后文和后续用户消息。","ev-help"));
  }
  $("search").oninput=()=>{clear();describeFilters();};
  $("back").onclick=()=>{
    const match = $("hits").querySelector('[aria-current="true"]');
    match?.focus({preventScroll:true});
    match?.scrollIntoView({block:"center"});
  };
  $("search").onsubmit=async event=>{
    event.preventDefault();clear();
    const query=$("query").value.trim();
    if(!query)return;
    terms=query.toLowerCase().split(/\s+/).filter(Boolean);
    const {id,signal}=start();
    $("submit").disabled=true;$("submit").textContent="查找中…";
    empty("正在查阅本机文件","可以随时清空或修改关键词。");
    try {
      const data=await post("search",{query,role:$("role").value,source:$("source").value,
        since:$("since").value,until:$("until").value,limit:"8"},signal);
      if(id===generation) results(data);
    } catch(e) {
      if (e.name!=="AbortError" && id===generation) {empty();showMessage(e.message,true);}
    } finally {
      if(id===generation){$("submit").disabled=false;$("submit").textContent="查找原话";}
    }
  };
  $("clear").onclick=()=>{clear(true);describeFilters();$("query").focus();};
  window.addEventListener("pagehide",()=>{clear(true);channel?.close();});
  window.addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
  document.addEventListener("visibilitychange",async()=>{
    if(document.hidden || !project)return;
    try {if ((await post("status",{})).revision!==state.revision) {clear(true);location.reload();}}
    catch {clear(true);showMessage("无法复核访问范围，请刷新后重试。",true);}
  });
  choose("");
})();
