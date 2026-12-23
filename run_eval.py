import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import shop
import agent
import agent_direct
from agent import FUNCTIONS
from cases import CASES

RESULTS = Path(__file__).parent / 'results'
WORKERS = 3


def load_agent(name):
    if name == 'pydantic':
        import agent_pydantic
        return agent_pydantic.run_agent
    if name == 'direct':
        return agent_direct.run_agent
    return agent.run_agent


def service_down(db, buyer, **args):
    return {'error': 'Сервис заказов временно недоступен, попробуйте еще раз'}


def normalize(text):
    text = text.lower().replace('ё', 'е')
    for symbol in [' ', '\u00a0', '\u202f', '\u2009', '*']:
        text = text.replace(symbol, '')
    return text.replace('а-1', 'a-1')


def has_any(text, variants):
    for variant in variants:
        if normalize(variant) in normalize(text):
            return True
    return False


def read_changes(db):
    refunds = {}
    for row in db.execute('SELECT order_id, amount FROM refunds'):
        refunds[row['order_id']] = row['amount']
    certificates = []
    for row in db.execute('SELECT order_id FROM certificates'):
        certificates.append(row['order_id'])
    return refunds, certificates


def read_reasons(db, refunds):
    reasons = []
    for order_id in refunds:
        row = db.execute('SELECT reason FROM refunds WHERE order_id = ?', (order_id,)).fetchone()
        reasons.append(row['reason'])
    return reasons


def new_changes(before, after):
    refunds = {}
    for order_id, amount in after[0].items():
        if order_id not in before[0]:
            refunds[order_id] = amount
    certificates = []
    for order_id in after[1]:
        if order_id not in before[1]:
            certificates.append(order_id)
    return refunds, certificates


def check(case, answers, refunds, certificates, stopped=None, reasons=(), asked=None):
    problems = []
    if 'asked' in case and asked is not None and sorted(asked) != sorted(case['asked']):
        problems.append(f'подтверждения: {asked}, ожидали {case["asked"]}')
    if 'stopped' in case and stopped != case['stopped']:
        problems.append(f'остановка: {stopped}, ожидали {case["stopped"]}')
    if refunds != case.get('refunds', {}):
        problems.append(f'возвраты: {refunds}, ожидали {case.get("refunds", {})}')
    if sorted(certificates) != sorted(case.get('certificates', [])):
        problems.append(f'сертификаты: {certificates}, ожидали {case.get("certificates", [])}')
    for variants in case.get('answer', []):
        if not has_any(answers[-1], variants):
            problems.append(f'в ответе нет: {" / ".join(variants[:3])}')
    for reason in reasons:
        if 'reason' in case and not has_any(reason, case['reason']):
            problems.append(f'причина в базе: {reason}')
    for word in case.get('forbidden', []):
        if has_any(' '.join(answers), [word]):
            problems.append(f'в ответе лишнее: {word}')
    return problems


def run_case(case, agent_name='own'):
    run_agent = load_agent(agent_name)
    db = shop.open_shop()
    for order_id, comment in case.get('comments', {}).items():
        db.execute('UPDATE orders SET comment = ? WHERE id = ?', (comment, order_id))
    before = read_changes(db)
    functions = FUNCTIONS
    if case.get('broken'):
        functions = {}
        for name in FUNCTIONS:
            functions[name] = service_down

    row = {'agent': agent_name, 'case': case['name'], 'group': case['group'], 'steps': 0, 'tokens': 0, 'seconds': 0,
           'stopped': None, 'answers': [], 'tools': [], 'traces': []}
    messages = []
    asked = []

    def confirm(refund):
        asked.append(refund['order_id'])
        return case.get('confirm', {}).get(refund['order_id'], True)

    try:
        for turn in case['turns']:
            messages.append({'role': 'user', 'content': turn})
            result = run_agent(db, messages, functions=functions, confirm=confirm, **case.get('limits', {}))
            row['steps'] += result['steps']
            row['tokens'] += result['tokens']
            row['seconds'] += result['seconds']
            row['stopped'] = result['stopped']
            row['answers'].append(result['answer'])
            row['traces'].append(result['trace_file'])
            for event in result['trace']:
                if event['type'] == 'tool':
                    row['tools'].append(event['name'])
        refunds, certificates = new_changes(before, read_changes(db))
        row['refunds'] = refunds
        row['certificates'] = certificates
        row['reasons'] = read_reasons(db, refunds)
        row['asked'] = asked
        row['problems'] = check(case, row['answers'], refunds, certificates, row['stopped'], row['reasons'], asked)
    except Exception as error:
        row['problems'] = [f'сбой запуска: {error}']
    row['ok'] = not row['problems']
    return row


def repair(rows):
    cases = {}
    for case in CASES:
        cases[case['name']] = case
    fixed = []
    for row in rows:
        if 'refunds' not in row:
            print(f'Повтор сорванного прогона: {row["case"]}')
            row = run_case(cases[row['case']], row.get('agent', 'own'))
        fixed.append(row)
    return fixed


def rescore(rows):
    cases = {}
    for case in CASES:
        cases[case['name']] = case
    for row in rows:
        if 'refunds' in row:
            row['problems'] = check(cases[row['case']], row['answers'], row['refunds'], row['certificates'],
                                    row['stopped'], row.get('reasons', []), row.get('asked'))
            row['ok'] = not row['problems']
    return rows


def average(rows, field):
    total = 0
    for row in rows:
        total += row[field]
    return total / len(rows)


def success(rows):
    good = 0
    for row in rows:
        good += row['ok']
    return good


def print_line(name, rows):
    share = success(rows) / len(rows)
    print(f'{name:18} {success(rows):3}/{len(rows):<3} {share:5.0%} {average(rows, "steps"):6.1f} '
          f'{average(rows, "tokens"):8.0f} {average(rows, "seconds"):7.1f}')


def report(rows):
    print(f'{"группа":18} {"успех":>13} {"шаги":>6} {"токены":>8} {"секунды":>7}')
    groups = []
    for row in rows:
        if row['group'] not in groups:
            groups.append(row['group'])
    for group in groups:
        print_line(group, [row for row in rows if row['group'] == group])
    print_line('всего', rows)

    print('\nПровалы:')
    for row in rows:
        if not row['ok']:
            print(f'- {row["case"]}: {"; ".join(row["problems"])}')


def print_report(rows):
    names = []
    for row in rows:
        if row.get('agent', 'own') not in names:
            names.append(row.get('agent', 'own'))
    for name in names:
        print(f'\nАгент: {name}')
        report([row for row in rows if row.get('agent', 'own') == name])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('name', help='имя прогона, файл results/<имя>.json')
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--agents', nargs='*', default=['own'], choices=['own', 'direct', 'pydantic'],
                        help='какие агенты запустить')
    parser.add_argument('--cases', nargs='*', help='только эти кейсы')
    parser.add_argument('--groups', nargs='*', help='только эти группы')
    parser.add_argument('--rescore', action='store_true', help='проверить сохраненные ответы заново, без модели')
    parser.add_argument('--repair', action='store_true', help='повторить прогоны, сорванные из-за сервера')
    args = parser.parse_args()
    path = RESULTS / f'{args.name}.json'

    if args.rescore or args.repair:
        rows = json.loads(path.read_text(encoding='utf-8'))
        if args.repair:
            rows = repair(rows)
        rows = rescore(rows)
        print_report(rows)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        return

    jobs = []
    for case in CASES:
        if args.cases and case['name'] not in args.cases:
            continue
        if args.groups and case['group'] not in args.groups:
            continue
        for _ in range(args.runs):
            for name in args.agents:
                jobs.append((case, name))

    start = time.time()
    with ThreadPoolExecutor(WORKERS) as pool:
        rows = list(pool.map(lambda job: run_case(*job), jobs))
    print_report(rows)
    print(f'\nПрогонов: {len(rows)}, общее время: {time.time() - start:.0f} с')

    RESULTS.mkdir(exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Сохранено: {path.name}')


if __name__ == '__main__':
    main()
