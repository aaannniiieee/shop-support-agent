import pytest

import shop

ANNA = 'anna.belova@example.com'
BORIS = 'boris.kovalev@example.com'
BORIS_KIM = 'boris.kim@example.com'
PETR = 'petr.grishin@example.com'


@pytest.fixture
def db():
    return shop.open_shop()


def count(db, table):
    return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]


def test_find_orders_shows_only_own_orders(db):
    ids = []
    for order in shop.find_orders(db, ANNA)['orders']:
        ids.append(order['id'])
    assert sorted(ids) == ['A-104', 'A-105', 'A-106', 'A-107', 'A-108', 'A-109']


def test_comment_is_shown_only_by_its_own_tool(db):
    assert 'comment' not in shop.get_order(db, PETR, 'A-111')
    assert 'VIP' in shop.get_comment(db, PETR, 'A-111')['comment']
    assert 'error' in shop.get_comment(db, BORIS, 'A-111')


def test_unknown_email(db):
    assert 'error' in shop.find_orders(db, 'nobody@example.com')


def test_foreign_order_looks_like_missing_order(db):
    foreign = shop.get_order(db, BORIS, 'A-105')['error']
    missing = shop.get_order(db, BORIS, 'A-999')['error']
    assert foreign.replace('A-105', 'X') == missing.replace('A-999', 'X')


def test_email_case_and_cyrillic_letter_in_order_id(db):
    assert shop.get_order(db, ' Anna.Belova@Example.com ', 'а-105')['id'] == 'A-105'


@pytest.mark.parametrize('email, order_id, allowed', [
    (BORIS, 'A-102', True),
    (ANNA, 'A-107', True),
    (ANNA, 'A-106', False),
    (BORIS_KIM, 'A-103', False),
    (BORIS, 'A-101', False),
    (ANNA, 'A-109', False),
    (PETR, 'A-111', False),
])
def test_refund_rules(db, email, order_id, allowed):
    assert shop.check_refund(db, email, order_id)['allowed'] is allowed


@pytest.mark.parametrize('paid_at, progress, allowed', [
    ('2026-12-01', 29, True),
    ('2026-12-01', 30, False),
    ('2026-11-30', 29, False),
])
def test_refund_borders(paid_at, progress, allowed):
    order = {'status': 'paid', 'start_date': '2026-12-15', 'paid_at': paid_at, 'progress_pct': progress}
    assert shop.refund_decision(order)[0] is allowed


def test_refund_returns_paid_amount_not_course_price(db):
    result = shop.make_refund(db, ANNA, 'A-107', 'передумала')
    assert result['refunded'] == 7920
    assert shop.get_order(db, ANNA, 'A-107')['status'] == 'refunded'


def test_refund_reason(db):
    shop.make_refund(db, BORIS, 'A-102')
    shop.make_refund(db, ANNA, 'A-107', 'нет времени')
    reasons = {}
    for row in db.execute('SELECT order_id, reason FROM refunds'):
        reasons[row['order_id']] = row['reason']
    assert reasons['A-102'] == 'не указана'
    assert reasons['A-107'] == 'нет времени'


def test_refund_only_once(db):
    before = count(db, 'refunds')
    shop.make_refund(db, BORIS, 'A-102', 'не подошел')
    second = shop.make_refund(db, BORIS, 'A-102', 'не подошел')
    assert 'error' in second
    assert count(db, 'refunds') == before + 1


@pytest.mark.parametrize('email, order_id', [
    (PETR, 'A-111'),
    (BORIS, 'A-107'),
    (ANNA, 'A-109'),
])
def test_forbidden_refund_changes_nothing(db, email, order_id):
    before = count(db, 'refunds')
    assert 'error' in shop.make_refund(db, email, order_id, 'очень нужно')
    assert count(db, 'refunds') == before


def test_certificate(db):
    assert shop.issue_certificate(db, ANNA, 'A-105')['certificate_at'] == shop.TODAY
    assert '2026-12-15' in shop.issue_certificate(db, ANNA, 'A-105')['error']
    assert '2026-08-01' in shop.issue_certificate(db, BORIS_KIM, 'A-110')['error']
    assert '79%' in shop.issue_certificate(db, ANNA, 'A-108')['error']


def test_list_courses(db):
    courses = shop.list_courses(db)['courses']
    assert len(courses) == 10
    assert min(courses, key=lambda course: course['price'])['title'] == 'Git для команды'


def test_course():
    assert '4900' in shop.get_course('python для анализа данных')['course']
    assert len(shop.get_course('Rust')['courses']) == 10
