"""Local loopback launcher. Dependencies and models are prepared by setup first."""
from pathlib import Path
import os, socket, threading, webbrowser
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
if __name__=='__main__':
    port=int(os.getenv('ATLAS_PORT','8000'))
    try:
        with socket.socket() as sock: sock.bind(('127.0.0.1',port))
    except OSError:
        raise SystemExit(f'Port {port} is already in use. Do not start another copy; use the existing page or set ATLAS_PORT.')
    if not (ROOT/'models/manifest.json').is_file():
        raise SystemExit('Retrieval models missing. Run setup.cmd or python prepare_models.py first.')
    if os.getenv('ATLAS_NO_BROWSER')!='1':
        threading.Timer(2,lambda:webbrowser.open(f'http://127.0.0.1:{port}')).start()
    import uvicorn
    uvicorn.run('backend.server:create_app',factory=True,host='127.0.0.1',port=port,workers=1)
