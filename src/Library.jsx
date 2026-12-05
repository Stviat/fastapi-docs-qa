import React, {useEffect, useRef, useState} from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {BookOpen, Search, X, ArrowUpRight, ChevronLeft, ChevronRight, Upload} from 'lucide-react';
import {getJson} from './api';
import UploadForm from './UploadForm';

const safeLink = (value, base) => {
  try { const u = new URL(value, base); return ['https:', 'http:'].includes(u.protocol) ? u.href : undefined; }
  catch { return undefined; }
};

export default function Library({open, onClose}) {
  const dialog = useRef(null);
  const reader = useRef(null);
  const [catalog, setCatalog] = useState(null);
  const [category, setCategory] = useState('all');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(null);
  const [document, setDocument] = useState(null);
  const [error, setError] = useState('');
  const [catalogError, setCatalogError] = useState('');
  const [retry, setRetry] = useState(0);
  const [raw, setRaw] = useState(false);
  const [mobileReading, setMobileReading] = useState(false);
  const [uploadOpen,setUploadOpen]=useState(false);
  const [uploadNotice,setUploadNotice]=useState('');
  useEffect(() => {
    if (open && !dialog.current.open) dialog.current.showModal();
    if (!open && dialog.current.open) dialog.current.close();
  }, [open]);
  useEffect(() => {
    if (!open) return;
    let cancelled = false,timer;
    const refresh=async()=>{
      try {
        const value=await getJson('/api/library');
        if(!cancelled){setCatalog(value);setCatalogError('');setSelected(current=>value.records.some(r=>r.number===current)?current:value.records[0]?.number);}
      } catch(e){if(!cancelled)setCatalogError(e.message);}
      finally {if(!cancelled)timer=setTimeout(refresh,3000);}
    };
    refresh();
    return () => {cancelled = true;clearTimeout(timer);};
  }, [open, retry]);
  useEffect(() => {
    if (!open || !selected) return;
    let cancelled = false;
    setDocument(null); setError(''); setRaw(false);
    getJson('/api/library/' + encodeURIComponent(selected)).then(value => {
      if (!cancelled) {setDocument(value); reader.current?.scrollTo({top:0});}
    }).catch(e => {if (!cancelled) setError(e.message);});
    return () => {cancelled = true;};
  }, [open, selected, retry]);
  const term = search.trim().toLowerCase();
  const filtered = (catalog?.records || []).filter(r => (category === 'all' || (r.category_id||r.source_type) === category)
    && `${r.number} ${r.title} ${r.doc_id} ${r.source_path || ''}`.toLowerCase().includes(term));
  const position = filtered.findIndex(r => r.number === selected);
  const choose = number => {setSelected(number); setMobileReading(true);};
  const changeCategory = id => {setCategory(id); setMobileReading(false);};
  const uploaded=result=>{
    setUploadOpen(false);setSelected(result.document.number);setCategory(result.document.category_id);setSearch('');setMobileReading(true);setRetry(r=>r+1);
    setUploadNotice(result.duplicate?'相同正文已经存在，已打开原有资料。':'资料已保存。索引完成后就可以用于问答。');
  };
  const retryIndex=async()=>{
    try {await getJson('/api/library/reindex',{method:'POST',headers:{'X-Atlas-Request':'1'}});setRetry(r=>r+1);}
    catch(e){setUploadNotice(e.message);}
  };
  const remove=async()=>{
    if(!window.confirm('将这份上传资料移出知识库和后续检索？已有问答中的引用片段会保留。'))return;
    try {await getJson('/api/library/'+selected+'/remove',{method:'POST',headers:{'X-Atlas-Request':'1'}});setSelected(null);setDocument(null);setCategory('all');setMobileReading(false);setRetry(r=>r+1);setUploadNotice('已移出资料目录，正在更新检索索引。');}
    catch(e){setUploadNotice(e.message);}
  };
  const indexStatus=catalog?.records.find(r=>r.number===selected)?.index_status;
  return <dialog ref={dialog} className="library-dialog" aria-label="知识库资料浏览" onClose={onClose}>
    <header className="library-header"><div><span className="eyebrow">KNOWLEDGE LIBRARY</span><h2><BookOpen size={23}/>FastAPI 资料库 <small>{catalog?.total ?? '…'} 份资料</small></h2></div><div className="library-header-actions"><button className="upload-open" disabled={!catalog?.upload_categories} onClick={()=>{setUploadOpen(v=>!v);setUploadNotice('');}}><Upload size={16}/>上传资料</button><button className="icon-button" onClick={onClose} aria-label="关闭资料库"><X size={23}/></button></div></header>
    {uploadOpen&&catalog&&<UploadForm catalog={catalog} onClose={()=>setUploadOpen(false)} onUploaded={uploaded}/>}
    {uploadNotice&&<div className="library-upload-notice" role="status">{uploadNotice}<button aria-label="关闭上传提示" onClick={()=>setUploadNotice('')}><X size={14}/></button></div>}
    {catalog?.index?.status!=='ready'&&catalog?.index&&<div className="library-index-status" role="status">{catalog.index.message}{catalog.index.status==='error'&&<button onClick={retryIndex}>重试更新索引</button>}</div>}
    <div className="library-tools"><div className="library-categories" aria-label="资料分类">
      {[{id:'all', label:'全部资料', count:catalog?.total}, ...(catalog?.categories || [])].map(c => <button key={c.id} aria-pressed={category === c.id} onClick={() => changeCategory(c.id)}>{c.label}<span>{c.count ?? '…'}</span></button>)}
    </div><label className="library-search"><Search size={16}/><input aria-label="按标题或编号查找资料" placeholder="查找标题、编号或文件名…" value={search} onChange={e => {setSearch(e.target.value); setMobileReading(false);}}/>{search && <button aria-label="清空资料搜索" onClick={() => setSearch('')}><X size={15}/></button>}</label></div>
    {catalogError ? <div className="library-message" role="alert">{catalogError}<button onClick={() => setRetry(r => r+1)}>重新加载</button></div> : !catalog ? <p className="library-message">正在读取资料目录…</p> :
    <div className={'library-body ' + (mobileReading ? 'is-reading' : '')}>
      <aside className="library-list"><div className="library-count">{filtered.length} 份资料 · 按目录编号排列</div><nav aria-label="资料目录">{filtered.map(r => <button key={r.number} aria-current={r.number === selected ? 'true' : undefined} onClick={() => choose(r.number)}><span className="library-number">{r.number}</span><strong>{r.title}</strong><small>{r.category_label}{r.source_type === 'historical_issue' ? ' · #' + r.doc_id.split('-').at(-1) : ''}</small></button>)}</nav>{!filtered.length && <div className="library-message">没有匹配的资料。<button onClick={() => {setSearch(''); setCategory('all');}}>显示全部资料</button></div>}</aside>
      <section className="library-reader" ref={reader} aria-label="资料正文">
        <button className="library-back" onClick={() => setMobileReading(false)}><ChevronLeft size={16}/>返回目录</button>
        {error ? <div className="library-message" role="alert">{error}<button onClick={() => setRetry(r => r+1)}>重新加载</button></div> : !document ? <p className="library-message">正在读取正文…</p> : <>
          <div className="library-doc-meta"><span className="library-number">{document.number}</span><span>{document.category_label}</span><span>{document.characters.toLocaleString()} 字符</span></div>
          <h2>{document.title}</h2>
          <p className="library-version">{document.source_type==='user_upload'?`用户上传 · ${document.filename} · ${{queued:'等待加入检索',indexing:'正在建立索引',ready:'已加入检索',error:'索引未完成'}[indexStatus]||'等待索引'}`:document.source_type === 'historical_issue' ? '历史讨论 · 保留资料收录时的内容' : `FastAPI ${document.source_version} · 固定版本资料`}</p>
          {document.source_type === 'historical_issue' && document.comments_complete === false && <p className="library-caution">本库收录了原帖与 {document.comments_collected} 条评论，评论可能不完整。</p>}
          <div className="library-reading-tools"><div><button aria-pressed={!raw} onClick={() => setRaw(false)}>阅读</button><button aria-pressed={raw} onClick={() => setRaw(true)}>原始文本</button></div>{safeLink(document.source_url)&&<a href={safeLink(document.source_url)} target="_blank" rel="noopener noreferrer">打开来源 <ArrowUpRight size={14}/></a>}{document.source_type==='user_upload'&&<button className="remove-upload" onClick={remove}>移出知识库</button>}</div>
          {raw||document.format==='text' ? <pre className="library-raw">{document.text}</pre> : <div className="markdown library-markdown"><Markdown remarkPlugins={[remarkGfm]} components={{a:({href,children}) => <a href={safeLink(href,document.source_url)} target="_blank" rel="noopener noreferrer">{children}</a>,img:({alt}) => <span className="library-image-note">[图片：{alt || '请在来源页面查看'}]</span>}}>{document.text}</Markdown></div>}
          <footer className="library-pagination"><button disabled={position <= 0} onClick={() => choose(filtered[position-1].number)}><ChevronLeft size={15}/>上一份</button><span>{position >= 0 ? `${position+1} / ${filtered.length}` : '当前资料不在筛选结果中'}</span><button disabled={position < 0 || position >= filtered.length-1} onClick={() => choose(filtered[position+1].number)}>下一份<ChevronRight size={15}/></button></footer>
        </>}
      </section>
    </div>}
    <footer className="library-footer">这里展示本次知识库实际收录的全文；外部来源页面可能已更新。目录编号与回答中的引用编号相互独立。</footer>
  </dialog>;
}
