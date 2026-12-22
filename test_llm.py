import io
import json
import urllib.error

import pytest

import llm


@pytest.fixture
def server(monkeypatch):
    for name in ['LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL']:
        monkeypatch.setenv(name, 'http://test')
    pauses = []
    monkeypatch.setattr(llm.time, 'sleep', pauses.append)

    def start(codes):
        queue = list(codes)

        def urlopen(request, timeout):
            code, headers = queue.pop(0)
            if code != 200:
                raise urllib.error.HTTPError('http://test', code, 'ошибка', headers, None)
            return io.BytesIO(json.dumps({'choices': []}).encode())

        monkeypatch.setattr(llm.urllib.request, 'urlopen', urlopen)
        return pauses

    return start


def test_waits_after_429_and_repeats(server):
    pauses = server([(429, {'Retry-After': '7'}), (503, {}), (200, {})])
    assert 'seconds' in llm.chat([], [])
    assert pauses == [7, 5]


def test_wrong_key_is_not_repeated(server):
    pauses = server([(401, {})])
    with pytest.raises(urllib.error.HTTPError):
        llm.chat([], [])
    assert pauses == []


def test_gives_up_in_the_end(server):
    server([(429, {})] * len(llm.PAUSES))
    with pytest.raises(urllib.error.HTTPError):
        llm.chat([], [])
