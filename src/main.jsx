import Updates,{version} from './Updates';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { AssistantRuntimeProvider, useExternalStoreRuntime, ThreadPrimitive, ComposerPrimitive } from '@assistant-ui/react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ArrowUp, ArrowUpRight, BookOpen, Check, ChevronDown, ChevronRight, Code2, Copy, FileText, FlaskConical, History, Layers, Menu, Plus, Search, ShieldCheck, Sparkles, X } from 'lucide-react';
import './style.css';
import {getJson} from './api';
import Library from './Library';
import ModelPicker from './ModelPicker';

const phaseNames = {queued:'等待执行',retrieval:'检索与重排',generation:'生成首次回答',review_A:'审核 A：覆盖、条件与冲突',review_B:'审核 B：依据、归因与引用',review_merge:'合并审核意见',finished:'已结束'};
const statusNames = {queued:'等待执行',running:'处理中',generation_error:'首次回答未完成',execution_error:'执行未完成',interrupted:'任务已中断', review_revise: '审核已修订', review_keep: '审核保留初答', review_error: '审核未完成', review_unconfirmed: '存在待确认项', review_partial: '部分内容待确认' };
const reviewText = stage => { const raw = stage?.visible_response || stage?.review || {说明:'该阶段没有可显示的输出'}; return typeof raw === 'string' ? raw : JSON.stringify(raw, null, 2); };
const topics = ['文件上传', '请求校验', '跨域配置', '参数声明'];
const featuredIds = ['q01', 'q04', 'q05', 'q10'];
const convertMessage = message => message;
const titleOf = s => s.title || s.doc_id.replace(/^fastapi-(doc|issue|source)-/, '').replaceAll('-', ' ');
const kindOf = s => s.source_type==='user_upload' ? '用户上传' : s.doc_id.includes('-issue-') ? '历史 Issue' : s.doc_id.includes('-doc-') ? '官方文档' : '源码';
const safeUrl = value => { try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : undefined; } catch { return undefined; } };

// Only prose citations become links. Code blocks, inline code and existing links stay intact.
function citationPlugin() {
  return tree => {
    function visit(parent) {
      if (['code', 'inlineCode', 'link', 'linkReference'].includes(parent.type) || !parent.children) return;
      parent.children = parent.children.flatMap(child => {
        if (child.type !== 'text') { visit(child); return [child]; }
        const pieces = []; let start = 0;
        const pattern = /[\[［【][sSＳｓ]([0-9０-９]+)[\]］】]/g;
        for (const match of child.value.matchAll(pattern)) {
          if (match.index > start) pieces.push({type: 'text', value: child.value.slice(start, match.index)});
          const id = 'S' + match[1].normalize('NFKC');
          pieces.push({type: 'link', url: '#evidence-' + id, children: [{type:'text', value: id}]});
          start = match.index + match[0].length;
        }
        pieces.push({type:'text', value: child.value.slice(start)}); return pieces;
      });
    }
    visit(tree);
  };
}

function App({data}) {
  const [jobs, setJobs] = useState([]);
  const [libraryOpen,setLibraryOpen] = useState(false);
  const [health, setHealth] = useState({status:'connecting',message:'正在连接服务'});
  const [sending, setSending] = useState(false);
  const [syncNotice,setSyncNotice] = useState('');
  const [answerModel,setAnswerModel] = useState(()=>localStorage.getItem('atlas-answer-model')||'');
  const [reviewModel,setReviewModel] = useState(()=>localStorage.getItem('atlas-review-model')||'');
  const [reviewEffort,setReviewEffort] = useState(()=>localStorage.getItem('atlas-review-effort')??'low');
  const [refreshing,setRefreshing] = useState(false);
  const modelOptions=health.models||[];
  const reviewInfo=modelOptions.find(m=>m.id===reviewModel);
  const levels=reviewInfo?.effort_levels||[];
  const effortValue=levels.includes(reviewEffort)?reviewEffort:'';
  const canSubmit=health.status==='ready'&&modelOptions.some(m=>m.id===answerModel)&&!!reviewInfo;
  useEffect(()=>{
    if(!modelOptions.length)return;
    if(!modelOptions.some(m=>m.id===answerModel))setAnswerModel(modelOptions[0].id);
    if(!modelOptions.some(m=>m.id===reviewModel))setReviewModel(modelOptions[0].id);
    if(reviewInfo&&reviewEffort&&!levels.includes(reviewEffort))setReviewEffort('');
  },[health.models,answerModel,reviewModel,reviewEffort]);
  const refreshModels=async()=>{
    setRefreshing(true);
    try {await getJson('/api/models/refresh',{method:'POST',headers:{'X-Atlas-Request':'1'}});setHealth(await getJson('/api/health'));}
    catch(error){setNotice(error.message);}
    finally{setRefreshing(false);}
  };
  const pendingRequest = useRef(null);
  const records = [...jobs, ...data.records.map(r => ({...r, live:false}))];
  const active = jobs.filter(r => ['queued','running'].includes(r.status));
  const updateJob = job => setJobs(previous => [job, ...previous.filter(r => r.id !== job.id)].sort((a,b) => b.created_at-a.created_at));
  useEffect(() => {
    let cancelled=false,timer,inFlight=false,restored=false,failures=0;
    async function sync(){
      if(cancelled||inFlight)return;
      clearTimeout(timer);inFlight=true;
      try {
        const h=await getJson('/api/health');if(cancelled)return;setHealth(h);failures=0;
        try {
          const j=await getJson('/api/jobs');if(cancelled)return;
          setJobs(j.records);setSyncNotice('');
          if(!restored){const last=localStorage.getItem('atlas-current');if(j.records.some(r=>r.id===last))setCurrentId(last);restored=true;}
        } catch(error){if(!cancelled)setSyncNotice('服务已连接，记录暂未同步；会自动重试。'+error.message);}
      } catch(error){if(!cancelled){failures++;setHealth(previous=>({...previous,status:error.kind==='auth'?'auth':'offline',message:error.message}));}}
      finally{inFlight=false;if(!cancelled)timer=setTimeout(sync,Math.min(15000,2500*Math.max(1,failures)));}
    }
    const onVisible=()=>{if(document.visibilityState==='visible')sync();};
    sync();window.addEventListener('online',sync);document.addEventListener('visibilitychange',onVisible);
    return ()=>{cancelled=true;clearTimeout(timer);window.removeEventListener('online',sync);document.removeEventListener('visibilitychange',onVisible);};
  }, []);
  useEffect(()=>{localStorage.setItem('atlas-answer-model',answerModel);localStorage.setItem('atlas-review-model',reviewModel);localStorage.setItem('atlas-review-effort',reviewEffort);},[answerModel,reviewModel,reviewEffort]);
  const [currentId, setCurrentId] = useState(null);
  const [answerTab, setAnswerTab] = useState('final');
  const [evidenceId, setEvidenceId] = useState(null);
  const [notice, setNotice] = useState('');
  const [mobileNav, setMobileNav] = useState(false);
  const [filter, setFilter] = useState('');
  const [reviewTab, setReviewTab] = useState('A');
  const [reviewMode, setReviewMode] = useState('full');
  const [copied, setCopied] = useState(false);
  const dialog = useRef(null), settings=useRef(null);
  const answerRef = useRef(null);
  const current = records.find(r => r.id === currentId);
  const source = current?.sources.find(s => s.citation_id === evidenceId);
  const messages = useMemo(() => current ? [
    {role: 'user', content: [{type:'text', text:current.question}], id: current.id + '-q'},
    {role: 'assistant', content: [{type:'text', text:current.final || current.draft}], id: current.id + '-a'}
  ] : [], [current]);
  const selectRecord = id => { setCurrentId(id); if(id)localStorage.setItem('atlas-current',id);else localStorage.removeItem('atlas-current'); setAnswerTab('final'); setNotice(''); setMobileNav(false); setEvidenceId(null); setCopied(false); setReviewTab('A'); window.scrollTo({top:0}); };
  const runtime = useExternalStoreRuntime({messages, convertMessage, isRunning:sending, onNew: async message => {
    const input = message.content.filter(p => p.type === 'text').map(p => p.text).join('').trim();
    if(!input)return;
    if(!canSubmit)return;
    setSending(true);
    const selection={question:input,answer_model:answerModel,review_model:reviewModel,review_effort:reviewMode==='full' ? effortValue||null : null,review_mode:reviewMode,provider_config_id:health.provider?.config_id};
    if(!pendingRequest.current || Object.entries(selection).some(([k,v])=>pendingRequest.current[k]!==v))pendingRequest.current={...selection,request_id:crypto.randomUUID()};
    try {
      const value=await getJson('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json','X-Atlas-Request':'1'},body:JSON.stringify(pendingRequest.current)});
      updateJob(value);selectRecord(value.id);pendingRequest.current=null;
    } catch(error){setNotice(error.message+'。若网络中断，重新提交相同问题会复用本次请求编号，避免重复运行。');}
    finally{setSending(false);}
  }});
  useEffect(() => {
    if (source && !dialog.current?.open) dialog.current?.showModal();
    if (!source && dialog.current?.open) dialog.current?.close();
  }, [source]);
  const answer = current ? (answerTab === 'draft' ? current.draft : current.final) : '';
  const displayed = answer || current?.draft || '';
  const openEvidence = id => {
    if (current.sources.some(s => s.citation_id === id)) setEvidenceId(id);
    else setNotice('该引用在这次上下文中不存在：' + id);
  };
  const copy = async () => { try { await navigator.clipboard.writeText(displayed); setCopied(true); } catch { setNotice('浏览器未允许复制，请手动选择回答文字。'); } };
  const mdComponents = {a: ({href,children}) => href?.startsWith('#evidence-') ?
    <button className="citation" onClick={() => openEvidence(href.slice(10))} aria-label={'查看证据 ' + href.slice(10)}>{children}</button> :
    <a href={safeUrl(href)} target="_blank" rel="noopener noreferrer">{children}</a>};
  return <AssistantRuntimeProvider runtime={runtime}>
    <div className={'shell ' + (mobileNav ? 'nav-open' : '')}>
      {mobileNav && <button className="nav-scrim" aria-label="关闭导航" onClick={() => setMobileNav(false)}/>}
      <aside className="sidebar">
        <a className="brand" href="#" onClick={e => {e.preventDefault(); selectRecord(null);}}><span className="brand-icon"><Layers size={23}/></span><span>FastAPI <b>文档问答</b><small>DOCUMENTS & ISSUES</small></span></a>
        <button className="new-chat" onClick={() => selectRecord(null)}><Plus size={18}/>新的探索<span>↗</span></button>
        <div className="nav-label"><History size={14}/>问答记录 <span>{records.length}</span></div>
        <label className="history-search"><Search size={14}/><input aria-label="筛选问答记录" value={filter} onChange={e => setFilter(e.target.value)} placeholder="查找问题…"/></label>
        <nav aria-label="问答记录">{records.filter(r => r.question.toLowerCase().includes(filter.toLowerCase())).map(r => <button key={r.id} className={'history-item ' + (r.id === currentId ? 'selected' : '')} onClick={() => selectRecord(r.id)} title={r.question}><FileText size={14}/><span>{r.question}<small>{r.live ? (phaseNames[r.phase] || statusNames[r.status]) : "历史示例"}</small></span></button>)}</nav>
        <button className="corpus-card" aria-label="浏览全部知识库资料" onClick={() => {setLibraryOpen(true); setMobileNav(false);}}><BookOpen size={17}/><div><strong>FastAPI 知识库</strong><span>{health.document_count??106} 份资料 · 浏览与上传</span><span>官方文档 / 源码 / 历史 Issue</span></div><ChevronRight size={16}/></button>
        <footer className="sidebar-foot"><span className="tiny-dot"/> 本地问答 <span>v{version.replace(/\.0$/, '')}</span></footer>
      </aside>
      <main>
        <header className="topbar"><button className="mobile-menu icon-button" aria-label="打开导航" onClick={() => setMobileNav(true)}><Menu size={20}/></button><span className="breadcrumb">知识问答 <ChevronRight size={13}/> <b>{current ? (current.live ? '我的问题' : '历史示例') : '探索'}</b></span><span className="preview-badge"><span className="tiny-dot"/>{{ready:'本地服务已连接',starting:'正在准备索引',indexing:'正在更新资料',index_error:'资料索引待重试',connecting:'正在连接',needs_key:'待配置密钥',provider_loading:'正在读取模型',provider_error:'API 配置待检查',auth:'需要重新验证',offline:'正在重连',error:'启动失败'}[health.status]||'状态未知'}</span><button className="settings-trigger" onClick={()=>settings.current.showModal()}>连接设置</button></header>
        <ThreadPrimitive.Root className={'thread ' + (!current ? 'empty' : '')}>
          {!current ? <section className="hero">
            <p>探索 FastAPI 文档与历史 Issue。</p>
          </section> : <article className="answer-page" ref={answerRef}>
            <div className="record-meta"><BookOpen size={14}/> FastAPI 文档与 Issue <span>·</span> {data.corpus_version}</div>
            <h1>{current.question}</h1>
            <div className="tabs"><button className={answerTab === 'final' ? 'active' : ''} onClick={() => {setAnswerTab('final'); setCopied(false);}}><Sparkles size={15}/>审核结果</button><button className={answerTab === 'draft' ? 'active' : ''} onClick={() => {setAnswerTab('draft'); setCopied(false);}}><FileText size={15}/>首次回答</button><button onClick={() => openEvidence(current.sources[0]?.citation_id)}><BookOpen size={15}/>证据 <span>{current.sources.length}</span></button></div>
            <div className="sources-heading"><span>本次检索证据</span><button onClick={() => openEvidence(current.sources[0]?.citation_id)}>查看全部 <ArrowUpRight size={13}/></button></div>
            <div className="source-grid">{current.sources.slice(0,4).map(s => <button key={s.citation_id} className="source-card" onClick={() => openEvidence(s.citation_id)}><div><span className="source-number">{s.citation_id}</span><span>{kindOf(s)}</span><ArrowUpRight size={13}/></div><strong>{titleOf(s)}</strong><small>{s.source_type==='user_upload' ? (s.library_number+' · '+s.category_label) : s.source ? new URL(s.source).hostname : '固定语料'}</small></button>)}</div>
            <div className={'review-status ' + (!current.final ? 'warning' : '')}><ShieldCheck size={16}/><strong>{statusNames[current.status] || current.status}</strong><span>{['queued','running'].includes(current.status) ? phaseNames[current.phase] + ' · 可离开此页，任务会继续保存' : current.final ? '审核已返回，仍可沿引用核对原文' : current.draft ? '审核终稿未就绪，以下保留首次回答' : (current.error || '尚无回答')}</span></div>
            {current.live && <div className="run-actions"><span>{current.elapsed_seconds ? `用时 ${current.elapsed_seconds} 秒` : '每个问题独立检索，不自动引用上轮对话'}</span><a href={'/api/jobs/'+current.id+'/export'} download>导出完整记录 .md</a></div>}
            {current.live && <p className="model-record">本次回答：{current.answer_model || current.provenance?.config?.model || '未记录'} · 审核：{current.review_model || '未记录'} · {current.review_mode==='bounded' ? '限额审核（实验）' : `完整审核 · 推理：${current.review_effort || '接口默认'}`}{current.review_budget ? ` · 实际调用 ${current.review_budget.provider_calls} 次` : ''}</p>}<div className="answer-heading"><span><span className="answer-mark"><Search size={16}/></span>{answerTab === 'draft' || !current.final ? '首次回答' : '回答'}</span><button className="icon-button" aria-label="复制回答" onClick={copy}>{copied ? <Check size={16}/> : <Copy size={16}/>}</button></div>
            <div className="markdown"><Markdown remarkPlugins={[remarkGfm,citationPlugin]} components={mdComponents}>{displayed || (current.status==='running' || current.status==='queued' ? '正在处理你的问题，首次回答生成后会先显示在这里。' : '本次没有可显示的回答。')}</Markdown></div>
            <details className="review-details"><summary><ShieldCheck size={16}/>查看 A/B 审核与合并记录<ChevronDown size={15}/></summary><div className="review-inner"><div className="review-tabbar">{['A','B','merge'].map(key => <button key={key} className={reviewTab === key ? 'active' : ''} onClick={() => setReviewTab(key)}>{key === 'merge' ? '合并' : key + ' 审核'}</button>)}</div><p className="muted">各阶段实际返回的审核记录；审核意见本身也可能误判。</p><pre>{reviewText(current.review[reviewTab])}</pre></div></details>
            <p className="answer-footnote">来源编号只属于当前问题。引用可以回查依据，审核不保证答案完全正确。</p>
          </article>}
          <div className="composer-wrap"><ComposerPrimitive.Root className="composer"><ComposerPrimitive.Input rows={2} placeholder={current ? '提出一个新问题（独立检索）…' : '你想了解 FastAPI 的什么？'} aria-label="问题输入"/><div className="composer-bottom"><div className="model-controls">
              <ModelPicker label="回答" value={answerModel} models={modelOptions} onChange={setAnswerModel} disabled={sending}/>
              <ModelPicker label="审核" value={reviewModel} models={modelOptions} onChange={setReviewModel} disabled={sending}/>
              <label className="effort-picker">审核方式<select aria-label="审核方式" value={reviewMode} onChange={e=>setReviewMode(e.target.value)} disabled={sending}><option value="full">完整审核（默认）</option><option value="bounded">限额审核（最多 5 次，可能未完成）</option></select></label>
              <label className="effort-picker">审核推理<select aria-label="审核推理强度" value={reviewMode==='bounded'?'':effortValue} onChange={e=>setReviewEffort(e.target.value)} disabled={sending||!levels.length||reviewMode==='bounded'}>
                <option value="">{reviewMode==='bounded' ? '限额模式（DeepSeek 关闭思考）' : reviewInfo?.default_effort ? `接口默认（${reviewInfo.default_effort}）` : reviewInfo&&!reviewInfo.effort_known?'默认（无档位信息）':'使用接口默认'}</option>
                {levels.map(level=><option key={level} value={level}>{level}</option>)}
              </select></label>
              
            </div><ComposerPrimitive.Send className="send-button" aria-label="提交问题" disabled={!canSubmit||sending}><ArrowUp size={19}/></ComposerPrimitive.Send></div></ComposerPrimitive.Root><div className="composer-note">{health.status==='ready' ? (syncNotice || (active.length ? phaseNames[(active.find(j=>j.status==='running')||active[0]).phase] : '')) : health.message}</div>{notice && <div role="status" className="notice">{notice}<button aria-label="关闭提示" onClick={() => setNotice('')}><X size={14}/></button></div>}</div>
          {!current && <section className="suggestions"><div className="suggestion-label">{data.records.length ? '查看历史示例' : '示例问题'}</div><div className="example-list">{featuredIds.map((id,i) => {const r=data.records.find(r=>r.id===id); const question=r?.question ?? ['怎样接收多个上传文件？','怎样自定义请求校验失败时的响应？','如何允许前端跨域访问接口？','如何给查询参数设置默认值？'][i];
            return <button key={id} onClick={() => r ? selectRecord(id) : runtime.thread.composer.setText(question)}><span>{topics[i]}</span><strong>{question}</strong></button>;})}</div></section>}
        </ThreadPrimitive.Root>
        <Updates dialog={settings} result={health.update}><div className="provider-info"><span title={health.provider?.base_url}>{health.provider?.base_url||'正在读取 API 配置'}{reviewInfo&&!reviewInfo.effort_known?' · 接口未提供推理档位':''}</span><button type="button" onClick={refreshModels} disabled={refreshing}>刷新模型</button></div></Updates>
      </main>
    </div>
    <Library open={libraryOpen} onClose={() => setLibraryOpen(false)}/>
    <dialog ref={dialog} className="evidence-dialog" aria-label="证据原文" onClose={() => setEvidenceId(null)} onClick={e => {if(e.target === dialog.current) setEvidenceId(null);}}>{source && <div className="evidence-panel"><header><div><span className="eyebrow">SOURCE EVIDENCE</span><h2>回到证据原文</h2></div><button autoFocus className="icon-button" aria-label="关闭证据" onClick={() => setEvidenceId(null)}><X size={22}/></button></header><div className="source-selector">{current.sources.map(s => <button key={s.citation_id} onClick={() => setEvidenceId(s.citation_id)} className={s.citation_id===evidenceId?'active':''}>{s.citation_id}</button>)}</div><div className="evidence-info"><span className="tag">{kindOf(source)}</span><span className="tag">{source.retrieval_origin === 'seed' ? '种子命中' : '邻居补充'}</span><h3>{titleOf(source)}</h3><p>{source.source_type==='user_upload' ? `用户上传 · ${source.library_number} · ${source.category_label}` : `固定语料 · ${data.corpus_version}`}</p>{safeUrl(source.source) && <a href={safeUrl(source.source)} target="_blank" rel="noopener noreferrer">打开来源页面 <ArrowUpRight size={14}/></a>}<small>{source.source_type==='user_upload'?'下方保留本次问答实际使用的上传片段。':'外部页面可能已更新；下方为本次实际使用的片段。'}</small></div><pre className="evidence-text">{source.text}</pre><details className="source-metadata"><summary><Code2 size={14}/>片段标识</summary><code>{source.chunk_id}</code></details></div>}</dialog>
  </AssistantRuntimeProvider>;
}

createRoot(document.getElementById('root')).render(<App data={{records:[],corpus_version:'FastAPI 0.165.1'}}/>);
