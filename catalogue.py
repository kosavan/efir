"""Rebuild the index from public RUTUBE playlists. Only IDs and labels are stored."""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITCOMS = {
    '339302': 'Теория большого взрыва',
    '410920': 'Друзья',
    '335509': 'Как я встретил вашу маму',
    '338124': 'Офис',
    '1507635': 'Клиника',
    '1332109': 'Альф',
    '500224': 'Все ненавидят Криса',
    '638710': 'Две девицы на мели',
    '851276': 'Малкольм в центре внимания',
    '376545': 'Бывает и хуже',
    '342341': 'Книжный магазин Блэка',
    '491713': 'Сайнфелд',
    '625128': 'Сообщество',
    '878209': 'Женаты и с детьми',
    '1138618': 'В Филадельфии всегда солнечно',
}
CARTOONS = {
    '672762': 'Чип и Дейл спешат на помощь',
    '686776': 'Утиные истории',
    '652121': 'Чёрный плащ',
    '606539': 'Чудеса на виражах',
    '853133': 'Тимон и Пумба',
    '770062': 'Аладдин',
    '801911': 'Том и Джерри',
    '850413': 'Что новенького, Скуби-Ду?',
    '1101545': 'Эй, Арнольд!',
    '1214977': 'Котопёс',
    '1228765': 'Ох уж эти детки!',
    '1439170': 'Губка Боб Квадратные Штаны',
    '379507': 'Приключения Джеки Чана',
    '795465': 'Черепашки-ниндзя',
    '607603': 'Шаман Кинг',
}
SOURCES = {**SITCOMS, **CARTOONS}
SEASON_EPISODE = (
    r'(\d+)\s*сезон[\s,./–—-]*(\d+)(?:\s*(?:[-–—,]|и)\s*(\d+))?\s*сери',
    r'(\d+)\s*сезон[\s,./–—-]*серия\s*(\d+)',
    r'сезон\s*(\d+)[\s,./–—-]*серия\s*(\d+)',
    r's(\d+)e(\d+)',
)


def source_url(key):
    return f'https://rutube.ru/plst/{key}/'


def playlist(key):
    from yt_dlp import YoutubeDL
    with YoutubeDL(dict(quiet=True, extract_flat=True, cachedir=False, socket_timeout=12,
                        retries=2, extractor_retries=2)) as y:
        for entry in y.extract_info(source_url(key), download=False)['entries']:
            yield entry['id'], entry.get('title') or '', entry.get('duration')


def episode(key, title):
    if re.search(r'трейлер|тизер|фрагмент|спецвыпуск|сборник', title, re.I):
        return None
    if key == '607603':
        match = re.search(r'(\d+)\s+серия', title, re.I)
        if match and 1 <= int(match[1]) <= 64:
            return 0, int(match[1]), None
        return None
    for pattern in SEASON_EPISODE:
        match = re.search(pattern, title, re.I)
        if match:
            season, first, *end = match.groups()
            if key == '1439170' and int(season) > 6:
                return None
            return int(season), int(first), int(end[0]) if end and end[0] else None
    return None


def channel(key, rows):
    unique = {}
    seen = set()
    for code, title, duration in rows:
        if not re.fullmatch('[a-f0-9]{32}', code) or code in seen:
            continue
        if duration and float(duration) < (180 if key == '801911' else 540):
            continue
        parsed = episode(key, title)
        if parsed is None:
            continue
        season, first, last = parsed
        label = f'Сезон {season}   /   ' if season else ''
        label += f'Серии {first}–{last}' if last else f'Серия {first}'
        unique.setdefault((season, first), ['ru:' + code, label])
        seen.add(code)
    items = [unique[x] for x in sorted(unique)]
    return dict(name=SOURCES[key], source=source_url(key),
                group='Мультсериалы' if key in CARTOONS else 'Ситкомы', items=items)


def build(fetch=playlist):
    target = HERE / 'channels.json'
    existing = json.loads(target.read_text(encoding='utf-8')) if target.exists() else []
    result = []
    for key in SOURCES:
        ch = channel(key, fetch(key))
        old = next((len(c['items']) for c in existing if c['source']==ch['source']), 0)
        if len(ch['items']) < max(1, old * 0.9):
            raise SystemExit(f"Неполный список «{ch['name']}». Каталог оставлен без изменений.")
        print(ch['name'], len(ch['items']), ch['items'][0][1], ch['items'][-1][1])
        result.append(ch)
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    tmp.replace(target)


if __name__ == '__main__':
    sys.path.insert(0, str(HERE / 'vendor'))
    build()
