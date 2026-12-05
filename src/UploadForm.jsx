import React,{useState} from 'react';
import {Upload,X} from 'lucide-react';
import {getJson} from './api';

export default function UploadForm({catalog,onClose,onUploaded}) {
  const [file,setFile]=useState(null),[title,setTitle]=useState('');
  const [category,setCategory]=useState(catalog.upload_categories[0]?.id||'');
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const selectFile=e=>{
    const value=e.target.files[0];setFile(value||null);setError('');
    setTitle(value?.name.replace(/\.[^.]+$/,'')||'');
  };
  const submit=async e=>{
    e.preventDefault();if(!file||busy)return;
    if(file.size>catalog.max_upload_bytes){setError('单个文件上限为 2 MB。');return;}
    setBusy(true);setError('');
    try {
      const query=new URLSearchParams({filename:file.name,category,title});
      const result=await getJson('/api/library/upload?'+query,{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Atlas-Request':'1'},body:file});
      onUploaded(result);
    } catch(e){setError(e.message);}
    finally{setBusy(false);}
  };
  return <form className="upload-form" aria-label="上传资料" onSubmit={submit}>
    <div className="upload-heading"><strong><Upload size={17}/>上传到知识库</strong><button type="button" onClick={onClose} aria-label="收起上传" disabled={busy}><X size={18}/></button></div>
    <label className="upload-file">选择文件<input type="file" aria-label="选择上传文件" accept={catalog.upload_extensions.join(',')} onChange={selectFile} disabled={busy}/></label>
    <div className="upload-fields"><label>资料标题<input aria-label="上传资料标题" value={title} maxLength={160} onChange={e=>setTitle(e.target.value)} disabled={busy}/></label>
    <label>分类<select aria-label="上传资料分类" value={category} onChange={e=>setCategory(e.target.value)} disabled={busy}>{catalog.upload_categories.map(c=><option key={c.id} value={c.id}>{c.label}</option>)}</select></label></div>
    <p>支持 Markdown、TXT 和常见源码，单个文件不超过 2 MB、20 万字符。资料保存在本机，索引完成后用于后续问答；提问时命中的片段会随上下文发送给配置的模型 API。</p>
    {error&&<p role="alert" className="upload-error">{error}</p>}
    <button className="upload-submit" type="submit" disabled={!file||busy}>{busy?'正在保存…':'上传并加入检索'}</button>
  </form>;
}
