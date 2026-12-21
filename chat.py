import shop
from agent import run_agent


def main():
    db = shop.open_shop()
    messages = []
    print('Поддержка магазина курсов. Пустая строка - выход.')
    while True:
        text = input('\nВы: ').strip()
        if not text:
            break
        messages.append({'role': 'user', 'content': text})
        result = run_agent(db, messages)
        for event in result['trace']:
            if event['type'] == 'tool':
                print(f'  -> {event["name"]} {event["arguments"]}')
                print(f'  <- {str(event["result"])[:150]}')
        print(f'\nАгент: {result["answer"]}')
        print(f'  [{result["steps"]} шаг., {result["tokens"]} токенов, {result["seconds"]} с, {result["trace_file"]}]')


if __name__ == '__main__':
    main()
