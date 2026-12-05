import React,{useState} from 'react';
import {X} from 'lucide-react';
import {version} from '../package.json';
export {version};

export default function Updates({dialog,children,result}){
  const [hidden,hide]=useState(sessionStorage.getItem('atlas-dismissed'));
  const url=result?.url;
  const link=url&&<a href={url} target="_blank" rel="noopener noreferrer">查看发布说明</a>;
  return <>
    <dialog ref={dialog} className="connection" aria-label="连接设置">
      <header>连接设置<button aria-label="关闭设置" onClick={()=>dialog.current.close()}><X size={19}/></button></header>
      <h3>模型 API</h3>{children}
      <p>如需修改地址或密钥，请在本机运行 configure.cmd。</p>
    </dialog>
    {url&&hidden!==url&&<footer className="release-note" role="status">
      <span>发现新版本 <b>{result.tag}</b></span>{link}
      <button aria-label="暂时隐藏更新" onClick={()=>{sessionStorage.setItem('atlas-dismissed',url);hide(url)}}><X size={16}/></button>
    </footer>}
  </>;
}
