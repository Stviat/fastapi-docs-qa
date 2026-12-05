export async function getJson(path, options={}) {
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),10000);
  try {
    const response=await fetch(path,{...options,cache:'no-store',signal:controller.signal});
    const jsonType=(response.headers.get('content-type')||'').includes('application/json');
    if(response.status===401 || response.status===403 || (!jsonType && response.redirected)) {
      throw Object.assign(new Error('访问验证失效，请重新打开服务页面。'),{kind:'auth'});
    }
    if(!jsonType)throw Object.assign(new Error('服务没有返回有效数据，请确认后端仍在运行。'),{kind:'unavailable'});
    const value=await response.json();
    if(!response.ok)throw Object.assign(new Error(typeof value.detail==='string'?value.detail:`服务请求失败（${response.status}）`),{kind:'http'});
    return value;
  } catch(error) {
    if(error.name==='AbortError')throw Object.assign(new Error('连接超时，正在自动重连。已提交的任务不会重新执行。'),{kind:'timeout'});
    if(error.kind)throw error;
    throw Object.assign(new Error('暂时连不上本地服务，正在重连。请确认 start.cmd 仍在运行。'),{kind:'network'});
  } finally {clearTimeout(timer);}
}
