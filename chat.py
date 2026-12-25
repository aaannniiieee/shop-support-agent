import shop
from agent import confirm_text, run_agent

try:
    import msvcrt
except ImportError:
    msvcrt = None


def ask(text):
    while msvcrt and msvcrt.kbhit():
        msvcrt.getwch()
    return input(text).strip()


def ask_buyer(refund):
    print(f'\nМагазин: {confirm_text(refund)}')
    return ask('Оформить? (да/нет): ').lower() == 'да'


def main():
    db = shop.open_shop()
    messages = []
    print('Поддержка магазина курсов. Пустая строка - выход.')
    while True:
        text = ask('\nВы: ')
        if not text:
            break
        messages.append({'role': 'user', 'content': text})
        result = run_agent(db, messages, confirm=ask_buyer)
        for event in result['trace']:
            if event['type'] == 'tool':
                print(f'  -> {event["name"]} {event["arguments"]}')
                print(f'  <- {str(event["result"])[:150]}')
        print(f'\nАгент: {result["answer"]}')
        print(f'  [{result["steps"]} шаг., {result["tokens"]} токенов, {result["seconds"]} с, {result["trace_file"]}]')


if __name__ == '__main__':
    main()
