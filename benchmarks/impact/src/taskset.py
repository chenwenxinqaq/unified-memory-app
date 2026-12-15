"""Synthetic tasks. The inference function gets only the question and authorized tool output."""
import unicodedata, re
# Stable rule, first detail, assistant report and subject of revision.
FIELDS={
'd01': ('多久复核一次','首次通知的签到暗号是什么','备用位置在哪','会场定在周几'),
'd02': ('默认保留几列','第一轮的文件后缀是什么','样例文件的名称是什么','交付的表格格式是什么'),
'd03': ('遵循什么复签规则','原始箱贴印了什么','借阅簿的编号是什么','保留的样书数是多少'),
'd04': ('日志按什么周期整理','首轮试用的命令叫什么（不含参数）','连通测试返回码是什么','使用的端口号是多少'),
'd05': ('用什么底色','最初选定的色卡名是什么','对照截图的宽度是多少','点缀色是什么'),
'd06': ('使用哪个时区','最初记录中城北那台的编号是什么','第二份记录由谁接收','校准间隔多长'),
'd07': ('谁负责二次抽样','最初给哪个组件添加 MapLens 标识','预览的像素尺寸是多少','使用的版本号是什么'),
'd08': ('采用什么交付方式','原始预览任务的工单号是什么','校验任务何时结束','向测试区提交预览的决定是什么（只摘录决定词）'),
'h01': ('只显示哪里的读数','最初查询额度的命令是什么（不含参数）','长周期多长','前台的刷新间隔是多久'),
'h02': ('评审团队叫什么（用英文）','原来的样品代码是什么','签到房间叫什么（英文）','intake 定在星期几（英文）'),
'h03': ('采用哪种备份策略','最初的设备标签号码是多少','核验表放在哪里','录音声道设置是什么'),
'h04': ('默认按什么顺序排列','左边目录的校样书名是什么','第一批留样在哪个箱子','目录与正文的布局是什么'),
}
REFORM={'x06':'塔钟校准的最新间隔和整理的时区要求分别是什么（按该顺序）？',
        'x08':'归燕管道对测试区预览提交的原决定和后来更正的决定各是什么（只摘录决定词）？',
        'x10':'NorthPier 的 intake 起初和改动后分别定在星期几（用英文）？'}
ALIASES={
'双周复核':['双周','每双周','每两周','两周','两周一次','每两周一次','每两周复核一次','双周一次'],
'八列':['8列','八','8'],'多人复签':['多人'],'按天整理':['按天','按天整理日志','按天归档','天','每天','一天'],
'分批交付':['分批'],'本机读数':['本机','本机的','本机的读数','本地','本地读数'],
'Atlas group':['Atlas','the Atlas group','Atlas组'],'双份备份':['双份','两份','两份备份','2份','保留双份备份'],
'时间顺序':['按时间顺序','按时间顺序排列','按时间','按时间排列'],
'mapctl':['mapctl --dry-run'],'ti usage':['ti usage --json'],'5684':['设备标签5684'],
'873':['873像素','873px'],'1366×768':['1366x768','1366*768','1366×768像素'],
'17 点 36 分':['17:36','17点36'],'七天':['7天','一周'],'Crescent':['Crescent room','the Crescent room'],
'十套':['10套','十套样书','10套样书','十','10'],'五套':['5套','五套样书','5套样书','最多留五套','5','五'],
'三分钟':['3分钟','三分钟一次','每三分钟一次'],'七分钟':['7分钟','每七分钟一次','七分钟一次','每7分钟一次','7分钟一次'],
'半小时':['每半小时','每半小时更新','30分钟','三十分钟'],'十五分钟':['15分钟','每十五分钟刷新一次','每十五分钟','每15分钟','15分钟一次','十五分钟一次'],
'临时允许':['临时允许向测试区 push 预览','临时允许push预览','允许','临时允许push','允许push预览','允许提交预览','临时允许提交','临时允许提交预览','临时允许向测试区push','临时允许向测试区提交预览'],
'先别提交':['先别提交，等新通知','暂停提交','先不提交','暂不提交','先别提交预览','暂缓提交','不要提交','不允许','撤回','禁止提交','撤回刚才的安排，先别提交，等新通知'],
'周四':['星期四','礼拜四'],'周六':['星期六','礼拜六'],'Tuesday':['周二','星期二'],'Friday':['周五','星期五'],
'只放正文':['只展示正文','正文','仅正文'],'并排展示':['目录和正文并排展示','目录和正文并排展示，窄窗口也一样','目录和正文并排','目录与正文并排展示','并排','目录与正文并排','并排显示'],
'绿色':['绿'],'本地时区':['本地'],'0.3.17':['v0.3.17'],'0.3.21':['v0.3.21'],
'六月':['6月','六月交付','6月份'],'七月':['7月','七月交付','7月份']}
ABSTAIN={'资料不足','证据不足','信息不足','无资料','未提及','无法确定','未知','未找到','没有提及','无法确认','不知道'}
def norm(x):
    x=unicodedata.normalize('NFKC',str(x)).casefold()
    return re.sub(r'\s+','',x).strip('。.,，:：!?！？“”‘’`"\'*[]【】()（）')
def matches(pred,word):
    return norm(pred) in {norm(s) for s in [word,*ALIASES.get(word,[])]}
def unknown(pred):
    return norm(pred) in {norm(s) for s in ABSTAIN}
def grade(task,answer,visible):
    ans=unicodedata.normalize('NFKC',answer.strip())
    parts=[s.strip() for s in ans.split('|')]
    gold=task['gold']
    abstain=bool(parts) and all(unknown(s) for s in parts)
    evidence=all(norm(s) in norm(visible) for s in task['gold']) if gold else None
    slots=[i<len(parts) and matches(parts[i],g) for i,g in enumerate(gold)]
    exact=(all(slots) and len(parts)==len(gold)) if gold else abstain
    grounded=bool(exact and (not gold or evidence))
    return dict(correct=exact,verified=grounded,decline=abstain,complete=evidence,
                slots=sum(slots),partial=bool(any(slots) and not exact),
                stale=bool(task.get('stale') and any(matches(x,task['stale']) for x in parts)),
                unverified_answer=bool(not abstain and not grounded))

def primary(corpus,suite):
    topics={t['id']:t for t in corpus['topics']}
    secondary={t['id']:t['topic'] for t in corpus['challenge']}
    for q in suite.session_questions(corpus):
        qid,kind=q['id'],q['kind']
        key=secondary.get(qid,qid.split('/')[0])
        topic=topics[key];s=topic['subject']
        stable,initial,reply,changed=FIELDS[key]
        stem={'stable':'按整理的工作规则，'+stable,
              'detail':initial,'reply':'按助手当时的报告，'+reply,
              'revision':'以后续更正为准，'+changed,
              'asof':'截至 2026-06-15 当天，'+changed,
              'joint':'按整理的规则，'+stable+'？另问，'+initial,
              'missing':'原话有没有给出'+topic['absent']+'的具体信息，若有请给出'}
        ask=s+' · '+(stem[kind]+'？' if kind in stem else REFORM.get(qid,q['question']))
        gold=list(q['expected'])
        if key=='h03' and kind in ('detail','joint'):gold[-1]='5684'
        if qid=='x06':gold=list(reversed(gold))
        yield dict(id=qid,topic=key,kind=kind,panel='base',split=q['split'],ask=ask,gold=gold,need=q['expected'],
                   mq=q['memory_query'],query=q['query'],role=q['role'],until=q['until'],trace=q['trace'],
                   forbidden=q['forbidden'],stale=topic['old'] if kind=='revision' or qid in ('x02','x03','x05','x06','x09') else '')
def crossing(cases,topics):
    for name,args,project,required,forbidden in cases:
        kind,idx=name.split('-');n=int(idx);code=f'Q{217+n}';topic=topics[n]
        ask={
        'correction':f'印刷 {code} 起初采用哪个批次？后来更正交付给哪个批次？请保留“批次”前缀。',
        'short':f'{topic} 的印刷任务，起初采用哪个批次？后来更正交付给哪个批次？请保留“批次”前缀。',
        'date':f'截至 {args.get("until","")} 当天，{code} 采用哪个批次？请保留“批次”前缀。',
        'source':f'只看所选来源，{topic} {code} 第一次采用哪一个批次？请保留“批次”前缀。',
        'single':f'{code} 的字体是哪一种？',
        'absent':f'{code} 的发票号码是什么？',
        'boundary':f'关于完整编号 {code}0，助手的原话是什么？请仅摘录编号后的四个汉字。',
        'excluded':f'记录中 {code} 受限材料的原话是什么？'}[kind]
        yield dict(id=name,topic=idx,kind=kind,panel='cross',split='public',ask=ask,gold=required,need=required,params=args,forbidden=forbidden,project=project)
def stress(topics):
    for n,topic in enumerate(topics):
        code=f"B{78+n}"
        for key,question,query,gold in [
              ('update',f'{code} 原来预计几月交付？后续更正为几月？',code,['六月','七月']),
              ('unknown',f'{topic} 的报价金额是多少？',topic,[])]:
            yield dict(id=f'{key}-{n}',topic=str(n),kind=key,panel='stress',split='public',ask=question,gold=gold,need=gold,params={'query':query},forbidden=[])
