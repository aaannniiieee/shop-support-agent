import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

PAUSES = [2, 5, 10, 20, 30, 30, None]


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
        'chat_template_kwargs': {'enable_thinking': False},
    }
    if tools:
        body['tools'] = tools
    request = urllib.request.Request(
        f'{os.environ["LLM_BASE_URL"].rstrip("/")}/chat/completions',
        data=json.dumps(body).encode(),
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {os.environ["LLM_API_KEY"]}',
        },
    )
    for pause in PAUSES:
        start = time.time()
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                answer = json.load(response)
            answer['seconds'] = round(time.time() - start, 2)
            return answer
        except urllib.error.HTTPError as error:
            if pause is None or (error.code != 429 and error.code < 500):
                raise
            asked = error.headers.get('Retry-After') or ''
            if asked.isdigit():
                pause = int(asked)
        except (urllib.error.URLError, TimeoutError):
            if pause is None:
                raise
        time.sleep(pause)
