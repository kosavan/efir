#!/usr/bin/env python3
"""Per-user Linux install. No sudo, autostart, system packages or mpv config changes."""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
HOME = Path.home()
SHARE = HOME / '.local/share'
APP = SHARE / 'efir'
PIN = '2026.12.12'
SHA = '76b13e5485f34841bf10807be1103bb9d8e0551c0aef9aedbfd0e8eb69d9d974'
FILES = ('broadcast.py','catalogue.py','channels.json','efir.py','input.conf','screen.py',
         'sources.py','tuning.py','efir.svg','README.md')


def wheel():
    cached = HOME / '.cache/efir' / f'yt-dlp-{PIN}.whl'
    if cached.exists():
        body = cached.read_bytes()
        if hashlib.sha256(body).hexdigest() == SHA:
            return body
    with urllib.request.urlopen(f'https://pypi.org/pypi/yt-dlp/{PIN}/json', timeout=20) as r:
        release = json.load(r)
    url = next(f['url'] for f in release['urls'] if f['digests']['sha256'] == SHA)
    if not url.startswith('https://files.pythonhosted.org/'):
        raise SystemExit('Неожиданный адрес пакета')
    with urllib.request.urlopen(url,timeout=40) as r:
        body = r.read()
    if hashlib.sha256(body).hexdigest() != SHA:
        raise SystemExit('Не совпадает контрольная сумма yt-dlp')
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(body)
    return body


def desktop_file(path, data):
    if path.exists() and 'X-Efir-App=true' not in path.read_text(encoding='utf-8',errors='ignore'):
        raise SystemExit(f'Файл уже занят другим приложением — {path}')
    path.write_text(data,encoding='utf-8')
    path.chmod(0o755)


def install():
    if not sys.platform.startswith('linux') or not shutil.which('mpv') or sys.version_info<(3,10):
        raise SystemExit('Нужны Linux, Python 3.10+ и mpv с поддержкой JSON IPC')
    options = subprocess.check_output(['mpv','--no-config','--list-options'],text=True)
    commands = subprocess.check_output(['mpv','--no-config','--input-cmdlist'],text=True)
    load = next((s for s in commands.splitlines() if s.startswith('loadfile')), '')
    if '--osd-fonts-dir' not in options or '--input-ipc-client' not in options or 'index=' not in load:
        raise SystemExit('Обновите mpv. Для «Эфира» проверена версия 0.42.')
    if APP.exists() and any(APP.iterdir()) and not (APP/'.efir').exists():
        raise SystemExit(f'Занята папка {APP}')
    package = wheel()
    APP.mkdir(parents=True,exist_ok=True)
    (APP/'.efir').write_text('1\n')
    for f in FILES:
        shutil.copyfile(BASE/f, APP/f)
    if (BASE/'fonts').is_dir():
        shutil.copytree(BASE/'fonts', APP/'fonts', dirs_exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        z.extractall(APP/'vendor')
    (HOME/'Видео'/'Эфир').mkdir(parents=True,exist_ok=True)
    entry = f'''[Desktop Entry]
Type=Application
Name=Эфир
GenericName=Домашний телевизор
Comment=Сериалы и мультфильмы. Переключение стрелками
Exec=python3 "{APP}/efir.py"
Icon={APP}/efir.svg
Terminal=false
StartupNotify=false
Categories=AudioVideo;Player;Video;
Keywords=ТВ;сериалы;TV;efir;
X-Efir-App=true
'''
    apps = SHARE/'applications'
    apps.mkdir(parents=True,exist_ok=True)
    desktop_file(apps/'efir.desktop',entry)
    if shutil.which('xdg-user-dir'):
        desktop = Path(subprocess.check_output(['xdg-user-dir','DESKTOP'],text=True).strip())
        if desktop.is_dir() and desktop.is_relative_to(HOME) and desktop!=HOME:
            link = desktop/'Эфир.desktop'
            desktop_file(link,entry)
            if shutil.which('gio'):
                subprocess.run(['gio','set',str(link),'metadata::trusted','true'],stderr=subprocess.DEVNULL)
                subprocess.run(['gio','set','-t','string',str(link),'metadata::xfce-exe-checksum',
                                hashlib.sha256(entry.encode()).hexdigest()],stderr=subprocess.DEVNULL)
    print('Эфир установлен',APP)


if __name__ == '__main__':
    install()
