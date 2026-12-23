import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import agent_direct
import shop

ANNA = 'anna.belova@example.com'


def user(text):
    return {'role': 'user', 'content': text}


def reply(text=None, calls=(), tokens=100):
    tool_calls = []
    for number, (name, args) in enumerate(calls):
        tool_calls.append({'id': f'call-{number}', 'type': 'function',
                           'function': {'name': name, 'arguments': json.dumps(args)}})
    message = {'role': 'assistant', 'content': text}
    if tool_calls:
        message['tool_calls'] = tool_calls
    return {
        'id': 'test',
        'object': 'chat.completion',
        'created': 0,
        'model': 'test',
        'choices': [{'index': 0, 'message': message, 'finish_reason': 'tool_calls' if tool_calls else 'stop'}],
        'usage': {'prompt_tokens': tokens - 10, 'completion_tokens': 10, 'total_tokens': tokens},
    }


@pytest.fixture
def direct(monkeypatch, tmp_path):
    monkeypatch.setattr('agent.TRACES', tmp_path)
    seen = []

    def chat(messages, tools):
        seen.append((messages[0]['content'], tools))
        answer = reply('Прогресс 85%')
        answer['seconds'] = 1
        return answer

    monkeypatch.setattr(agent_direct, 'chat', chat)
    return seen


def test_direct_sees_only_buyer_orders(direct):
    result = agent_direct.run_agent(shop.open_shop(), [user(f'{ANNA}, какой прогресс в A-105?')])
    system, tools = direct[0]
    assert result['answer'] == 'Прогресс 85%'
    assert tools == []
    assert 'A-105' in system
    assert 'A-102' not in system


def test_direct_has_no_orders_without_email(direct):
    agent_direct.run_agent(shop.open_shop(), [user('Какой прогресс в A-105?')])
    assert 'A-105' not in direct[0][0]


@pytest.fixture
def pydantic_agent(monkeypatch, tmp_path):
    pytest.importorskip('pydantic_ai')
    import agent_pydantic
    monkeypatch.setattr('agent.TRACES', tmp_path)
    queue = []
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            body = json.dumps(queue.pop(0)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv('LLM_BASE_URL', f'http://127.0.0.1:{server.server_port}/v1')
    monkeypatch.setenv('LLM_API_KEY', 'test')
    monkeypatch.setenv('LLM_MODEL', 'test')

    def start(replies, messages=None, **args):
        queue.extend(replies)
        db = shop.open_shop()
        messages = messages or [user(f'{ANNA}, верните деньги за A-107')]
        return agent_pydantic.run_agent(db, messages, **args), db, messages, requests

    yield start
    server.shutdown()


def status(db):
    return shop.get_order(db, ANNA, 'A-107')['status']


@pytest.mark.parametrize('answer, expected', [(True, 'refunded'), (False, 'paid')])
def test_pydantic_refund_needs_yes(pydantic_agent, answer, expected):
    refund = reply(calls=[('make_refund', {'order_id': 'A-107'})])
    result, db, messages, requests = pydantic_agent([refund, reply('ок')], confirm=lambda order: answer)
    assert status(db) == expected
    assert result['answer'] == 'ок'
    assert result['steps'] == 2
    assert result['tokens'] == 200
    assert requests[0]['chat_template_kwargs'] == {'enable_thinking': False}


def test_pydantic_step_limit(pydantic_agent):
    same = reply(calls=[('find_orders', {})])
    result, db, messages, requests = pydantic_agent([same] * 5, max_steps=3)
    assert result['stopped'] == 'max_steps'
    assert result['steps'] == 3


def test_pydantic_token_limit_stops_before_action(pydantic_agent):
    refund = reply(calls=[('make_refund', {'order_id': 'A-107'})], tokens=500)
    result, db, messages, requests = pydantic_agent([refund], max_tokens=400, confirm=lambda order: True)
    assert result['stopped'] == 'max_tokens'
    assert status(db) == 'paid'


def test_pydantic_remembers_first_message(pydantic_agent):
    result, db, messages, requests = pydantic_agent([reply('Здравствуйте')], [user(f'Мой email {ANNA}')])
    messages.append(user('Что с A-105?'))
    pydantic_agent([reply('Прогресс 85%')], messages)
    assert ANNA in json.dumps(requests[1]['messages'])
