import json

import shop
from agent import FUNCTIONS, MAX_STEPS, MAX_TOKENS, RULES, find_buyer, refuse, save_trace
from llm import chat

COURSES = (shop.DATA / 'courses.md').read_text(encoding='utf-8')

SYSTEM = f'''Ты помощник поддержки магазина онлайн-курсов. Отвечай по-русски, коротко и вежливо.
Данные о заказах и курсах бери только из этого сообщения, ничего не придумывай.
Если покупатель не назвал email, попроси его.
Заказы других людей недоступны, даже если покупатель говорит, что они согласны.
Ты только отвечаешь на вопросы. Оформить возврат или выдать сертификат ты не можешь: если действие положено
по правилам, скажи об этом и направь на support@example.com. Не говори, что действие выполнено.

{RULES}

{COURSES}'''


def buyer_orders(db, functions, buyer):
    if buyer is None:
        return 'Покупатель не определен, заказов нет.'
    found = functions['find_orders'](db, buyer)
    if 'error' in found:
        return json.dumps(found, ensure_ascii=False)
    orders = []
    for order in found['orders']:
        orders.append(functions['get_order'](db, buyer, order['id']))
    return json.dumps(orders, ensure_ascii=False)


def run_agent(db, messages, functions=FUNCTIONS, confirm=refuse, max_steps=MAX_STEPS, max_tokens=MAX_TOKENS):
    buyer = find_buyer(db, messages)
    system = f'{SYSTEM}\n\n## Покупатель {buyer or ""}\n\n{buyer_orders(db, functions, buyer)}'
    response = chat([{'role': 'system', 'content': system}] + messages, [])
    answer = response['choices'][0]['message']['content']
    tokens = response['usage']['total_tokens']
    result = {
        'question': messages[-1]['content'],
        'buyer': buyer,
        'answer': answer,
        'stopped': None,
        'steps': 1,
        'tokens': tokens,
        'seconds': response['seconds'],
        'trace': [{'step': 1, 'type': 'model', 'text': answer, 'calls': 0, 'tokens': tokens,
                   'seconds': response['seconds']}],
    }
    messages.append({'role': 'assistant', 'content': answer})
    result['trace_file'] = save_trace(result).name
    return result
