from urllib.request import urlopen
from urllib.error import HTTPError, URLError
import json
from datetime import datetime, timezone


# функция для сохранения snapshot
def save_snapshot(url, name):
    fetched_at = datetime.now(timezone.utc)
    stamp = fetched_at.astimezone().strftime('%Y-%m-%d %H-%M-%S_%f') # .astimezone() берёт местное время Mac
    base = f'{name}_{stamp}' # что-то на подобие маски, для сохранения

    with urlopen(url, timeout=5) as response:
        html = response.read()
        metadata = {
            'url': response.geturl(), 
            # isoformat для того, чтобы json.dump() смог записать время и дату:
            'fetched_at': fetched_at.isoformat(),
            'status': response.status
        }
        with open(f'snapshots/{base}.html', 'xb') as snapshot:
            snapshot.write(html)
        with open(f'snapshots/{base}.json', 'x', encoding='utf-8') as json_file:
            json.dump(metadata, json_file)

# список источников
sources = [
    ('https://www.vtb.ru/personal/kredit/nalichnymi/', 'vtb_credit_cash'),
    ('https://www.vtb.ru/personal/vklady-i-scheta/vtb-vklad-r/', 'vtb_deposit'),
]

def main():
    for url, name in sources:
        try:
            save_snapshot(url, name)

        except HTTPError as e:
            print(f'{name} HTTP {e.code}')

        except URLError as e:
            print(f'{name} не удалось подключиться: {e.reason}')


if __name__ == '__main__':
    main()