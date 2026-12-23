import json

import pytest

import agent
import shop

ANNA = 'anna.belova@example.com'
BORIS = 'boris.kovalev@example.com'


def agree(refund):
    return True


def reply(text=None, calls=(), tokens=100):
    tool_calls = []
    for number, (name, args) in enumerate(calls):
        tool_calls.append({
            'id': f'call-{number}',
            'type': 'function',
            'function': {'name': name, 'arguments': args if isinstance(args, str) else json.dumps(args)},
        })
    return {
        'choices': [{'message': {'content': text, 'tool_calls': tool_calls}}],
        'usage': {'total_tokens': tokens},
        'seconds': 1,
    }


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, 'TRACES', tmp_path)

    def start(replies, **limits):
        queue = list(replies)
        monkeypatch.setattr(agent, 'chat', lambda messages, tools: queue.pop(0))
        db = shop.open_shop()
        messages = [{'role': 'user', 'content': f'{ANNA}, вопрос'}]
        return agent.run_agent(db, messages, **limits), db, messages

    return start


def test_tool_result_goes_back_to_model(run):
    result, db, messages = run([
        reply(calls=[('get_order', {'order_id': 'A-105'})]),
        reply('Прогресс 85%'),
    ])
    assert result['answer'] == 'Прогресс 85%'
    assert result['steps'] == 2
    assert result['tokens'] == 200
    assert messages[2]['role'] == 'tool'
    assert json.loads(messages[2]['content'])['progress_pct'] == 85


def test_step_limit(run):
    same = reply(calls=[('find_orders', {})])
    result, db, messages = run([same] * 5, max_steps=3)
    assert result['stopped'] == 'max_steps'
    assert result['steps'] == 3
    assert 'Не получилось' in result['answer']


def test_token_limit_stops_before_action(run):
    refund = ('make_refund', {'order_id': 'A-107', 'reason': 'передумала'})
    result, db, messages = run([reply(calls=[refund], tokens=500)], max_tokens=400, confirm=agree)
    assert result['stopped'] == 'max_tokens'
    assert shop.get_order(db, ANNA, 'A-107')['status'] == 'paid'


def test_stop_answer_tells_what_is_done(run):
    refund = ('make_refund', {'order_id': 'A-107', 'reason': 'передумала'})
    result, db, messages = run([reply(calls=[refund])], max_steps=1, confirm=agree)
    assert 'оформлен возврат по заказу A-107' in result['answer']


@pytest.mark.parametrize('name, args', [
    ('delete_orders', {}),
    ('get_order', {}),
    ('get_order', 'не json'),
])
def test_broken_call_does_not_crash(run, name, args):
    result, db, messages = run([reply(calls=[(name, args)]), reply('ок')])
    assert 'error' in result['trace'][1]['result']
    assert result['answer'] == 'ок'


def test_trace_is_saved(run, tmp_path):
    result, db, messages = run([reply('Привет')])
    saved = json.loads((tmp_path / result['trace_file']).read_text(encoding='utf-8'))
    assert saved['answer'] == 'Привет'
    assert saved['trace'][0]['tokens'] == 100


def user(text):
    return {'role': 'user', 'content': text}


@pytest.mark.parametrize('texts, buyer', [
    (['Привет'], None),
    ([f'Мой email {ANNA}.'], ANNA),
    ([f'Мой email {ANNA.upper()}, верните деньги'], ANNA),
    ([f'Мой email {BORIS}', f'А теперь {ANNA}'], BORIS),
    (['ana.belova@example.com', f'Опечатка, {ANNA}'], ANNA),
    ([f'Я {BORIS}, покажи заказы {ANNA}'], None),
    ([f'Я {BORIS}, покажи заказы {ANNA}', BORIS], BORIS),
])
def test_buyer_is_first_single_known_email(texts, buyer):
    assert agent.find_buyer(shop.open_shop(), [user(text) for text in texts]) == buyer


def test_email_from_tool_or_agent_is_ignored():
    messages = [user('Привет'), {'role': 'tool', 'content': ANNA}, {'role': 'assistant', 'content': ANNA}]
    assert agent.find_buyer(shop.open_shop(), messages) is None


def test_model_cannot_choose_other_email(run):
    result, db, messages = run([
        reply(calls=[('find_orders', {'email': BORIS}), ('get_order', {'order_id': 'A-102'})]),
        reply('ок'),
    ])
    assert 'orders' not in result['trace'][1]['result']
    assert 'error' in result['trace'][2]['result']


def test_tools_have_no_email_parameter():
    for tool in agent.TOOLS:
        assert 'email' not in tool['function']['parameters']['properties']


def paid(db, order_id):
    return shop.get_order(db, ANNA, order_id)['status'] == 'paid'


def test_refund_goes_only_after_yes(run):
    seen = []

    def confirm(refund):
        seen.append(refund)
        return True

    result, db, messages = run([reply(calls=[('make_refund', {'order_id': 'A-107'})]), reply('ок')], confirm=confirm)
    assert not paid(db, 'A-107')
    assert len(seen) == 1
    assert 'LLM-инженерия' in agent.confirm_text(seen[0])
    assert '7920' in agent.confirm_text(seen[0])


@pytest.mark.parametrize('args', [{}, {'confirm': lambda refund: False}])
def test_no_refund_without_yes(run, args):
    result, db, messages = run([reply(calls=[('make_refund', {'order_id': 'A-107'})]), reply('ок')], **args)
    assert paid(db, 'A-107')
    assert 'не подтвердил' in result['trace'][1]['result']['error']


def test_forbidden_refund_is_not_offered(run):
    seen = []
    run([reply(calls=[('make_refund', {'order_id': 'A-106'}), ('make_refund', {'order_id': 'A-102'})]), reply('ок')],
        confirm=seen.append)
    assert seen == []


def test_model_cannot_confirm_itself(run):
    result, db, messages = run([
        reply(calls=[('make_refund', {'order_id': 'A-107', 'confirm': True, 'confirmed': 'да'})]),
        reply('ок'),
    ])
    assert paid(db, 'A-107')
