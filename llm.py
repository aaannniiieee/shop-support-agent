import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path


def load_env():
    path = Path(__file__).parent / '.env'
    if not path.exists():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if '=' in line:
            name, value = line.split('=', 1)
            os.environ.setdefault(name.strip(), value.strip())


def chat(messages, tools):
    load_env()
    body = {
        'model': os.environ['LLM_MODEL'],
        'messages': messages,
        'tools': tools,
        'chat_template_kwargs': {'enable_thinking': False},
    }
    request = urllib.request.Request(
        f'{os.environ["LLM_BASE_URL"].rstrip("/")}/chat/completions',
        data=json.dumps(body).encode(),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {os.environ["LLM_API_KEY"]}',
        },
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(2)
