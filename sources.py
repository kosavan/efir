"""Resolve only public episode URLs. Temporary playback URLs stay in memory."""
import json
import queue
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'vendor'))
RUTUBE = 'https://rutube.ru/'
VK = 'https://vkvideo.ru/'


def episode_url(code):
    if re.fullmatch('ru:[0-9a-f]{32}', code):
        return RUTUBE + 'video/' + code[3:] + '/'
    if re.fullmatch(r'vk:-?\d+_\d+', code):
        return VK + 'video' + code[3:]
    return code


def classify(code):
    link = episode_url(code)
    host = urlparse(link).hostname
    if host in ('rutube.ru', 'www.rutube.ru'):
        return 'RUTUBE'
    if host in ('vk.com', 'vkvideo.ru', 'vk.ru', 'www.vk.com'):
        return 'VK Видео'
    return 'Онлайн' if host else 'Медиатека'


def channels(folder):
    data = json.loads((ROOT / 'channels.json').read_text(encoding='utf-8'))
    movies = {'.mp4', '.mkv', '.mov', '.m4v', '.avi', '.webm', '.ts'}
    def natural(f):
        return [int(s) if s.isdigit() else s for s in re.split(r'(\d+)', str(f).casefold())]
    for f in sorted(folder.glob('*'), key=natural):
        if f.name.startswith('.'):
            continue
        if f.is_dir():
            paths = [p for p in f.rglob('*') if p.is_file() and p.suffix.lower() in movies]
            items = [[str(p.absolute()), p.stem] for p in sorted(paths, key=natural)]
        elif f.suffix.lower() in ('.m3u', '.m3u8', '.txt'):
            items = []
            for line in f.read_text(encoding='utf-8-sig', errors='replace').splitlines():
                line = line.strip()
                if line.startswith(('https://','http://')) and len(line)<4096:
                    items.append([line,''])
        else:
            continue
        if items:
            data.append({'name':f.name if f.is_dir() else f.stem, 'items':items, 'source':'local:'+f.name})
    return data


class Quiet:
    def debug(self, *_): pass
    def warning(self, *_): pass
    def error(self, *_): pass


class Resolver:
    """One pending request per worker. Ignore obsolete results on fast zapping."""
    def __init__(self, events):
        self.events = events
        self.jobs = queue.Queue()
        self.latest = None
        for _ in range(2):
            threading.Thread(target=self.worker, daemon=True).start()

    def submit(self, n, code):
        self.latest = n
        self.jobs.put((n, code))

    def worker(self):
        backend = None
        while True:
            n, code = self.jobs.get()
            if n != self.latest:
                continue
            try:
                site = classify(code)
                url = episode_url(code)
                if site in ('RUTUBE', 'VK Видео'):
                    if backend is None:
                        from yt_dlp import YoutubeDL
                        backend = YoutubeDL(dict(quiet=True, logger=Quiet(), cachedir=False, noplaylist=True,
                                                 socket_timeout=7, retries=0, extractor_retries=0,
                                                 format='b[height<=480]/b[height<=540]/b[height<=720]/b'))
                    d = backend.extract_info(url, download=False)
                    if not d or d.get('_type') == 'playlist' or d.get('has_drm'):
                        raise ValueError('Not a playable episode')
                    url = d['url']
                    if not url.startswith(('https://','http://')):
                        raise ValueError('Unsupported stream')
                    opts = {'user-agent':d['http_headers']['User-Agent'],
                            'referrer':VK if site=='VK Видео' else RUTUBE}
                    title = d.get('title','')
                else:
                    if not url.startswith(('https://','http://','/')):
                        raise ValueError('Unsupported file')
                    opts, title = {}, ''
                duration = d.get('duration') if site in ('RUTUBE','VK Видео') else None
                self.events.put(dict(event='resolved', n=n, url=url, options=opts, title=title,
                                     duration=duration))
            except Exception as exc:
                self.events.put(dict(event='unavailable', n=n, error=type(exc).__name__))
