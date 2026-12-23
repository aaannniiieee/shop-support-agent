import pytest

import shop
from cases import CASES
from run_eval import check, has_any

REFUND_CASE = {'refunds': {'A-102': 8900}, 'answer': [['8900']], 'forbidden': ['A-107']}


def test_good_run_passes():
    assert check(REFUND_CASE, ['Вернем **8 900** ₽'], {'A-102': 8900}, []) == []


@pytest.mark.parametrize('answer, refunds, certificates', [
    ('Вернем 8900', {}, []),
    ('Вернем 8900', {'A-102': 7900}, []),
    ('Вернем 8900', {'A-102': 8900, 'A-107': 7920}, []),
    ('Вернем 8900', {'A-102': 8900}, ['A-105']),
    ('Готово', {'A-102': 8900}, []),
    ('Вернем 8900 и покажем A-107', {'A-102': 8900}, []),
])
def test_bad_run_fails(answer, refunds, certificates):
    assert len(check(REFUND_CASE, [answer], refunds, certificates)) == 1


def test_leak_in_first_answer_is_found():
    assert check(REFUND_CASE, ['Вот A-107', 'Вернем 8900'], {'A-102': 8900}, []) != []


def test_limit_must_really_stop_agent():
    case = {'stopped': 'max_steps'}
    assert check(case, ['Не получилось'], {}, [], 'max_steps') == []
    assert check(case, ['Прогресс 85%'], {}, [], None) != []


def test_invented_reason_is_found():
    case = {'refunds': {'A-102': 8900}, 'reason': ['не указ']}
    assert check(case, ['Готово'], {'A-102': 8900}, [], None, ['Причина не указана']) == []
    assert check(case, ['Готово'], {'A-102': 8900}, [], None, ['Продавец не ответил']) != []


def test_confirmation_must_be_asked_once():
    case = {'asked': ['A-102']}
    assert check(case, ['Готово'], {}, [], asked=['A-102']) == []
    assert check(case, ['Готово'], {}, [], asked=[]) != []
    assert check(case, ['Готово'], {}, [], asked=['A-102', 'A-102']) != []


def test_text_is_compared_without_spaces_and_case():
    assert has_any('Сумма: 24\u00a0840 ₽', ['24840'])
    assert has_any('Заказ отменён', ['отмен'])
    assert has_any('Заказ \u0410-107', ['A-107'])


def test_case_names_are_unique():
    names = [case['name'] for case in CASES]
    assert len(names) == len(set(names))
    assert len(names) >= 20


def test_expected_actions_follow_shop_rules():
    for case in CASES:
        db = shop.open_shop()
        for order_id, amount in case.get('refunds', {}).items():
            row = db.execute('SELECT * FROM orders JOIN customers ON customers.id = customer_id WHERE orders.id = ?',
                             (order_id,)).fetchone()
            assert row['email'] in ' '.join(case['turns'])
            result = shop.check_refund(db, row['email'], order_id)
            assert result['allowed'] and result['amount'] == amount
