"""Local configuration: never return credentials to the browser or job records."""
import os
from pathlib import Path
from dotenv import dotenv_values
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = 'https://api.deepseek.com'

def validate_base_url(value):
    value = value.strip().rstrip('/')
    url = urlsplit(value)
    if not url.hostname or url.username or url.password or url.query or url.fragment or any(c.isspace() or c in "'\"\\" for c in value):
        raise ValueError('API 地址应是 Base URL，不能包含密钥、查询参数或登录信息。')
    if url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost','127.0.0.1','::1')):
        raise ValueError('远程 API 地址需要 HTTPS；本机接口可使用 HTTP。')
    return value

def provider_config():
    local = dotenv_values(ROOT / '.env', interpolate=False)
    base = validate_base_url(local.get('API_BASE_URL') or os.environ.get('API_BASE_URL') or DEFAULT_BASE_URL)
    key = local.get('API_KEY') or os.environ.get('API_KEY')
    if not key and urlsplit(base).hostname == 'api.deepseek.com':
        key = local.get('DEEPSEEK_API_KEY') or os.environ.get('DEEPSEEK_API_KEY')
    return base, (key or '').strip()

def api_key():
    return provider_config()[1]
