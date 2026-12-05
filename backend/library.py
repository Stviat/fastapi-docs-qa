"""User text documents live in the private local database, separate from the fixed corpus."""
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_CHARACTERS = 200_000
MAX_TOTAL_CHARACTERS = 2_000_000
EXTENSIONS = {'.md','.markdown','.txt','.py','.js','.jsx','.ts','.tsx','.java','.c','.h','.cpp','.hpp',
              '.cs','.go','.rs','.rb','.php','.swift','.kt','.kts','.scala','.vue','.svelte','.html','.css',
              '.scss','.sql','.sh','.ps1','.r','.lua','.json','.yaml','.yml','.toml','.xml','.ini','.cfg'}
UPLOAD_CATEGORIES = [
    {'id':'user_document','label':'我的文档'}, {'id':'user_source','label':'我的源码'},
    {'id':'user_note','label':'学习笔记'}, {'id':'user_issue','label':'问题记录'}, {'id':'user_other','label':'其他资料'}]


def decode_upload(filename, raw):
    if not filename or len(filename)>180 or filename in ('.','..') or any(c in filename for c in '/\\:') or any(ord(c)<32 for c in filename):
        raise ValueError('文件名无效，请选择一个普通文件。')
    if Path(filename).suffix.lower() not in EXTENSIONS:
        raise ValueError('暂时支持 Markdown、TXT 和常见源码文件，不支持此格式。')
    if not raw or len(raw)>MAX_UPLOAD_BYTES:
        raise ValueError('文件不能为空，单个文件上限为 2 MB。')
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
    try:
        content=raw.decode(encoding)
    except UnicodeError:
        try:
            content=raw.decode('gb18030')
        except UnicodeError:
            raise ValueError('无法识别文本编码，请将文件另存为 UTF-8 后上传。') from None
    content=content.replace('\r\n','\n').replace('\r','\n')
    if any(ord(c)<32 and c not in '\n\t' for c in content):
        raise ValueError('文件包含二进制或控制字符，请上传纯文本资料。')
    if not content.strip():
        raise ValueError('文件没有可索引的正文。')
    if len(content)>MAX_CHARACTERS:
        raise ValueError('单份资料最多 20 万字符，请拆分后上传。')
    return content


class LibraryStore:
    def __init__(self, store, root):
        self.store,self.root=store,Path(root)
        self.fixed=json.loads((self.root/'dist/library/index.json').read_text(encoding='utf-8'))
        with store.lock:
            store.db.execute('''CREATE TABLE IF NOT EXISTS user_documents (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT UNIQUE NOT NULL, filename TEXT NOT NULL,
                title TEXT NOT NULL, category TEXT NOT NULL, text TEXT NOT NULL, sha TEXT NOT NULL,
                created REAL NOT NULL, status TEXT NOT NULL, error TEXT, active INTEGER NOT NULL DEFAULT 1)''')
            store.db.commit()

    def _rows(self):
        with self.store.lock:
            cursor=self.store.db.execute('SELECT * FROM user_documents WHERE active=1 ORDER BY seq')
            keys=[c[0] for c in cursor.description]
            return [dict(zip(keys,row)) for row in cursor.fetchall()]

    @staticmethod
    def public(row, full=False):
        labels={c['id']:c['label'] for c in UPLOAD_CATEGORIES}
        value={'number':f"UPL-{row['seq']:03d}", 'doc_id':row['doc_id'], 'title':row['title'],
            'source_type':'user_upload','category_id':row['category'],'category_label':labels[row['category']],
            'source_path':row['filename'],'filename':row['filename'], 'source_url':None,'source_version':None,
            'characters':len(row['text']),'content_sha256':row['sha'],'created_at':row['created'],
            'index_status':row['status'],'index_error':row['error'],
            'format':'markdown' if Path(row['filename']).suffix.lower() in ('.md','.markdown') else 'text'}
        if full:value['text']=row['text']
        return value

    def catalog(self):
        rows=self._rows()
        categories=[dict(c) for c in self.fixed['categories']]
        categories += [{**c,'count':sum(r['category']==c['id'] for r in rows)} for c in UPLOAD_CATEGORIES
                       if any(r['category']==c['id'] for r in rows)]
        return {**self.fixed,'total':self.fixed['total']+len(rows),'categories':categories,
                'upload_categories':UPLOAD_CATEGORIES,'upload_extensions':sorted(EXTENSIONS),
                'max_upload_bytes':MAX_UPLOAD_BYTES,
                'records':self.fixed['records']+[self.public(r) for r in rows]}

    def document(self, number):
        if re.fullmatch(r'UPL-\d+',number):
            row=next((r for r in self._rows() if f"UPL-{r['seq']:03d}"==number),None)
            if row is None:raise KeyError(number)
            return self.public(row,True)
        # Resolve only identifiers from the trusted fixed catalog, never arbitrary paths.
        if not any(r['number']==number for r in self.fixed['records']):raise KeyError(number)
        return json.loads((self.root/'dist/library'/f'{number}.json').read_text(encoding='utf-8'))

    def add(self, filename, raw, category, title=''):
        if category not in {c['id'] for c in UPLOAD_CATEGORIES}:
            raise ValueError('请选择一个有效的上传分类。')
        text=decode_upload(filename,raw)
        title=title.strip() or Path(filename).stem
        if len(title)>160 or any(ord(c)<32 for c in title):raise ValueError('标题最多 160 个字符，不能包含换行。')
        sha=hashlib.sha256(text.encode()).hexdigest()
        with self.store.lock:
            rows=self._rows()
            duplicate=next((r for r in rows if r['sha']==sha),None)
            if duplicate:return self.public(duplicate,True),True
            if sum(len(r['text']) for r in rows)+len(text)>MAX_TOTAL_CHARACTERS:
                raise ValueError('本地上传资料总量已达 200 万字符，请先移出不需要的资料。')
            doc_id='user-upload-'+uuid.uuid4().hex
            self.store.db.execute('INSERT INTO user_documents(doc_id,filename,title,category,text,sha,created,status) VALUES (?,?,?,?,?,?,?,?)',
                (doc_id,filename,title,category,text,sha,time.time(),'queued'))
            self.store.db.commit()
            return self.public(next(r for r in self._rows() if r['doc_id']==doc_id),True),False

    def remove(self, number):
        with self.store.lock:
            item=self.document(number)
            if item['source_type']!='user_upload':raise ValueError('内置资料不能从这里移出。')
            self.store.db.execute('UPDATE user_documents SET active=0 WHERE doc_id=?',(item['doc_id'],))
            self.store.db.commit()

    def mark(self, ids, status, error=None):
        with self.store.lock:
            self.store.db.executemany('UPDATE user_documents SET status=?,error=? WHERE doc_id=? AND active=1',
                [(status,error,ident) for ident in ids])
            self.store.db.commit()

    def snapshot(self):
        rows=self._rows()
        revision=hashlib.sha256(json.dumps([(r['doc_id'],r['sha'],r['category']) for r in rows]).encode()).hexdigest()
        corpus={r['doc_id']:{'content':r['text'],'metadata':{
            'doc_id':r['doc_id'],'source_url':'','source_type':'user_upload',
            'local_path':f"uploads/UPL-{r['seq']:03d}/{r['filename']}", 'content_sha256':r['sha'],
            'title':r['title'],'category_label':self.public(r)['category_label'], 'number':f"UPL-{r['seq']:03d}"}}
            for r in rows}
        return corpus,revision
