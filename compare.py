TERM_FIELDS = [
    'amount_min',
    'amount_max',
    'term_months_min',
    'term_months_max',
    'annual_rate_percent_max',
    'annual_rate_percent_min',
    'psk_percent_min',
    'psk_percent_max'
]

def compare(old, new):
    changes = list()
    for key in TERM_FIELDS:    
        if old[key] == new[key]:
            continue
        else:
            changes.append({'key': key, 'old': old[key], 'new': new[key]})
        
    return changes

