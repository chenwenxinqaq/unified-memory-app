// Transient evidence only. Do not store queries, references, file paths or messages in browser storage.
(() => {
  "use strict";
  const root = document.querySelector("#session-evidence");
  if (!root) return;
  const $ = id => root.querySelector("#ev-" + id);
  const names = {codex:"Codex", claude:"Claude Code", antigravity:"Antigravity", deepseek:"DeepSeek Harness",
    "antigravity-cli":"Antigravity CLI", "antigravity-ide":"Antigravity IDE"};
  const user = role => role === "user" ? "用户" : "助手";
  const time = iso => new Date(iso).toLocaleString(document.documentElement.lang, {
    year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hour12:false
  });
  let state = JSON.parse(root.dataset.state), project = "", generation = 0, pending, selected, expanded = false;
  let terms = [], adding = false, revoking = false, wide = false, narrow = null;
  const ALL = "*";
  const hasWide = () => state.projects.some(g => g.project === ALL);
  const intro = $("intro").textContent;
  const storageNote = $("storage").textContent;
  const agentNote = $("agent-help").textContent;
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
    $("more").hidden = $("only").hidden = true;selected = null;
  }
  function stop() {
    generation++;
    pending?.abort();pending = null;
    $("submit").disabled = $("index").disabled = false;
    $("index").textContent = $("index").dataset.pending ? "继续更新" : "更新索引";
    $("submit").textContent = "查找原话";
    $("thread").removeAttribute("aria-busy");
  }
  function describeFilters() {
    const role = {user:"用户", assistant:"助手", all:"全部"}[$("role").value] || "用户";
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
      $("role").value = project === ALL ? "all" : "user";
      narrow = null;$("narrow").hidden = true;$("narrow").textContent = "";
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
      const name = row.project.split(/[\\/]/).pop();
      const label = row.project === ALL ? "所有项目" :
        rows.some(g=>g!==row && g.project.split(/[\\/]/).pop()===name) ? row.project : name;
      selector.add(new Option(label + (row.excluded ? " · 已排除" : row.active ? "" : " · 已失效"),row.project));
    }
    selector.value = project;selector.title = project === ALL ? "已授权来源中的所有项目" : project;
    const current = grant();
    $("header").hidden = !current;
    $("access").textContent = current?.allow_mcp && current.active ? "Agent 已授权" : "仅本机";
    $("widen").hidden = hasWide();
    $("index-row").hidden = project !== ALL;
    $("index").dataset.pending = "";
    $("index").textContent = "更新索引";
    $("order").textContent = project === ALL ? "每个会话一条" : "时间倒序";
    const stored=current?.index;
    $("coverage").textContent = stored?.files ?
      "本地索引 · "+stored.projects+" 个项目 · "+stored.files+" 份会话文件 · "+stored.messages+" 条发言" :
      "搜索时自动建立索引，也可以提前更新。";
    $("source").replaceChildren(new Option("全部已授权",""));
    for (const id of current?.sources || []) $("source").add(new Option(names[id],id));
    configure(!current?.active, !current);
  }
  function mode(all) {
    wide = all;
    $("mode-one").setAttribute("aria-pressed",String(!wide));
    $("mode-all").setAttribute("aria-pressed",String(wide));
    $("one-field").hidden = $("one-help").hidden = wide;
    $("wide-fields").hidden = !wide;
    $("path").required = !wide;
    $("path").disabled = wide;
    $("agent-help").textContent = wide ?
      "允许从任意目录启动的本机 MCP 客户端查阅所选来源。返回的片段可能随对话发送给它使用的模型。" : agentNote;
    $("storage").textContent = wide ?
      "只在本机保存检索词指纹和定位信息，不复制完整对话。撤销跨项目访问会清除该索引，并保留原始会话。" : storageNote;
    $("save").textContent = !adding ? "保存设置" : wide ? "开启所有项目搜索" : "开启本机查证";
    summary();
  }
  function summary() {
    const enabled = sources.filter(x=>x.checked).map(x=>names[x.value]);
    $("scope-summary").hidden = !wide || !enabled.length;
    $("scope-summary").textContent = enabled.join(" · ") +
      ($("mcp").checked ? " 的所有未排除项目将对 Agent 开放。" : " 的所有未排除项目可在本机手动查询。");
  }
  function configure(open, isNew) {
    clear(true);describeFilters();adding = isNew;revoking = false;
    const existing = isNew ? undefined : grant();
    $("settings").hidden = !open;$("find").hidden = open;
    $("manage").setAttribute("aria-expanded",String(open && !adding));
    $("intro").textContent = open ? intro : existing?.allow_mcp ?
      (project === ALL ? "Agent 可跨项目查找历史对话。你也可以在这里搜关键词，核对原话和后续更正。" :
       "从此目录启动的 Agent 可查阅这里的历史对话。下方可以手动核对原话。") :
      (project === ALL ? "你可以手动搜索各项目的历史对话。要让 Agent 也能搜索，请在「管理访问」中开启 MCP。" :
       "这里只搜所选项目的对话。要让 Agent 跨项目找原话，请设置「所有项目」并开启 MCP。");
    $("grant-title").textContent = existing ? (project === ALL ? "管理跨项目访问" : "管理此项目的访问") : "选择访问范围";
    $("modes").hidden = Boolean(existing) || hasWide();
    $("excluded").value = (existing?.exclusions || []).join("\n");
    $("path").value = existing?.project || "";
    $("path").readOnly = Boolean(existing);
    $("pick").hidden = Boolean(existing) || !window.umemDesktop?.chooseSessionProject;
    for (const box of sources) box.checked = Boolean(existing?.sources.includes(box.value));
    $("mcp").checked = Boolean(existing?.allow_mcp);
    $("off").hidden = Boolean(existing);
    $("revoke").hidden = !existing;$("revoke").textContent = "撤销访问";
    $("cancel").hidden = !grant()?.active && !(adding && grant());
    mode(existing?.project === ALL);
    $("widen").hidden = hasWide() || open;
    $("save").disabled = Boolean(existing?.excluded);
    $("revoke").disabled = false;
    if (open && existing && !existing.active) showMessage(existing.excluded ?
      "此项目已排除。更改跨项目排除列表后才可使用。" : "目录或环境已变更。请核对授权，或撤销后再添加项目。",true);
  }
  function switchMode(all) {
    if (!adding || hasWide() || all === wide) return;
    for (const box of sources) box.checked = false;
    $("mcp").checked = false;
    showMessage("");mode(all);
  }
  $("mode-one").onclick = () => switchMode(false);
  $("mode-all").onclick = () => switchMode(true);
  $("widen").onclick = () => {configure(true,true);switchMode(true);$("mode-all").focus();};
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
    for (const key of ["save","revoke","project","add","manage","cancel","widen","mode-one","mode-all"]) $(key).disabled = true;
    try {
      const old = state;
      state = await post("change",{...options,confirm:"1"});
      channel?.postMessage("changed");
      const removed = options.operation.startsWith("remove");
      const created = state.projects.find(g=>!old.projects.some(o=>g.project===o.project));
      choose(removed ? "" : created?.project || options.project);
      if (state.cleanup_pending) showMessage("原授权已失效。部分旧索引文件暂时无法清除，请检查本机文件权限。",true);
      else showMessage(removed ? (options.operation === "remove-all" ?
        "已撤销跨项目访问并清除索引。保留原有的单项目授权。" : "已撤销此项目的单独授权，原有定位已失效。") :
        options.allow_mcp === "1" ? "已授权 Agent 查阅。若未看到工具，请重连 MCP。" : "已保存本机访问设置。");
    } catch (e) {
      if (id === generation && e.name !== "AbortError") showMessage(e.message,true);
    } finally {
      for (const key of ["save","revoke","project","add","manage","cancel","widen","mode-one","mode-all"]) $(key).disabled = false;
    }
  }
  $("grant").onsubmit = event => {
    event.preventDefault();
    const dir = $("path").value, enabled = sources.filter(x=>x.checked);
    if (!enabled.length) return showMessage("请至少选择一个客户端来源。",true);
    if (wide) {
      const exclusions = $("excluded").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean).join("\n");
      return change({operation:"enable-all",project:ALL,sources:enabled.map(x=>x.value).join(","),
        allow_mcp:$("mcp").checked?"1":"0",exclusions,include_future:"1"});
    }
    if (!dir.trim()) return showMessage("请填写项目目录。",true);
    if (adding && state.projects.some(g=>g.project === dir)) return showMessage("该项目已添加，请在「管理访问」中修改。",true);
    change({operation:adding?"add":"save",project:dir,sources:enabled.map(x=>x.value).join(","),allow_mcp:$("mcp").checked?"1":"0"});
  };
  $("revoke").onclick = () => {
    if (!revoking) {
      revoking = true;$("revoke").textContent="确认撤销";
      showMessage(project === ALL ? "将关闭跨项目搜索并清除索引。原有单项目授权仍会生效，原始文件将保留。" :
        hasWide() ? "只会撤销单独授权。若要阻止跨项目搜索，请在「所有项目」中排除此目录。" :
        "将移除当前项目的本机与 MCP 权限，保留原始对话文件。",true);
      return;
    }
    change({operation:project === ALL ? "remove-all" : "remove"});
  };
  $("grant").oninput = () => {
    revoking=false;$("revoke").textContent="撤销访问";showMessage("");summary();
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
    $("more").hidden=$("only").hidden=true;
    const pane=$("thread");pane.setAttribute("aria-busy","true");
    pane.replaceChildren(node("p","正在核对原文件…","ev-help"));
    try {
      const data=await post("read",{ref:hit.ref,before:full?"3":"0",after:full?"4":"2",follow_up:"1"},signal);
      if (id!==generation) return;
      pane.replaceChildren();
      $("only").hidden = !hit.project_id || Boolean(narrow);
      if(hit.project) pane.append(node("div",hit.project+" · "+names[hit.variant || hit.source],"ev-project-name"));
      for (const msg of data.messages) {
        const row=node("div",null,"ev-turn");row.dataset.relation=msg.relation;
        const head=node("div",null,"ev-turn-meta");
        head.append(node("strong",user(msg.role)),node("time",time(msg.timestamp)));
        if (msg.relation==="match") head.append(node("span","命中原话","ev-badge"));
        if (msg.relation==="later_user") head.append(node("span","后续用户发言 · 可能已换话题","ev-badge"));
        const p=node("p");highlight(p,msg.text);row.append(head,p);
        if (msg.truncated) row.append(node("small","仅显示片段"));
        pane.append(row);
      }
      $("more").hidden=!(full || data.has_later || data.has_earlier);
      $("more").textContent=full?"收起上下文":"展开前后文";
      if (data.partial) warn(data);
      if (!full && focus) {
        const mark=pane.querySelector('[data-relation="match"] mark');
        if(mark && mark.getBoundingClientRect().top>window.innerHeight-60 && !$("back").getClientRects().length)
          mark.scrollIntoView({block:"center"});
      }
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
  $("only").onclick=()=>{
    if(!selected?.project_id)return;
    narrow={id:selected.project_id,name:selected.project};
    $("narrow").textContent="仅查 "+narrow.name+"  ×";
    $("narrow").hidden=false;
    $("search").requestSubmit();
  };
  $("narrow").onclick=()=>{
    narrow=null;$("narrow").hidden=true;$("narrow").textContent="";
    $("search").requestSubmit();
  };
  function coverage(data) {
    const c=data.coverage;
    if(!c)return;
    const parts=["已检查 "+c.checked+"/"+c.discovered+" 份会话文件",c.projects+" 个项目有可查发言"];
    if(c.pending)parts.push(c.pending+" 份待更新");
    if(c.skipped)parts.push(c.skipped+" 份跳过");
    $("coverage").textContent=parts.join(" · ");
    $("index").dataset.pending=c.pending?"1":"";
    $("index").textContent=c.pending?"继续更新":"更新索引";
  }
  $("index").onclick=async()=>{
    clear();const {id,signal}=start();
    $("index").disabled=$("submit").disabled=true;
    $("index").textContent="正在更新…";
    empty("正在更新本地索引","只处理所选来源中的新增和变更文件。首次建立索引可能需要分批完成。");
    try {
      const data=await post("index",{},signal);
      if(id!==generation)return;
      warn(data);coverage(data);
      if(data.coverage.pending)empty("已完成一批","点击「继续更新」检查剩余文件。现在也可以搜索已完成的部分。");
      else empty(data.partial?"索引已更新，部分文件跳过":"本地索引已更新","输入关键词查找会话。后续搜索会自动检查新增和变更的文件。");
    } catch(e) {
      if(e.name!=="AbortError" && id===generation){empty();showMessage(e.message,true);$("index").textContent="更新索引";}
    } finally {if(id===generation)$("index").disabled=$("submit").disabled=false;}
  };
  function results(data) {
    warn(data);coverage(data);
    if (!data.hits.length) {
      empty(data.partial?"已检查的会话中没有命中":"未找到匹配的原话",
            "可缩短关键词，或核对项目、来源、发言人和日期。没有找到片段也可能是原文件不可用。");
      return;
    }
    $("empty").hidden=true;$("board").hidden=false;
    $("count").textContent=(data.partial?"已找到 ":"")+data.hits.length+(data.has_more?"+":"")+
      (project===ALL?" 段会话":" 条原话");
    $("hits").replaceChildren();
    for (const hit of data.hits) {
      const b=node("button");b.type="button";b.hit=hit;
      const meta=node("span",null,"ev-hit-meta");
      if (hit.project) {
        const label=node("span",hit.project,"ev-hit-project");
        label.title=hit.project+" · "+hit.project_id.slice(0,6);b.append(label);
      }
      meta.append(node("strong",names[hit.variant || hit.source]),node("span",user(hit.role)));
      if(hit.turns_hit>1)meta.append(node("span",hit.turns_hit+(hit.turns_capped?"+":"")+" 条匹配"));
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
    $("submit").disabled=$("index").disabled=true;$("submit").textContent="查找中…";
    empty(project===ALL?"正在跨项目查找":"正在查阅本机文件",
          project===ALL?"会先更新发生变化的会话，再从原文件核对命中片段。":"可以随时清空或修改关键词。");
    try {
      const data=await post("search",{query,role:$("role").value,source:$("source").value,
        since:$("since").value,until:$("until").value,limit:"8",...(narrow?{project_id:narrow.id}:{})},signal);
      if(id===generation) results(data);
    } catch(e) {
      if (e.name!=="AbortError" && id===generation) {empty();showMessage(e.message,true);}
    } finally {
      if(id===generation){$("submit").disabled=$("index").disabled=false;$("submit").textContent="查找原话";}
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
