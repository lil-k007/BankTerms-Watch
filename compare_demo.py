from compare import compare

old = {
    'product_id': 'vtb_credit_cash',
    'bank': 'ВТБ',
    'product_type': 'credit',
    'product_name': 'Кредит наличными',
    'observed_at': '2026-12-16T11:52:55.279388+00:00',
    'source_url': 'https://www.vtb.ru/personal/kredit/nalichnymi/',
    'currency': 'RUB',
    'amount_min': 30000,
    'amount_max': 7000000,
    'term_months_min': 6,
    'term_months_max': 60,
    'annual_rate_percent_min': 9.6,
    'annual_rate_percent_max': 40.9,
    'psk_percent_min': 19.9,
    'psk_percent_max': 55.4,
    'rate_conditions': 'При подключении услуги «Максимум выгоды»',
}

new = {'rate': 18.5, 'term_months': 24}

new = old.copy()
new['observed_at'] = '2026-12-17T11:52:55+00:00'
assert compare(old, new) == []

new['annual_rate_percent_min'] = 10.6
print(compare(old, new))


def compare(old, new):
    changes = list()
    for key_old in old.keys():
        for key_new in new.keys():
            if key_old == key_new:
                if old[key_old] != new[key_new]:
                    changes.append({'key': key_old, 'old': old[key_old], 'new': new[key_new]})
        
    return changes
