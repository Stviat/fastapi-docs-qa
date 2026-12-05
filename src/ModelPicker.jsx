import React, {useEffect,useRef,useState} from 'react';
import {Check,ChevronDown} from 'lucide-react';

export default function ModelPicker({label,value,models,onChange,disabled}) {
  const [open,setOpen]=useState(false);
  const root=useRef(null), trigger=useRef(null);
  const selected=models.find(m=>m.id===value);
  useEffect(()=>{
    if(!open)return;
    const close=e=>{if(!root.current?.contains(e.target))setOpen(false);};
    document.addEventListener('pointerdown',close);
    return ()=>document.removeEventListener('pointerdown',close);
  },[open]);
  useEffect(()=>{if(disabled)setOpen(false);},[disabled]);
  return <div className="model-picker" ref={root} onKeyDown={e=>{if(e.key==='Escape'){setOpen(false);trigger.current?.focus();}}}>
    <span className="picker-label">{label}</span>
    <button ref={trigger} type="button" className="model-trigger" aria-label={label+'模型'} aria-expanded={open} disabled={disabled||!models.length} onClick={()=>setOpen(!open)}>
      <span>{selected?.name||'等待读取模型'}{selected?.version&&<small className="model-version">{selected.version}</small>}</span><ChevronDown size={14}/>
    </button>
    {open&&<div className="model-menu" aria-label={label+'模型选项'}>{models.map(m=><button type="button" key={m.id} aria-pressed={m.id===value} onClick={()=>{onChange(m.id);setOpen(false);trigger.current?.focus();}}>
      <span><strong>{m.name}{m.version&&<small className="model-version">{m.version}</small>}</strong><small>{m.id}</small></span>{m.id===value&&<Check size={15}/>}
    </button>)}</div>}
  </div>;
}
