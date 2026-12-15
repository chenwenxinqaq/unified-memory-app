'use strict';
const D=JSON.parse(document.getElementById('data').textContent),C=D.control;
const $=s=>document.getElementById(s);
const E=x=>String(x??'').replace(/[&<>"']/g,k=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[k]));
const fmt=(v,d=0)=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:d,minimumFractionDigits:d});
const num=(n,d=0)=>Math.abs(n)<0.5*(10**-d)?fmt(0,d):(n>0?'+':'−')+fmt(Math.abs(n),d);
const pct=(x,y,d=1)=>!y?'—':fmt(100*x/y,d)+'%';
const ratio=(x,y)=>!y?'—':num(100*(x/y-1),1)+'%';
const sec=x=>x==null?'—':fmt(x/1000,2)+' 秒';
const methods={none:'不提供材料',memory:'只查记忆',history:'只查原话',both45:'0.1.45 · 指定项目',both46:'0.1.46 · 指定项目',wide:'0.1.46 · 所有项目',brief:'所有项目 · 精简展示',plan45:'0.1.45 · 自选查询',planwide:'0.1.46 · 跨项目自选',planbrief:'跨项目自选 · 精简',literal:'字面频次和时间',ranked:'综合排序',always:'总是读后续',adapt:'问最初时缩短回读',clarify:'只明确时间要求'};
const kinds={all:'所有问题',stable:'工作规则',detail:'初始细节',reply:'助手报告',revision:'后续更正',asof:'截止日期',joint:'双项问题',missing:'原话未提及',challenge:'改写与混合',development:'开发组',holdout:'保留组',correction:'批次变化',short:'短词检索',date:'历史截止',source:'指定来源，问首次',single:'单一事实',absent:'无记录',boundary:'相邻编号',excluded:'已排除材料',update:'跨项目更正',unknown:'主题有匹配但缺事实'};
const modes=[
 ['version','版本对照','main','both45','wide','同一批 96 题，检索词和何时追查原话都已给定。旧版从已知的正确目录出发，新版跨项目从无关目录出发，覆盖 12 个业务项目与 1 个干扰项目。切换到新版指定项目，可只比较版本。'],
 ['strategy','检索策略','main','memory','both46','固定问题、检索词和模型。只查记忆、只查原话、按需组合各有不同的成本。组合先读记忆，84 题再查原话。这里只测工具选择已给定的问答。'],
 ['plan','模型选词','plan','plan45','planwide','模型只看到带主题名的问题，自选记忆、原话或两者，再提取关键词。日期按题面解析，历史默认查双方。每题只做一次规划，各方案复用同一计划，各自都计入其耗时和 token。'],
 ['order','候选排序','sort','literal','ranked','另用 96 道跨项目题，固定同一索引、候选池和代表消息，只换最后的排序。回答模型既看到搜索片段，也看到第一条的回读。字面排序只是实验对照，不能代指旧版。'],
 ['render','精简展示','main','wide','brief','只在试验程序里把工具结果整理为短文本，保留会话来源、日期、说话人和正文，去掉签名引用、重复字段和部分元数据。生产环境仍返回完整结构，真实工具调用仍需保留授权和定位信息。'],
 ['stress','干扰与更正','stress','literal','ranked','每个主题有一段原始讨论、另一项目中的更正及五篇更新的复述。12 题问前后时间，另 12 题问没有证据的报价。']
].filter(m=>D.phases[m[2]]);
let current=modes[0],page=0,pageSize=6,chosen=[],left,right;
function table(labels,rows,highlight=-1){
 return '<div class="table" tabindex="0"><table><thead><tr>'+labels.map(x=>'<th scope="col">'+E(x)+'</th>').join('')+'</tr></thead><tbody>'+rows.map((r,i)=>'<tr'+(i===highlight?' class="em"':'')+'>'+r.map((c,j)=>j?'<td>'+E(c)+'</td>':'<th scope="row">'+E(c)+'</th>').join('')+'</tr>').join('')+'</tbody></table></div>';
}
function bar(s,value,width,alt=false){
 return '<div class="vbar"><label><span>'+E(s)+'</span><b>'+E(value)+'</b></label><div aria-hidden="true" class="track"><i class="'+(alt?'alt':'')+'" style="width:'+Math.max(0,Math.min(100,width))+'%"></i></div></div>';
}
function two(title,A,B,v1,v2,x1,x2,cap){
 const m=cap||Math.max(x1,x2,1);
 return '<div class="chart"><h3>'+E(title)+'</h3>'+bar(A,v1,x1*100/m)+bar(B,v2,x2*100/m,true)+'</div>';
}
const statusList={all:'全部',up:'严格 · 由错到对',down:'严格 · 由对到错',factUp:'内容 · 由错到对',factDown:'内容 · 由对到错',failed:'两边都没通过',ok:'两边都通过',formats:'仅格式问题',no:'无答案题',enough:'证据齐全仍未通过'};
function opt(entries){return entries.map(([k,v])=>'<option value="'+E(k)+'">'+E(v)+'</option>').join('')}
function intro(){
 $('ver').textContent='本机实验   /   v'+C.versions.join(' → v')+'   /   '+D.meta.model.device;
 const order=D.phases.sort?.methods,main=D.phases.main?.methods;
 $('lead').textContent=C.same?'旧版和新版在原 299 题上逐题持平。下面把检索速度、证据覆盖、模型回答和任务交付分开比较，避免将一个环节的提升算到整个任务上。':'本次检索回归与上版出现差异，请联同逐题数据检查。';
 let cols=[['原版回归 · 逐题快照',C.same?'299 题持平':'有变化','203 道记忆题，96 道会话题。另通过 '+C.guards+' 项范围检查。']];
 if(order)cols.push(['跨项目排序 · 严格通过',order.literal.v+' → '+order.ranked.v+' / '+order.ranked.n,'同一候选集，每题总 token '+ratio(order.ranked.total,order.literal.total)+'。']);
 if(main)cols.push(['已知目录 → 跨项目 · 固定检索',main.both45.v+' → '+main.wide.v+' / '+main.wide.n,'每题总 token '+ratio(main.wide.total,main.both45.total)+'，耗时中位数 '+ratio(main.wide.p50,main.both45.p50)+'。']);
 $('summary').innerHTML=cols.map(c=>'<div><h3>'+E(c[0])+'</h3><b>'+E(c[1])+'</b><p>'+E(c[2])+'</p></div>').join('');
}
function choose(mode){
 current=mode;
 $('tabs').innerHTML=modes.map((m,i)=>'<button type="button" aria-pressed="'+(m===mode)+'" data-idx="'+i+'">'+E(m[1])+'</button>').join('');
 Array.from($('tabs').children).forEach(b=>b.onclick=()=>choose(modes[+b.dataset.idx]));
 const d=D.phases[mode[2]];
 $('context').textContent=mode[5]+(mode[0]==='plan'&&D.routing?' 本轮有 '+(D.routing.modes.invalid||0)+' 次计划未通过解析，每题规划平均用 '+fmt(D.routing.avg_tokens,1)+' 个 token。':'');
 if(mode[0]==='plan'&&D.routing){
   const dist=(name,v)=>[name,v.memory||0,v.history||0,v.both||0,v.invalid||0];
   const choices=Object.entries(D.routing.matrix).map(([k,v])=>dist(kinds[k]||k,v));
   const issues=[['invalid','计划未通过解析'],['source','选的来源缺少必要信息'],['retrieval','来源选全，但检索或回读没找齐'],['answer','证据齐全，回答内容仍有误'],['padding','内容正确，多出占位符等格式问题'],['pass','严格通过']];
   const variants=['plan45','planwide','planbrief'];
   $('context').insertAdjacentHTML('beforeend','<details><summary>查看 96 题的模型选词与工具选择</summary>'+
    table(['题型','只用记忆','只用原话','两者都用','未通过解析'],[...choices,dist('总计',D.routing.modes)],choices.length)+
    '<p class="micro">每题允许一次选词。解析器要求关键词是问题里连续出现的原文，每个词至少两个字符。格式或选词未通过解析时不调用检索工具，仍要求模型回答。</p>'+
    table(['82 道有答案题',...variants.map(k=>methods[k])],issues.map(([k,s])=>[s,...variants.map(m=>D.diagnosis[m][k]||0)]),5)+
    '<p class="micro">两表不随下方筛选变化。第二张表在答题之后逐题核对整份合成材料，按最早出现的问题互斥计数。12 题只需记忆，57 题只需会话，13 题需要两者。另 14 道无答案题单独统计。</p></details>');
 }
 const options=opt(Object.keys(d.methods).map(k=>[k,methods[k]]));
 $('left').innerHTML=options;$('right').innerHTML=options;
 $('left').value=mode[3];$('right').value=mode[4];
 $('subset').innerHTML=opt(['all',...Object.keys(d.split).filter(k=>k!=='public'),...Object.keys(d.kinds)].map(k=>[k,kinds[k]||k]));
 change();
}
function tile(name,b,a,d,higher){
 return '<div class="tile"><h3>'+E(name)+'</h3><div class="pair"><strong>'+E(b)+'</strong><span class="delta '+(higher==null?'':higher?'gain':'loss')+'">'+E(d)+'</span></div><div class="micro">基准 '+E(a)+'</div></div>';
}
const improvement=(b,a)=>b===a?null:b>a;
function change(source=''){
 const d=D.phases[current[2]];
 if($('left').value===$('right').value){
   const other=source==='right'?'left':'right',next=[left,right,...Object.keys(d.methods)].find(k=>d.methods[k]&&k!==$('left').value);
   $(other).value=next;
 }
 left=$('left').value;right=$('right').value;
 const x=$('subset').value,l=methods[left],r=methods[right];
 const data=x==='all'?d.methods:d.kinds[x]||d.split[x];
 const a=data[left],b=data[right];
 const rows=D.records[current[2]].filter(i=>{const q=D.questions[i.id];return x==='all'||q.kind===x||q.split===x});
 const map=new Map(rows.filter(i=>i.method===left).map(i=>[i.id,i]));
 chosen=rows.filter(i=>i.method===right).map(i=>({a:map.get(i.id),b:i,q:D.questions[i.id]})).sort((p,q)=>p.b.id.localeCompare(q.b.id));
 const up=chosen.filter(p=>!p.a.verified&&p.b.verified).length,down=chosen.filter(p=>p.a.verified&&!p.b.verified).length;
 const fw=chosen.filter(p=>!p.a.substance&&p.b.substance).length,fl=chosen.filter(p=>p.a.substance&&!p.b.substance).length;
 const nm=m=>m.v+' / '+m.n;
 $('compare').innerHTML='<div class="tiles">'+tile('严格通过',nm(b),nm(a),num((b.v-a.v)*100/b.n,1)+' pp',improvement(b.v,a.v))
 +tile('耗时中位数',sec(b.p50),sec(a.p50),ratio(b.p50,a.p50),improvement(a.p50,b.p50))
 +tile('每题总 token',fmt(b.avg,1),fmt(a.avg,1),ratio(b.total,a.total),improvement(a.total,b.total))
 +tile('内容正确',b.substance+' / '+b.n,a.substance+' / '+a.n,num(b.substance-a.substance)+' 题',improvement(b.substance,a.substance))+'</div>'+
 '<div class="brief"><b>严格评分</b><span>由错到对 '+up+' 题</span><span>由对到错 '+down+' 题</span><span>判定不变 '+(b.n-up-down)+' 题</span><span>pp 表示百分点</span></div>'+
 '<div class="brief"><b>只看内容</b><span>由错到对 '+fw+' 题</span><span>由对到错 '+fl+' 题</span><span>判定不变 '+(b.n-fw-fl)+' 题</span></div>';
 $('composition').innerHTML='<h3>从证据到正确答案</h3><div class="split">'+
 (a.pos?two('可答题中找齐证据',l,r,a.evidence+' / '+a.pos,b.evidence+' / '+b.pos,a.evidence,b.evidence,b.pos):two('缺少答案仍给出结果',l,r,a.wronge+' / '+a.neg,b.wronge+' / '+b.neg,a.wronge,b.wronge,b.neg))+
 (a.pos?two('可答题中严格答对',l,r,a.yes+' / '+a.pos,b.yes+' / '+b.pos,a.yes,b.yes,b.pos):two('正确表示资料不足',l,r,a.abstain+' / '+a.neg,b.abstain+' / '+b.neg,a.abstain,b.abstain,b.neg))+'</div>'+
 '<p class="info">对照组中，'+(b.pos?'有 '+b.ignored+' 道题材料已齐，答案仍未通过。':'')+(b.neg?b.neg+' 道无答案题中，'+b.abstain+' 道正确拒答，'+b.wronge+' 道仍给出其他回答。':'这组没有无答案题。')+'</p><p class="micro">严格通过要求答案有据、字段和顺序完整、无多余值，或在无答案时正确拒答。内容正确另行忽略首尾分隔符、单值答案旁的多余空项或缺省标记。</p>';
 const stats=[
  ['严格通过率',pct(a.v,a.n),pct(b.v,b.n)],['内容正确率',pct(a.substance,a.n),pct(b.substance,b.n)],
  ['去掉同义写法后严格通过',a.canonical+' / '+a.n,b.canonical+' / '+b.n],
  ['有答案但拒答',a.miss_pos,b.miss_pos],['给出回答但没答全或有误',a.wrong_pos,b.wrong_pos],
  ['无答案却给出其他回答',a.wronge,b.wronge],['每题规划 token',fmt(a.plan_tokens,1),fmt(b.plan_tokens,1)],
  ['每题输入 token（含规划）',fmt(a.inavg,1),fmt(b.inavg,1)],['每题输出 token（含规划）',fmt(a.outavg,1),fmt(b.outavg,1)],
  ['总 token',fmt(a.total),fmt(b.total)],['总 token / 严格通过数',fmt(a.tokens_per_pass),fmt(b.tokens_per_pass)],
  ['总 token / 内容正确数',fmt(a.tokens_per_content),fmt(b.tokens_per_content)],['总耗时 / 严格通过数（秒）',fmt(a.seconds_per_pass,2),fmt(b.seconds_per_pass,2)],
  ['工具调用总数',a.calls,b.calls],['工具执行均值',fmt(a.mcp,1)+' ms',fmt(b.mcp,1)+' ms'],
  ['规划耗时均值',sec(a.plan_ms),sec(b.plan_ms)],['回答生成均值',sec(a.gen),sec(b.gen)],
  ['平均耗时',sec(a.mean),sec(b.mean)],['P95 耗时',sec(a.p95),sec(b.p95)],['合计耗时',fmt(a.seconds,1)+' 秒',fmt(b.seconds,1)+' 秒']];
 const pair=x==='all'&&d.pairs.find(p=>p.reference===left&&p.candidate===right);
 const ci=(k,u)=>pair.ci[k].map(z=>num(z,1)+u).join(' 至 ');
 $('numbers').innerHTML=table(['指标',l,r],stats)+(pair?'<p class="micro">按 '+pair.ci.topics+' 个主题做 5,000 次配对重采样。95% 区间为严格通过率变化 '+ci('pp',' pp')+'，总 token 变化 '+ci('tokens','%')+'，平均耗时变化 '+ci('mean','%')+'。主题重复使用同一题型，因此区间只描述本组数据，不能外推到所有真实对话。</p>':'');
 $('tasknote').textContent=current[1]+' · '+kinds[x]+' · '+l+' → '+r;
 $('q').value='';$('status').innerHTML=opt(Object.entries(statusList));page=0;showCases();
}

function transition(a,b){return a.verified?(b.verified?'ok':'down'):(b.verified?'up':'failed')}
function showCases(){
 const key=$('status').value,query=$('q').value.trim().toLowerCase();
 const filtered=chosen.filter(({a,b,q})=>{
  const pass=key==='all'||transition(a,b)===key||(key==='formats'&&((a.substance&&!a.verified)||(b.substance&&!b.verified)))||
   (key==='factUp'&&!a.substance&&b.substance)||(key==='factDown'&&a.substance&&!b.substance)||
   (key==='no'&&!q.gold.length)||(key==='enough'&&b.complete&&!b.verified);
  return pass&&[a.id,q.ask,q.gold.join(' '),a.answer,b.answer,a.route,b.route].join(' ').toLowerCase().includes(query);
 });
 const max=Math.max(1,Math.ceil(filtered.length/pageSize));page=Math.min(Math.max(0,page),max-1);
 const desc=r=>r.verified?'严格通过':r.substance?'内容正确，格式不符':r.decline?'资料不足':r.complete?'材料齐全，答案有误':'未通过';
 const answer=r=>'<div class="col"><small>'+E(methods[r.method])+'</small><b>'+E(r.answer||'〈空回答〉')+'</b><span class="micro">'+E(desc(r))+' · '+fmt(r.tokens)+' tokens · '+sec(r.wall_ms)+'</span>'+(r.route?'<span class="micro">选词 '+E(r.route)+'</span>':'')+'</div>';
 $('cases').innerHTML=filtered.slice(page*pageSize,(page+1)*pageSize).map(({a,b,q})=>{
   const how=transition(a,b),c=how==='up'?'gain':how==='down'?'loss':'';
   const source=a.peek===b.peek?'<pre>'+E(a.peek||'未提供材料')+'</pre>':'<div class="split">'+[a,b].map(t=>'<div><b>'+E(methods[t.method])+'</b><pre>'+E(t.peek||'未提供材料')+'</pre></div>').join('')+'</div>';
   const proof='<details class="proof"><summary>查看材料摘录</summary><small>展示去重和整理后的前 1,700 个字符。相同摘录只显示一遍。完整模式下模型还会收到返回结构和定位信息。</small>'+source+'</details>';
   return '<div class="case"><div class="col"><span class="pill '+c+'">'+E(statusList[how].replace('严格 · ',''))+'</span><span class="mono">'+E(a.id)+'</span></div>'+
    '<div class="col"><h4>'+E(q.ask)+'</h4><small>参考 '+E(q.gold.join(' | ')||'资料不足')+'</small></div>'+answer(a)+answer(b)+proof+'</div>';
 }).join('')||'<p class="note">当前没有符合筛选条件的题目。</p>';
 $('pageinfo').textContent=filtered.length+' 题 · '+(page+1)+' / '+max+' 页';
 $('prev').disabled=page===0;$('next').disabled=page+1>=max;
}
function controls(){
 const c=C.speed,m=c.measured,x=C.paired,s=D.speed;
 let content='<p class="text">同一批 '+c.files+' 份合成文件，共 '+fmt(c.mib,2)+' MiB。冷建索引另用 '+fmt(c.cold_index_ms)+' 毫秒。下面的查询均在索引建好后开始。</p>';
 content+='<h3>只看查找环节</h3>'+table(['方式','查询次数','中位数','P95'],[['逐文件扫描',m.linear.calls,fmt(m.linear.median_ms,2)+' ms',fmt(m.linear.p95_ms,2)+' ms'],['索引检索',m.indexed.calls,fmt(m.indexed.median_ms,2)+' ms',fmt(m.indexed.p95_ms,2)+' ms']],1);
 if(s){
 const a=s.linear,b=s.indexed,k=s.matched;
 content+='<h3>加入模型作答后</h3><div class="split">'+two('查询耗时中位数','扫描','索引',fmt(a.search,1)+' ms',fmt(b.search,1)+' ms',a.search,b.search)+two('整题耗时中位数','扫描','索引',sec(a.p50),sec(b.p50),a.p50,b.p50)+'</div>'+
 '<p class="info">'+k.count+' 对查询中，索引方式有 '+k.faster+' 对更快。配对耗时差的中位数为 '+fmt(k.savings,1)+' 毫秒（扫描减索引）。平均总耗时变化 '+ratio(b.mean,a.mean)+'。</p>'+
 '<p class="micro">四种固定问题交替重复，去掉会暴露检索路径的覆盖计数字段后，逐对核对模型输入哈希完全相同。'+k.identical+' 对答案相同，'+k.same_tokens+' 对消耗相同。两组严格通过数分别为 '+a.verified+'/'+a.n+' 和 '+b.verified+'/'+b.n+'。样本只覆盖这四种问题，不能代表复杂项目任务。</p>'+
 table(['方法','平均总 token','平均耗时','P95 耗时','整组耗时'],[[a,'扫描'],[b,'索引']].map(([r,label])=>[label,fmt(r.avg,1),sec(r.mean),sec(r.p95),fmt(r.total,2)+' 秒']));
 }
 const ks=[['old-both','旧版 · 已知目录'],['local-both','新版 · 已知目录'],['wide-both','新版 · 跨项目']];
 if(D.projects){
   const z=D.projects;
   content+='<h3>不知道原话属于哪个项目时</h3><p class="text">把同一批材料分到 13 个可访问目录。96 题里有 84 题需要查会话，以下只算这些题的会话搜索与回读。70 道有答案的题仅检查其中的历史事实，另外 14 道没有答案。</p>'+
    table(['查找路径','历史证据齐全','搜索次数','回读次数','中位耗时','P95','Qwen 分词',...('o200k' in z.wide46?['o200k_base']:[])],[['known45','旧版 · 已知正确项目'],['first45','旧版 · 依次查到首个命中'],['every45','旧版 · 遍历全部项目'],['wide46','新版 · 一次跨项目搜索']].map(([k,n])=>{
      const m=z[k],f=x=>Number(x.toFixed(2)).toLocaleString('zh-CN');
      return [n,f(m.evidence)+'/70',f(m.searches),f(m.reads),fmt(m.ms,1)+' ms',fmt(m.p95,1)+' ms',f(m.qwen),...('o200k' in m?[f(m.o200k)]:[])];
    }),3)+
    '<p class="micro">这是对未知项目位置的补测。旧版的逐项目访问用实验脚本模拟，各项目已分别授权，不计切换进程的耗时。先打乱顺序，再按实测调用累计。遇到首个命中即停止的路径复用前几次扫描。遍历全部后按时间取首条。新版从无关目录使用已建好的索引。每组四轮，次数和分词数为单轮均值。分词按每次工具返回的文本累加，包含空结果，不代表这些内容都会交给模型。<a href="project-lookup.csv" download>查找明细</a></p>';
 }
 content+='<details><summary>查看原 96 道会话题的工具耗时与调用量</summary>'+table(['条件','证据齐全','每轮工具调用','中位数','P95','每轮估算 token'],ks.map(([k,n])=>[n,x[k].evidence+'/82',x[k].calls,fmt(x[k].p50,2)+' ms',fmt(x[k].p95,2)+' ms',fmt(x[k].tokens)]))+
 '<p class="note">相同的 96 道题交错执行 '+x['old-both'].rounds+' 轮。指定项目和跨项目的证据正文在 '+C.matched.eqwide+' 题上一致，比较时忽略建库时间。此表为进程内查找及回读，不含模型生成。</p></details>';
 $('speed').innerHTML=content;
}
function extras(){
 const r=D.forms,labels={stable:'整理规则',detail:'原始细节',report:'助手核对',old:'原决定',new:'更正后',absent:'缺失值'};
 if(!r){$('forms').hidden=true;return;}
 const ks=['memory','both45','wide','brief'];
 $('formsummary').innerHTML='<p class="text">同一批 12 个主题，改成交付一张机器可解析的 JSON 交接单。每个主题打乱字段顺序。要求整理规则、原始细节、助手报告、旧决定、新决定全部有据，没提供的信息必须填 null。任一字段出错，整张不通过。</p>'+
 table(['方式','结构合格','字段正确','整单通过','平均 token','中位耗时'],ks.map(k=>[methods[k],r[k].shape+'/12',r[k].slots+'/72',r[k].verified+'/12',fmt(r[k].avg,1),sec(r[k].p50)]))+
 table(['逐项检查',...ks.map(k=>methods[k])],Object.entries(labels).map(([s,n])=>[n,...ks.map(k=>r[k].fields[s]+'/12')]));
 $('formtopic').innerHTML=opt(Object.entries(D.form_questions).map(([k,v])=>[k,v.topic]));
 $('formlane').innerHTML=opt(ks.map(k=>[k,methods[k]]));$('formlane').value='wide';
 function form(){
   const f=D.form_questions[$('formtopic').value],sample=D.form_cases.find(x=>x.id===f.id&&x.method===$('formlane').value);
   $('formreview').innerHTML='<p class="note">'+E(f.ask.split('\n').slice(1).join(' · '))+'</p><pre>'+E(sample.answer)+'</pre>'+
    table(['键','目标字段','参考','判定'],Object.entries(f.fields).map(([k,o])=>[k,labels[o.slot],o.gold??'null',sample.scores[o.slot]?'对':'未通过']));
 }
 $('formtopic').onchange=$('formlane').onchange=form;form();
}
function costs(){
 const a=C.cal,ks=[['local-memory','只查记忆'],['local-history','只查原话'],['old-both','旧版 · 指定目录'],['local-both','新版 · 指定目录'],['wide-both','新版 · 跨项目'],['cross-literal','排序题 · 字面'],['cross-ranked','排序题 · 综合']];
 let o='o200k' in a['local-memory'];
 const r=a['cross-ranked'],l=a['cross-literal'];
 $('calibrated').innerHTML='<p class="text">以下每行分别汇总 96 题的原始工具返回文字。只计每次工具返回的文本，排除提示词、工具名称、提问和模型回答。最后两行用的是另一批跨项目排序题。</p>'+
 table(['检索方式','字符估算','Qwen 分词',...(o?['o200k_base 分词']:[])],ks.map(([k,n])=>[n,fmt(a[k].estimated),fmt(a[k].qwen),...(o?[fmt(a[k].o200k)]:[])]))+
 '<p class="info caution">从字面改为综合排序，字符估算变化 '+ratio(r.estimated,l.estimated)+'，Qwen 分词变化 '+ratio(r.qwen,l.qwen)+(o?'，o200k_base 分词变化 '+ratio(r.o200k,l.o200k):'')+'。重复摘要、编号和签名引用的分词密度不同。独立校准运行中的随机引用也会带来少量波动。</p>'+
 '<p class="micro">这里只校准字符估算，不推断 Codex、Antigravity 或其他服务的套餐扣量、缓存命中和费用。上方答题实验采用本地推理运行时实际处理的输入加生成 token。</p>';
}

function notes(){
 const m=D.meta.model;
 let text='';
 if(D.collisions){
   const z=D.collisions,first=z.cold[0],last=z.cold[z.cold.length-1];
   const rows=[];
   for(const n of [0,8,56])for(const shape of ['together','separate']){
     const by=lane=>z.summary.find(v=>v.shape===shape&&v.noise===n&&v.mode===lane);
     rows.push([n,shape==='together'?'同一条消息':'不同消息',...['single','joint','second'].map(l=>by(l).complete+'/4'),by('single').partial+'/4']);
   }
   text+='<h3>补测 · 短编号会漏掉什么</h3><p class="text">用 720 份合成记录模拟搜索 EP4 之类的短编号。每个目标都带有两个编号，第一个会被较新的项目复用，第二个是刻意设置的唯一标记。表内前三个结果列统计首条回读同时包含原值与更正值的次数。每格四题，覆盖四个客户端。</p>'+
    table(['较新同号会话','两个编号的位置','只搜首号','同时搜两个','只搜唯一号','首号标为部分扫描'],rows)+
    '<p class="info caution">冷启动时把目标放在最早的文件里。首查覆盖 '+first.checked+' / '+first.discovered+' 份，命中 '+first.hits+' 条，待处理 '+first.pending+' 份。第 '+last.search+' 次查到 '+last.checked+' 份，命中 '+last.hits+' 条。上表在完成索引后测量。<br>多个词必须在同一条消息出现。记不清是否同一句时，可拆开查较独特的词，再看上下文。结果标为部分扫描、仍有更多候选或尚有文件未处理时，不能由空结果推断原话不存在。</p><p class="micro">同号干扰项都是短对话。这个特意挑选的难例不能代表日常遗漏率。<a href="query-terms.csv" download>逐题明细</a></p>';
 }
 if(D.temporal){
   const t=D.temporal;
   text+='<h3>补测 · 最初与最终能否分清</h3><p class="text">先在原题里发现模型多答了后来的值，再用 12 个新主题核对。缩短回读只改问最初的问题，取前后各一条，不额外追到最后的用户发言。另一组保留全部材料，仅强调按问题要求的时间和数量作答。</p>'+
   table(['题型','总是追后续','问最初时缩短回读','只明确作答要求'],[['source','原来的首次题'],['initial','新主题 · 问最初'],['final','新主题 · 问最终'],['both','新主题 · 两项都问']].map(([k,n])=>[n,...['always','adapt','clarify'].map(x=>t[k][x].ok+'/12'+(t[k][x].copied?' *':''))]))+
   '<p class="micro">* 请求没有变化，复用同一回答。补测用于诊断，未合入程序。<a href="temporal.csv" download>补测答卷</a> · <a href="temporal-questions.json" download>补测题目</a></p>';
 }
 text+='<h3>本次运行</h3><ul><li>代码提交 '+C.revisions.map(x=>'<code>'+E(x.slice(0,7))+'</code>').join(' 和 ')+'。隔离目录中运行原检索逻辑。固定题库的 152 道可答记忆题中，首位命中 '+C.memory.hit1+'，前五命中 '+C.memory.hit5+'。51 道无答案记忆题中，仍有 '+C.memory.noise+' 道返回候选。</li>'+
 '<li>模型为 '+E(m.variant)+'，MLX '+E(m.runtime.mlx)+'，贪心解码，逐题独立。仅使用合成材料，没有访问真实会话或调用商业模型。'+(D.invocations?'正式实验中的回答、选词和补测共调用本地模型 '+fmt(D.invocations)+' 次。':'')+'</li>'+
 '<li>将原来模糊的“核对细节”等题面具体化，要求提取可比对的短值。比如设备标签必须答出号码。每道题都提示主题名。模型选词组没有得到题库检索词或标准答案。不能用这组结果推断未知主题或真实开放任务的效果。</li>'+
 '<li>严格评分以预设值及同义写法比对，双项要求顺序正确。首轮 96 题含 82 道可答、14 道无答案。原始工作规则从记忆查，历史另有更正。基础题、排序题、干扰题分别统计，不合并为一个准确率。</li>'+
 '<li>宽松的内容分属于事后敏感性检查。忽略多余分隔符，以及单值旁的空项或“资料不足”，仍拒绝两个冲突值。格式通过不保证模型能完成开放写作、编码或执行操作。</li>'+
 '<li>计时从发起查询到完成答案，含本机进程通信、分词及解码，模型选词组还包含规划。排除安装、加载、建库和网络。方法顺序按题打乱。每题每种方法答一次，重复的模板共享主题。单机速度会随负载波动。</li>'+
 '<li>精简展示是离线试验，不会改变现有 MCP 权限或默认行为。模型看到的内容已先由测试程序挑选并展开，不能据此决定在实际接口中删掉签名引用、来源或授权检查。</li></ul>';
 $('info').innerHTML=text;
}
$('left').onchange=()=>change('left');$('right').onchange=()=>change('right');
$('subset').onchange=()=>change();
$('switch').onclick=()=>{$('left').value=right;$('right').value=left;change()};
$('status').onchange=$('q').oninput=()=>{page=0;showCases()};
$('prev').onclick=()=>{page--;showCases()};
$('next').onclick=()=>{page++;showCases()};
intro();choose(modes[0]);controls();extras();costs();notes();
