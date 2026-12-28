#!/usr/bin/env python3
"""Эфир: a keyboard TV for mpv, using its local, inherited IPC socket."""
import json
import hashlib
import os
import queue
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path
from time import monotonic as now

import screen
from sources import ROOT, Resolver, channels, classify

os.umask(0o077)


def bookmark_id(code):
    if code.startswith(('http://', 'https://')):
        return 'link:' + hashlib.sha256(code.encode()).hexdigest()
    return code


class TV:
    def __init__(self, library, state_file, extra=()):
        self.channels = library
        self.file = state_file
        try:
            self.data = json.loads(state_file.read_text('utf-8'))
        except (OSError, ValueError):
            self.data = {}
        self.history = self.data.setdefault('history', {})
        self.ch = next((i for i,c in enumerate(library) if c['source']==self.data.get('last')), 0)
        self.volume = self.data.get('volume', 72)
        self.effect = self.data.get('crt', True)
        self.fill = True
        self.index = self.serial = self.failures = 0
        self.time = self.duration = self.seek_to = 0
        self.info_until = self.msg_until = self.deadline = 0
        self.last_save = self.last_progress = now()
        self.paused = self.muted = self.loaded = self.running = False
        self.guide = None
        self.previous = None
        self.digits, self.number_until = '', 0
        self.groups = {}
        self.selection = {}
        for i,c in enumerate(library):
            self.groups.setdefault(c.get('group','Свои'), []).append(i)
        self.overlay = {}
        self.phase = 'idle'
        self.entry = None
        self.detail = self.message = ''
        self.events = queue.Queue()
        self.resolver = Resolver(self.events)
        self.socket, child = socket.socketpair()
        args = ['mpv', '--no-config', '--no-ytdl', '--no-load-scripts', '--no-osc', '--osd-level=0',
                '--idle=yes', '--force-window=immediate', '--no-input-default-bindings',
                '--input-conf='+str(ROOT/'input.conf'), '--input-ipc-client=fd://'+str(child.fileno()),
                '--osd-fonts-dir='+str(ROOT/'fonts'),
                '--title=Эфир', '--fullscreen=yes', '--no-border', '--keepaspect=yes', '--panscan=1',
                '--no-keepaspect-window', '--cursor-autohide=500', '--stop-screensaver=yes',
                '--vo=gpu,xv,x11', '--gpu-api=opengl', '--hwdec=no', '--vd-lavc-threads=2',
                '--interpolation=no', '--scale=bilinear', '--cscale=bilinear', '--dscale=bilinear',
                '--volume='+str(self.volume), '--volume-max=100', '--no-resume-playback',
                '--no-save-position-on-quit', '--sub-auto=no', '--audio-file-auto=no',
                '--network-timeout=9', '--cache-secs=14', '--demuxer-max-bytes=24MiB',
                '--demuxer-max-back-bytes=5MiB', '--no-terminal', *extra]
        self.player = subprocess.Popen(args, pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child.close()
        self.running = True
        threading.Thread(target=self.read, daemon=True).start()
        for i,k in enumerate(['time-pos','duration','pause','fullscreen','paused-for-cache']):
            self.cmd('observe_property',i+1,k)
        self.retune(self.ch)

    def read(self):
        try:
            with self.socket.makefile('rb') as f:
                for line in f:
                    msg = json.loads(line)
                    if msg.get('event') or msg.get('request_id') or msg.get('error') != 'success':
                        self.events.put(msg)
        except (OSError,ValueError):
            pass
        finally:
            self.events.put({'event':'shutdown'})

    def cmd(self, *args, req=0):
        try:
            self.socket.sendall((json.dumps(dict(command=args,request_id=req),ensure_ascii=False)+'\n').encode())
        except OSError:
            self.running = False

    @property
    def station(self):
        return self.channels[self.ch]

    @property
    def episode(self):
        return self.station['items'][self.index]

    def bookmark(self, ch):
        c = self.channels[ch]
        h = self.history.get(c['source'], {})
        idx = next((i for i,(code,_) in enumerate(c['items']) if bookmark_id(code)==h.get('code')),None)
        if idx is None:
            return 0, 0
        return idx, max(0,h.get('second',0))

    def remember(self):
        if self.loaded:
            self.history[self.station['source']] = {'code':bookmark_id(self.episode[0]), 'second':int(self.time)}
            self.data['last'] = self.station['source']

    def save(self):
        self.remember()
        self.data.update(crt=self.effect,volume=self.volume)
        self.last_save = now()
        try:
            self.file.parent.mkdir(parents=True,exist_ok=True)
            tmp = self.file.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data,ensure_ascii=False,indent=2),encoding='utf-8')
            tmp.replace(self.file)
        except OSError:
            pass

    def layer(self, i, data):
        if self.overlay.get(i) == data:
            return
        self.overlay[i] = data
        if data:
            self.cmd('osd-overlay',i,'ass-events',data,1280,800,i)
        else:
            self.cmd('osd-overlay',i,'none','',1280,800,i)

    def label(self):
        return self.episode[1] or self.detail or f'Выпуск {self.index+1}'

    def following(self):
        items = self.station['items']
        i = (self.index+1)%len(items)
        name = items[i][1] or f'Выпуск {i+1}'
        current = self.label().partition('   /   ')
        other = name.partition('   /   ')
        if current[1] and current[0]==other[0]:
            return other[2]
        return name

    def group(self, number):
        return self.channels[number].get('group','Свои')

    def draw(self):
        playing = self.phase == 'play'
        self.layer(1,screen.crt() if playing and self.effect else '')
        self.layer(2,screen.bug(self.ch+1, self.group(self.ch)=='Мультсериалы') if playing and not self.digits else '')
        info = playing and not self.show_guide and (now()<self.info_until or self.paused)
        self.layer(3, screen.lower(self.station['name'], self.label(), classify(self.episode[0]),
                                   self.time, self.duration, self.paused, self.following()) if info else '')
        self.layer(4, '' if playing else screen.card(self.ch+1,self.station['name'],self.label(),self.message))
        self.layer(5,screen.toast(self.toast_msg) if now()<self.msg_until and not self.show_guide else '')
        if self.show_guide:
            rows = []
            group = self.group(self.guide)
            for i in self.groups[group]:
                c = self.channels[i]
                k, pos = (self.index,self.time) if i == self.ch else self.bookmark(i)
                ep = self.label() if i == self.ch else c['items'][k][1] or f'Выпуск {k+1}'
                rows.append((i,c['name'],ep,pos))
            self.layer(6,screen.guide(rows,self.guide,self.ch,list(self.groups),group))
        else:
            self.layer(6,'')
        self.layer(7,screen.number(self.digits) if self.digits else '')

    @property
    def show_guide(self):
        return self.guide is not None

    def say(self,msg):
        self.toast_msg = msg
        self.msg_until = now()+1.9
        self.draw()

    def retune(self, ch, idx=None, second=0, automatic=False):
        if self.loaded and self.ch != ch % len(self.channels):
            self.previous = self.ch
        self.remember()
        self.serial += 1
        self.entry = None
        if not automatic:
            self.failures = 0
        self.ch = ch % len(self.channels)
        if idx is None:
            idx, second = self.bookmark(self.ch)
        self.index = idx % len(self.station['items'])
        self.loaded = self.paused = False
        self.time = self.seek_to = second
        self.duration = self.info_until = self.msg_until = 0
        self.detail = ''
        self.phase = 'tune'
        self.message = 'Настройка канала'
        self.deadline = now()+0.14
        self.draw()
        self.cmd('stop')
        self.cmd('set_property','pause',False)
        self.cmd('set_property','fullscreen',True)
        self.cmd('set_property','panscan',1 if self.fill else 0)

    def failure(self):
        self.remember()
        self.loaded = False
        self.entry = None
        self.serial += 1
        self.failures += 1
        self.cmd('stop')
        if self.failures == 1:
            self.seek_to = int(self.time)
            self.phase,self.message,self.deadline = 'retry','Сигнал пропал. Подключаемся снова',now()+1.7
        elif self.failures < 4 and len(self.station['items']) > 1:
            self.phase,self.message,self.deadline = 'skip','Серия недоступна. Включаем следующую',now()+2
        else:
            self.phase,self.message,self.deadline = 'wait','Нет сигнала. Повтор через минуту   /   Enter сейчас',now()+60
        self.draw()

    def tune_number(self):
        n = int(self.digits)
        self.digits, self.number_until = '', 0
        self.guide = None
        if 1 <= n <= len(self.channels):
            if self.ch == n-1 and self.loaded:
                self.info_until = now()+4
                self.draw()
            else:
                self.retune(n-1)
        else:
            self.say('Такого канала нет')

    def key(self, k):
        if k.isdecimal() and len(k)==1:
            self.digits += k
            if len(self.digits)==2 or int(self.digits)*10>len(self.channels):
                self.tune_number()
            else:
                self.number_until = now()+1.65
                self.draw()
            return
        if self.digits:
            if k=='enter':
                self.tune_number()
                return
            self.digits, self.number_until = '', 0
            self.draw()
            if k in ('escape','back'):
                return
        if k == 'quit' or (k == 'escape' and not self.show_guide):
            self.running = False
            return
        if k in ('guide','escape'):
            self.guide = None if self.show_guide else self.ch
            self.draw()
        elif k == 'back':
            if self.show_guide:
                self.guide = None
                self.draw()
            elif self.previous is not None:
                self.retune(self.previous)
            else:
                self.say('Первый канал за сеанс')
        elif self.show_guide and k in ('up','down','enter','next','prev','pause'):
            group = self.group(self.guide)
            members = self.groups[group]
            if k in ('up','down'):
                self.guide = members[(members.index(self.guide)+(-1 if k=='up' else 1))%len(members)]
            elif k in ('next','prev'):
                self.selection[group] = self.guide
                names = list(self.groups)
                target = names[(names.index(group)+(1 if k=='next' else -1))%len(names)]
                self.guide = self.selection.get(target,self.groups[target][0])
            else:
                choice,self.guide = self.guide,None
                if choice != self.ch:
                    self.retune(choice)
            self.draw()
        elif k in ('up','down'):
            self.retune(self.ch+(1 if k=='up' else -1))
        elif k in ('prev','next'):
            self.retune(self.ch,self.index+(1 if k=='next' else -1))
        elif k == 'restart':
            self.retune(self.ch,self.index)
        elif k in ('pause','enter'):
            if self.phase in ('retry','skip','wait'):
                self.retune(self.ch,self.index,self.seek_to)
            elif self.loaded:
                self.cmd('cycle','pause')
        elif k in ('forward','backward') and self.loaded:
            self.cmd('seek', 15 if k=='forward' else -15,'relative')
            self.info_until = now()+2.5
            self.draw()
        elif k == 'info':
            self.info_until = now()+5
            self.draw()
        elif k == 'fullscreen':
            self.cmd('set_property','fullscreen',True)
        elif k == 'fit':
            self.fill = not self.fill
            self.cmd('set_property','panscan',1 if self.fill else 0)
            self.say('Экран заполнен' if self.fill else 'Кадр целиком')
        elif k == 'crt':
            self.effect = not self.effect
            self.say('Кинескоп включён' if self.effect else 'Кинескоп выключен')
        elif k in ('louder','quieter','mute'):
            self.muted = not self.muted if k == 'mute' else False
            if k!='mute':
                self.volume = max(0,min(self.volume + (4 if k=='louder' else -4),100))
            self.cmd('set_property','mute',self.muted)
            self.cmd('set_property','volume',self.volume)
            self.say('Без звука' if self.muted else f'Громкость   {self.volume}%')

    def event(self,e):
        tag = e.get('event')
        if tag == 'client-message' and e.get('args',[])[:1]==['efir']:
            self.key(e['args'][1])
        elif tag == 'shutdown':
            self.running = False
        elif tag in ('resolved','unavailable') and e['n']==self.serial and self.phase=='resolve':
            if tag=='unavailable':
                self.failure()
                return
            m = re.search(r'серия\s+(\d+)\.?\s*(.*)',e['title'] or '',re.I)
            if m:
                self.detail = ('Серия '+m[1]+('   /   '+m[2] if m[2] else ''))
            opts = e['options']
            if self.seek_to > 2:
                opts['start'] = str(int(self.seek_to))
            self.phase,self.deadline = 'loading',now()+21
            self.cmd('loadfile', e['url'],'replace',-1,opts,req=self.serial)
        elif not tag and e.get('request_id')==self.serial and e.get('error')!='success':
            self.failure()
        elif tag == 'start-file' and self.phase=='loading':
            self.entry = e.get('playlist_entry_id')
        elif tag=='file-loaded' and self.phase=='loading' and self.entry is not None:
            self.phase = 'play'
            self.loaded = True
            self.deadline = 0
            self.last_progress = now()
            self.info_until = now()+4
            self.draw()
        elif tag=='end-file' and self.entry is not None and e.get('playlist_entry_id')==self.entry:
            if e['reason']=='eof' and self.loaded:
                if self.duration and self.time+12 < self.duration:
                    self.failure()
                else:
                    self.retune(self.ch,self.index+1)
                    self.history[self.station['source']] = {'code':bookmark_id(self.episode[0]), 'second':0}
                    self.data['last'] = self.station['source']
                    self.save()
            elif e['reason']=='error':
                self.failure()
        elif tag=='property-change':
            name,value = e['name'],e.get('data')
            if name=='fullscreen' and value is False:
                self.cmd('set_property','fullscreen',True)
            if not self.loaded or value is None:
                return
            if name=='time-pos':
                if abs(value-self.time)>0.01:
                    self.last_progress = now()
                if value>self.seek_to+4:
                    self.failures = 0
                changed = int(value)!=int(self.time)
                self.time = max(0,value)
                if changed and (now()<self.info_until or self.paused):
                    self.draw()
            elif name=='duration':
                self.duration = value
                self.draw()
            elif name=='pause':
                self.paused = bool(value)
                self.last_progress = now()
                self.draw()
            elif name=='paused-for-cache' and value:
                self.say('Загрузка видео')

    def step(self):
        try:
            self.event(self.events.get(timeout=0.16))
        except queue.Empty:
            pass
        t = now()
        if self.digits and t>=self.number_until:
            self.tune_number()
        if self.deadline and t>=self.deadline:
            if self.phase in ('tune','retry'):
                self.phase,self.message,self.deadline = 'resolve','Настройка канала',t+24
                self.resolver.submit(self.serial,self.episode[0])
                self.draw()
            elif self.phase=='skip':
                self.retune(self.ch,self.index+1,automatic=True)
            elif self.phase=='wait':
                self.retune(self.ch,self.index+1)
            else:
                self.failure()
        if self.loaded and not self.paused and t-self.last_progress>32:
            self.failure()
        if (self.info_until and t>=self.info_until) or (self.msg_until and t>=self.msg_until):
            if t>=self.info_until:
                self.info_until = 0
            if t>=self.msg_until:
                self.msg_until = 0
            self.draw()
        if self.loaded and t-self.last_save>15:
            self.save()

    def close(self):
        self.save()
        self.cmd('quit')
        self.socket.close()
        try:
            self.player.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.player.terminate()
            self.player.wait(timeout=5)


def main():
    import fcntl
    state = Path(os.environ.get('XDG_STATE_HOME', Path.home()/'.local/state'))/'efir'
    state.mkdir(parents=True,exist_ok=True)
    with (state/'instance.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        folder = Path.home()/'Видео'/'Эфир'
        tv = TV(channels(folder),state/'bookmarks.json')
        try:
            while tv.running:
                tv.step()
        finally:
            tv.close()


if __name__ == '__main__':
    main()
