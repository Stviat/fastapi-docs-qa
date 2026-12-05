"""Enter the provider credential locally; it never appears in chat or logs."""
from pathlib import Path
from getpass import getpass
import os
from dotenv import dotenv_values
from backend.settings import validate_base_url, DEFAULT_BASE_URL
ROOT=Path(__file__).resolve().parent
if __name__=='__main__':
    existing=dotenv_values(ROOT/'.env', interpolate=False)
    old_base=existing.get('API_BASE_URL') or DEFAULT_BASE_URL
    print('API Base URL = service address. API Key = secret from the provider console.')
    print('DeepSeek official Base URL: https://api.deepseek.com')
    base=validate_base_url(input('API Base URL ['+old_base+']: ').strip() or old_base)
    print('Enter API Key below (hidden). Blank cancels without saving.')
    key=getpass('API Key: ').strip()
    if not key:
        raise SystemExit('Cancelled; existing settings unchanged.')
    if key.startswith(('http://','https://')) or not key.isascii() or any(c.isspace() for c in key) or len(key)<12 or any(c in key for c in "'\"\\#"):
        raise SystemExit('Invalid API Key format. Enter a secret key, not a URL. Nothing was saved.')
    path=ROOT/'.env'
    # Quote values to avoid dotenv interpolation and comment parsing.
    path.write_text("API_BASE_URL='"+base+"'\nAPI_KEY='"+key+"'\n",encoding='utf-8')
    if os.name!='nt':path.chmod(0o600)
    print('Saved locally. Return to the page and click refresh models; no restart needed.')
