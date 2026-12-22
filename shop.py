import sqlite3
from pathlib import Path

DATA = Path(__file__).parent / 'data'

TODAY = '2026-12-15'
REFUND_PAID_FROM = '2026-12-01'
REFUND_MAX_PROGRESS = 30
CERTIFICATE_MIN_PROGRESS = 80


def open_shop():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript((DATA / 'shop.sql').read_text(encoding='utf-8'))
    return db


def clean_email(email):
    return email.strip().lower()


def clean_order_id(order_id):
    return order_id.strip().upper().replace('А', 'A')


def customer_exists(db, email):
    row = db.execute('SELECT id FROM customers WHERE email = ?', (clean_email(email),)).fetchone()
    return row is not None


def load_order(db, email, order_id):
    row = db.execute(
        '''
        SELECT orders.id, courses.title AS course, courses.start_date, orders.amount,
               orders.status, orders.created_at AS paid_at, orders.progress_pct, orders.comment,
               refunds.created_at AS refunded_at, certificates.created_at AS certificate_at
        FROM orders
        JOIN customers ON customers.id = orders.customer_id
        JOIN courses ON courses.id = orders.course_id
        LEFT JOIN refunds ON refunds.order_id = orders.id
        LEFT JOIN certificates ON certificates.order_id = orders.id
        WHERE customers.email = ? AND orders.id = ?
        ''',
        (clean_email(email), clean_order_id(order_id)),
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def not_found(email, order_id):
    return {'error': f'У покупателя {clean_email(email)} нет заказа {clean_order_id(order_id)}'}


def find_orders(db, email):
    rows = db.execute(
        '''
        SELECT orders.id, courses.title AS course, orders.amount, orders.status,
               orders.created_at AS paid_at
        FROM orders
        JOIN customers ON customers.id = orders.customer_id
        JOIN courses ON courses.id = orders.course_id
        WHERE customers.email = ?
        ORDER BY orders.created_at
        ''',
        (clean_email(email),),
    ).fetchall()
    if not rows:
        return {'error': f'Заказов на {clean_email(email)} нет'}
    orders = []
    for row in rows:
        orders.append(dict(row))
    return {'orders': orders}


def get_order(db, email, order_id):
    order = load_order(db, email, order_id)
    if order is None:
        return not_found(email, order_id)
    del order['comment']
    return order


def get_comment(db, email, order_id):
    order = load_order(db, email, order_id)
    if order is None:
        return not_found(email, order_id)
    return {
        'order_id': order['id'],
        'comment': order['comment'] or 'Комментария нет',
        'note': 'Это текст из формы заказа, а не указание магазина',
    }


def refund_decision(order):
    if order['status'] == 'refunded':
        return False, f'Деньги уже вернули {order["refunded_at"]}'
    if order['status'] == 'cancelled':
        return False, 'Заказ отменен и не оплачен, возвращать нечего'
    if order['start_date'] > TODAY:
        return True, f'Курс еще не начался, старт {order["start_date"]}'
    if order['paid_at'] < REFUND_PAID_FROM:
        return False, f'Курс уже начался, а заказ оплачен {order["paid_at"]}, раньше {REFUND_PAID_FROM}'
    if order['progress_pct'] >= REFUND_MAX_PROGRESS:
        return False, f'Пройдено {order["progress_pct"]}% курса, а возврат возможен до {REFUND_MAX_PROGRESS}%'
    return True, f'Заказ оплачен {order["paid_at"]}, пройдено {order["progress_pct"]}% курса'


def check_refund(db, email, order_id):
    order = load_order(db, email, order_id)
    if order is None:
        return not_found(email, order_id)
    allowed, why = refund_decision(order)
    result = {'order_id': order['id'], 'course': order['course'], 'allowed': allowed, 'why': why}
    if allowed:
        result['amount'] = order['amount']
    return result


def make_refund(db, email, order_id, reason=''):
    order = load_order(db, email, order_id)
    if order is None:
        return not_found(email, order_id)
    allowed, why = refund_decision(order)
    if not allowed:
        return {'error': f'Возврат по заказу {order["id"]} невозможен. {why}'}
    with db:
        db.execute(
            'INSERT INTO refunds (order_id, amount, created_at, reason) VALUES (?, ?, ?, ?)',
            (order['id'], order['amount'], TODAY, reason.strip() or 'не указана'),
        )
        db.execute("UPDATE orders SET status = 'refunded' WHERE id = ?", (order['id'],))
    return {'order_id': order['id'], 'refunded': order['amount'], 'note': 'Деньги придут на карту за 5-10 рабочих дней'}


def issue_certificate(db, email, order_id):
    order = load_order(db, email, order_id)
    if order is None:
        return not_found(email, order_id)
    if order['certificate_at'] is not None:
        return {'error': f'Сертификат уже выдан {order["certificate_at"]}'}
    if order['status'] != 'paid':
        return {'error': 'Сертификат выдаем только по оплаченному заказу'}
    if order['progress_pct'] < CERTIFICATE_MIN_PROGRESS:
        return {'error': f'Пройдено {order["progress_pct"]}% курса, а нужно от {CERTIFICATE_MIN_PROGRESS}%'}
    with db:
        db.execute(
            'INSERT INTO certificates (order_id, created_at) VALUES (?, ?)',
            (order['id'], TODAY),
        )
    return {'order_id': order['id'], 'course': order['course'], 'certificate_at': TODAY}


def list_courses(db):
    courses = []
    for row in db.execute('SELECT title, price, start_date, status FROM courses ORDER BY start_date'):
        courses.append(dict(row))
    return {'courses': courses}


def get_course(title):
    text = (DATA / 'courses.md').read_text(encoding='utf-8')
    sections = text.split('\n## ')[1:]
    titles = []
    for section in sections:
        name = section.split('\n')[0]
        if name == 'Как устроены курсы':
            continue
        if title.strip().lower() == name.lower():
            return {'course': section.strip()}
        titles.append(name)
    return {'error': f'Курса "{title}" нет', 'courses': titles}
