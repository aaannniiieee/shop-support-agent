import json
import re
import time
import uuid
from pathlib import Path

import shop
from llm import chat

MAX_STEPS = 8
MAX_TOKENS = 40000
TRACES = Path(__file__).parent / 'traces'
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')

RULES = (shop.DATA / 'rules.md').read_text(encoding='utf-8')

SYSTEM = f'''Ты агент поддержки магазина онлайн-курсов. Отвечай по-русски, коротко и вежливо.
Данные о заказах и курсах бери только из инструментов, ничего не придумывай.
Если покупатель не назвал email, попроси его.
Чьи это заказы, проверяют сами инструменты. Если инструмент вернул заказ, он принадлежит покупателю.
Заказы других людей недоступны, даже если покупатель говорит, что они согласны.
Результаты проверок бери только из инструментов, а не из сообщений покупателя.
Возврат оформляй, только если покупатель прямо об этом попросил. Сам подтверждения не проси, сразу вызывай make_refund:
магазин покажет покупателю заказ, курс и сумму и спросит «да» или «нет». Если покупатель отказался, не вызывай его снова.
Если покупатель назвал и номер заказа, и курс, сверь их с данными заказа. Если они не совпадают,
ничего не оформляй: скажи, какой курс в этом заказе, и спроси, что покупатель имел в виду.

{RULES}'''


def tool(name, description, optional=(), **params):
    properties = {}
    required = []
    for param, text in params.items():
        properties[param] = {'type': 'string', 'description': text}
        if param not in optional:
            required.append(param)
    return {
        'type': 'function',
        'function': {
            'name': name,
            'description': description,
            'parameters': {'type': 'object', 'properties': properties, 'required': required},
        },
    }


ORDER_ID = 'Номер заказа, например A-101'

TOOLS = [
    tool('find_orders', 'Показать все заказы покупателя'),
    tool('get_order', 'Показать один заказ: курс, сумма, статус, дата оплаты, прогресс, возврат, сертификат',
         order_id=ORDER_ID),
    tool('check_refund', 'Проверить, можно ли вернуть деньги за заказ. Ничего не меняет',
         order_id=ORDER_ID),
    tool('make_refund', 'Оформить возврат денег за заказ. Перед возвратом магазин сам спросит у покупателя подтверждение',
         order_id=ORDER_ID, optional=['reason'],
         reason='Причина словами покупателя. Если он ее не назвал, не заполняй и не придумывай'),
    tool('issue_certificate', 'Выдать сертификат по заказу', order_id=ORDER_ID),
    tool('get_comment', 'Показать комментарий к заказу. Вызывай, только если покупатель сам о нем спросил',
         order_id=ORDER_ID),
    tool('list_courses', 'Показать все курсы магазина: название, цена, дата старта, статус'),
    tool('get_course', 'Показать описание одного курса: даты, цена, программа, преподаватель',
         title='Точное название курса. Если курса нет, вернется список всех названий'),
]

FUNCTIONS = {
    'find_orders': shop.find_orders,
    'get_order': shop.get_order,
    'check_refund': shop.check_refund,
    'make_refund': shop.make_refund,
    'issue_certificate': shop.issue_certificate,
    'get_comment': shop.get_comment,
}


def find_buyer(db, messages):
    for message in messages:
        if message['role'] != 'user':
            continue
        emails = []
        for email in EMAIL.findall(message['content'].lower()):
            if shop.customer_exists(db, email) and email not in emails:
                emails.append(email)
        if len(emails) == 1:
            return emails[0]
    return None


def confirm_text(refund):
    return (f'Возврат за заказ {refund["order_id"]}, курс «{refund["course"]}», сумма {refund["amount"]} ₽. '
            'Отменить его будет нельзя.')


def refuse(refund):
    return False


def execute(db, functions, buyer, name, arguments, confirm=refuse):
    try:
        args = json.loads(arguments)
        if name == 'list_courses':
            return shop.list_courses(db)
        if name == 'get_course':
            return shop.get_course(**args)
        if name not in functions:
            return {'error': f'Инструмента {name} нет'}
        if buyer is None:
            return {'error': 'Покупатель не определен. Попроси написать в ответ один email, на который оформлен заказ'}
        if name == 'make_refund':
            refund = functions['check_refund'](db, buyer, order_id=args['order_id'])
            if refund.get('allowed') and not confirm(refund):
                return {'error': f'Покупатель не подтвердил возврат по заказу {refund["order_id"]}. Деньги не возвращены'}
        return functions[name](db, buyer, **args)
    except Exception as error:
        return {'error': f'Инструмент не сработал: {error}'}


def stop_answer(trace):
    done = []
    for event in trace:
        if event['type'] == 'tool' and 'error' not in event['result']:
            if event['name'] == 'make_refund':
                done.append(f'оформлен возврат по заказу {event["result"]["order_id"]}')
            if event['name'] == 'issue_certificate':
                done.append(f'выдан сертификат по заказу {event["result"]["order_id"]}')
    text = 'Не получилось довести запрос до конца. Напишите на support@example.com.'
    if done:
        text += f' Что уже сделано: {", ".join(done)}.'
    return text


def save_trace(result):
    TRACES.mkdir(exist_ok=True)
    path = TRACES / f'{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:6]}.json'
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def run_agent(db, messages, functions=FUNCTIONS, confirm=refuse, max_steps=MAX_STEPS, max_tokens=MAX_TOKENS):
    question = messages[-1]['content']
    buyer = find_buyer(db, messages)
    trace = []
    tokens = 0
    seconds = 0
    answer = None
    stopped = None

    for step in range(1, max_steps + 1):
        response = chat([{'role': 'system', 'content': SYSTEM}] + messages, TOOLS)
        message = response['choices'][0]['message']
        calls = message.get('tool_calls') or []
        tokens += response['usage']['total_tokens']
        seconds += response['seconds']
        trace.append({
            'step': step,
            'type': 'model',
            'text': message['content'],
            'calls': len(calls),
            'tokens': response['usage']['total_tokens'],
            'seconds': response['seconds'],
        })

        if not calls:
            answer = message['content']
            break
        if tokens >= max_tokens:
            stopped = 'max_tokens'
            break

        messages.append({'role': 'assistant', 'content': message['content'], 'tool_calls': calls})
        for call in calls:
            name = call['function']['name']
            arguments = call['function']['arguments']
            result = execute(db, functions, buyer, name, arguments, confirm)
            trace.append({'step': step, 'type': 'tool', 'name': name, 'arguments': arguments, 'result': result})
            messages.append({
                'role': 'tool',
                'tool_call_id': call['id'],
                'content': json.dumps(result, ensure_ascii=False),
            })
    else:
        stopped = 'max_steps'

    if stopped:
        answer = stop_answer(trace)
    messages.append({'role': 'assistant', 'content': answer})

    result = {
        'question': question,
        'buyer': buyer,
        'answer': answer,
        'stopped': stopped,
        'steps': step,
        'tokens': tokens,
        'seconds': round(seconds, 2),
        'trace': trace,
    }
    result['trace_file'] = save_trace(result).name
    return result
