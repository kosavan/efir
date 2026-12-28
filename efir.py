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
from broadcast import Broadcast, KEYS, NAMES, INTERVALS
from tuning import Tuner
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
        self.air = Broadcast(library, self.data)
        self.transition = self.data.get('transitions', True)
        self.menu = None
        self.menu_tempo = self.air.tempo
        self.buffering = self.start_random = self.waiting_frame = False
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
                '--title=Эфир', '--x11-name=efir', '--fullscreen=yes', '--no-border', '--keepaspect=yes', '--panscan=1',
                '--no-keepaspect-window', '--cursor-autohide=500', '--stop-screensaver=yes',
                '--vo=gpu,xv,x11', '--gpu-api=opengl', '--hwdec=no', '--vd-lavc-threads=2',
                '--interpolation=no', '--scale=bilinear', '--cscale=bilinear', '--dscale=bilinear',
                '--volume='+str(self.volume), '--volume-max=100', '--no-resume-playback',
                '--no-save-position-on-quit', '--sub-auto=no', '--audio-file-auto=no',
                '--network-timeout=9', '--cache-secs=14', '--demuxer-max-bytes=24MiB',
                '--demuxer-max-back-bytes=5MiB', '--no-terminal', *extra]
        self.player = subprocess.Popen(args, pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.tuner = Tuner(self.cmd)
        child.close()
        self.running = True
        threading.Thread(target=self.read, daemon=True).start()
        for i,k in enumerate(['time-pos','duration','pause','fullscreen','paused-for-cache','osd-dimensions']):
            self.cmd('observe_property',i+1,k)
        if self.air.ordered:
            self.retune(self.ch)
        else:
            self.retune(self.air.channel())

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
        if self.loaded and self.air.ordered:
            self.history[self.station['source']] = {'code':bookmark_id(self.episode[0]), 'second':int(self.time)}
            self.data['last'] = self.station['source']

    def save(self):
        self.remember()
        self.data.update(crt=self.effect,volume=self.volume,mode=self.air.mode,
                         interval=self.air.tempo,transitions=self.transition)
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
        if not self.air.ordered:
            return self.air.hint(self.duration-self.time if self.duration else None)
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
        playing = self.phase == 'play' and not self.waiting_frame
        self.layer(1,screen.crt() if playing and self.effect else '')
        self.layer(2,screen.bug(self.ch+1, self.group(self.ch)=='Мультсериалы') if playing and not self.digits else '')
        info = playing and not self.show_guide and self.menu is None and (now()<self.info_until or self.paused)
        self.layer(3, screen.lower(self.station['name'], self.label(), classify(self.episode[0]),
                                   self.time, self.duration, self.paused, self.following(), self.air.title) if info else '')
        self.layer(4, '' if playing or self.tuner.active else screen.card(
            self.ch+1,self.station['name'],self.label(),self.message))
        self.layer(5,screen.toast(self.toast_msg) if now()<self.msg_until and not self.show_guide and self.menu is None else '')
        if self.show_guide:
            rows = []
            group = self.group(self.guide)
            for i in self.groups[group]:
                c = self.channels[i]
                if i == self.ch:
                    ep, pos = self.label(), self.time
                elif not self.air.ordered:
                    ep, pos = 'Случайная серия', 0
                else:
                    k, pos = self.bookmark(i)
                    ep = c['items'][k][1] or f'Выпуск {k+1}'
                rows.append((i,c['name'],ep,pos))
            self.layer(6,screen.guide(rows,self.guide,self.ch,list(self.groups),group))
        else:
            self.layer(6,'')
        self.layer(7,screen.number(self.digits) if self.digits else '')
        low, high = INTERVALS[self.menu_tempo]
        self.layer(8,screen.modes(NAMES, self.menu, KEYS.index(self.air.mode),
                                  f'{low}–{high} мин', self.transition) if self.menu is not None else '')

    @property
    def show_guide(self):
        return self.guide is not None

    def say(self,msg):
        self.toast_msg = msg
        self.msg_until = now()+1.9
        self.draw()

    def retune(self, ch, idx=None, second=0, automatic=False, changing=False):
        outgoing = self.loaded and not self.waiting_frame and self.transition
        if self.loaded and self.ch != ch % len(self.channels):
            self.previous = (self.ch,self.index,int(self.time))
        if not changing:
            self.remember()
        self.serial += 1
        self.entry = None
        if not automatic:
            self.failures = 0
        self.ch = ch % len(self.channels)
        self.air.reset_timer()
        self.start_random = idx is None and self.air.timed
        if idx is None:
            if self.air.ordered:
                idx, second = self.bookmark(self.ch)
            else:
                idx = self.air.episode(self.ch)
        self.index = idx % len(self.station['items'])
        self.loaded = self.paused = self.buffering = self.waiting_frame = False
        self.time = self.seek_to = second
        self.duration = self.info_until = self.msg_until = 0
        self.detail = ''
        self.phase = 'tune'
        self.message = 'Настройка канала'
        self.deadline = now()+0.14
        if outgoing:
            self.cmd('set_property','pause',True)
            self.tuner.start(now())
        else:
            self.tuner.stop()
        if not self.tuner.active:
            self.cmd('stop')
            self.cmd('set_property','pause',False)
        self.draw()
        self.cmd('set_property','fullscreen',True)
        self.cmd('set_property','panscan',1 if self.fill else 0)

    def failure(self):
        self.remember()
        self.tuner.stop()
        self.waiting_frame = False
        self.loaded = False
        self.entry = None
        self.serial += 1
        self.failures += 1
        self.cmd('stop')
        if self.failures == 1:
            self.seek_to = int(self.time)
            self.phase,self.message,self.deadline = 'retry','Сигнал пропал. Подключаемся снова',now()+1.7
        elif self.failures < 4 and (not self.air.ordered or len(self.station['items']) > 1):
            self.phase,self.message,self.deadline = 'skip','Серия недоступна. Переключаем',now()+2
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

    def apply_mode(self):
        chosen = KEYS[self.menu]
        self.menu = None
        self.save()
        if chosen == self.air.mode:
            if self.air.tempo != self.menu_tempo:
                self.air.tempo = self.menu_tempo
                self.air.reset_timer()
            self.info_until = now()+4
            self.draw()
        else:
            self.air.select(chosen, self.menu_tempo)
            if self.air.ordered:
                target = next((i for i,c in enumerate(self.channels)
                               if c['source']==self.data.get('last')),self.ch)
            else:
                target = self.air.channel(self.ch)
            self.retune(target, changing=True)
            self.previous = None
        self.save()

    def advance(self, failed=False):
        if not self.air.ordered:
            self.retune(self.air.channel(self.ch),automatic=failed)
        else:
            self.retune(self.ch,self.index+1,automatic=failed)
            if not failed:
                self.history[self.station['source']] = {'code':bookmark_id(self.episode[0]), 'second':0}
                self.data['last'] = self.station['source']
                self.save()

    def mode_key(self,k):
        if k in ('modes','escape','back','guide'):
            self.menu = None
            if k=='guide':
                self.guide = self.ch
        elif k in ('up','down'):
            self.menu = (self.menu+(1 if k=='down' else -1))%len(KEYS)
        elif k in ('prev','next') and self.menu<3:
            self.menu_tempo = (self.menu_tempo+(1 if k=='next' else -1))%len(INTERVALS)
        elif k=='enter':
            self.apply_mode()
            return
        self.draw()

    def key(self, k):
        if k == 'quit':
            self.running = False
            return
        if k == 'transitions':
            self.transition = not self.transition
            if not self.transition:
                self.tuner.stop()
            self.save()
            self.say('Помехи включены' if self.transition else 'Помехи выключены')
            return
        if self.menu is not None and k not in ('louder','quieter','mute','pause'):
            self.mode_key(k)
            return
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
        if k == 'escape' and not self.show_guide:
            self.running = False
            return
        if k == 'modes':
            self.air.anchor = None
            self.guide = None
            self.menu = KEYS.index(self.air.mode)
            self.menu_tempo = self.air.tempo
            self.draw()
        elif k in ('guide','escape'):
            self.air.anchor = None
            self.guide = None if self.show_guide else self.ch
            self.draw()
        elif k == 'back':
            if self.show_guide:
                self.guide = None
                self.draw()
            elif self.previous is not None:
                self.retune(*self.previous)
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
        elif k == 'hold' and self.air.timed:
            self.air.held = not self.air.held
            self.air.anchor = None
            self.info_until = now()+4
            self.draw()
        elif k in ('pause','enter'):
            if self.phase in ('retry','skip','wait'):
                self.retune(self.ch,self.index,self.seek_to)
            elif self.loaded:
                self.cmd('cycle','pause')
        elif k in ('forward','backward') and self.loaded:
            self.air.anchor = None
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
            if self.start_random and e.get('duration'):
                self.time = self.seek_to = self.air.offset(e['duration'])
                self.start_random = False
            if self.seek_to > 2:
                opts['start'] = str(int(self.seek_to))
            self.phase,self.deadline = 'loading',now()+21
            self.cmd('loadfile', e['url'],'replace',-1,opts,req=self.serial)
            self.cmd('set_property','pause',False)
        elif not tag and e.get('request_id')==self.serial and e.get('error')!='success':
            self.failure()
        elif tag == 'start-file' and self.phase=='loading':
            self.entry = e.get('playlist_entry_id')
        elif tag=='file-loaded' and self.phase=='loading' and self.entry is not None:
            self.phase = 'play'
            self.loaded = True
            self.waiting_frame = True
            self.air.last[self.ch] = self.index
            self.air.anchor = None
            self.deadline = 0
            self.last_progress = now()
            self.draw()
        elif tag=='playback-restart' and self.loaded and self.waiting_frame:
            self.waiting_frame = False
            self.info_until = now()+4
            if self.transition:
                self.tuner.start(now(),entering=True)
            self.draw()
        elif tag=='end-file' and self.entry is not None and e.get('playlist_entry_id')==self.entry:
            if e['reason']=='eof' and self.loaded:
                if self.duration and self.time+12 < self.duration:
                    self.failure()
                else:
                    # Backspace should replay a completed episode from the start.
                    self.time = 0
                    self.advance()
            elif e['reason']=='error':
                self.failure()
        elif tag=='property-change':
            name,value = e['name'],e.get('data')
            if name=='osd-dimensions' and value:
                self.tuner.resize(value['w'],value['h'])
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
                blocked = (self.paused or self.buffering or self.waiting_frame or
                           self.menu is not None or self.show_guide or bool(self.digits))
                if self.air.tick(self.time, blocked):
                    self.advance()
                    return
                if changed and (now()<self.info_until or self.paused):
                    self.draw()
            elif name=='duration':
                self.duration = value
                if self.start_random and value>0:
                    self.start_random = False
                    self.seek_to = self.air.offset(value)
                    if self.seek_to:
                        self.cmd('seek',self.seek_to,'absolute')
                        self.air.anchor = None
                self.draw()
            elif name=='pause':
                self.air.anchor = None
                self.paused = bool(value)
                self.last_progress = now()
                self.draw()
            elif name=='paused-for-cache':
                self.air.anchor = None
                self.buffering = bool(value)
                if value:
                    self.say('Загрузка видео')

    def step(self):
        try:
            self.event(self.events.get(timeout=0.018 if self.tuner.active else 0.16))
        except queue.Empty:
            pass
        t = now()
        if self.tuner.active:
            self.tuner.tick(t)
            if not self.tuner.active:
                self.draw()
        if self.digits and t>=self.number_until:
            self.tune_number()
        if self.deadline and t>=self.deadline:
            if self.phase in ('tune','retry'):
                self.phase,self.message,self.deadline = 'resolve','Настройка канала',t+24
                self.resolver.submit(self.serial,self.episode[0])
                self.draw()
            elif self.phase=='skip':
                self.advance(failed=True)
            elif self.phase=='wait':
                self.failures = 0
                self.advance(failed=True)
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
        self.tuner.stop()
        self.cmd('quit')
        self.socket.close()
        try:
            self.player.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.player.terminate()
            self.player.wait(timeout=5)
        finally:
            self.tuner.close()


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
