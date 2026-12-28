"""Static libass artwork. Repaint on state changes, never per decoded frame."""
import re
import time

INK, BLACK, PAPER = "122126", "081417", "FFF1D6"
MINT, GOLD, RED, BLUE = "89D3BE", "F5BB56", "ED663F", "5488A0"
STRIPES = (MINT, GOLD, RED)


def bgr(color):
    return color[4:] + color[2:4] + color[:2]


def clean(s, length=125):
    s = re.sub(r'[{}\\\r\n]', ' ', str(s)).strip()
    return s if len(s) <= length else s[:length-1].rstrip() + '…'


def stamp(seconds):
    m, s = divmod(int(max(0, seconds)), 60)
    return f'{m:02}:{s:02}'


def path(d, color, a=0, x=0, y=0):
    return (rf'{{\an7\pos({x},{y})\bord0\shad0\1c&H{bgr(color)}&\alpha&H{a:02X}&\p1}}'
            + d + r'{\p0}')


def rect(x, y, w, h, color, a=0):
    return path(f'm 0 0 l {w} 0 {w} {h} 0 {h}', color, a, x, y)


def txt(x, y, s, size=24, color=PAPER, anchor=7, head=False, bold=False, shadow=0, gap=0):
    font = 'Unbounded' if head else 'Onest'
    return (rf'{{\an{anchor}\pos({x},{y})\fn{font}\fs{size}\b{int(bold)}\i0\bord0'
            rf'\shad{shadow}\4c&H{bgr(BLACK)}&\4a&H48&\1c&H{bgr(color)}&\1a&H00&\fsp{gap}\q2}}' + clean(s))


def logo(x, y):
    return [path('m 0 0 l 33 0 25 6 -8 6', c, 0, x-i*3, y+i*8)
            for i, c in enumerate(STRIPES)]


def bug(n, left=False):
    # Leave room for top-right watermarks on cartoons.
    x = 78 if left else 1124
    return '\n'.join(logo(x, 65) + [
        txt(x+97, 49, f'{n:02}', 53, PAPER, 9, True, True, 2, 1)
    ])


def card(n, name, episode, message):
    # A full-frame station ident masks startup and retunes between channels.
    p = [rect(0, 0, 1280, 800, INK)]
    for x in range(0, 1281, 64):
        p.append(rect(x, 0, 1, 800, MINT, 236))
    for y in range(16, 801, 64):
        p.append(rect(0, y, 1280, 1, MINT, 236))
    for x in (64, 1216):
        for y in (80, 720):
            p += [rect(x-9,y,19,1,PAPER), rect(x,y-9,1,19,PAPER)]
    p += logo(103, 70) + [txt(150, 66, 'ЭФИР', 29, PAPER, 7, True, True, gap=2),
                           txt(1176, 66, f'КАНАЛ   {n:02}', 25, MINT, 9, bold=True, gap=2)]
    colors = [PAPER, GOLD, MINT, BLUE, 'AE839C', RED, 'A84935']
    for i, c in enumerate(colors):
        p += [rect(304+i*96,223,96,98,c), rect(304+i*96,321,96,18,colors[6-i] if i%2==0 else BLACK)]
    for i in range(28):
        p.append(rect(304+i*24, 344, 12, 8, PAPER, 90))
    p += [txt(640, 406, clean(name, 37), 44 if len(name)<27 else 36, PAPER, 8, True, True),
          txt(640, 477, episode, 31, MINT, 8, bold=True),
          txt(640, 615, message, 24, GOLD, 8, bold=True, gap=1),
          txt(640, 706, '↑ ↓   Канал        ← →   Серия        Tab   Программа        P   Режимы        Esc   Выход', 27, PAPER, 8)]
    return '\n'.join(p)


def lower(name, label, site, pos, duration, paused, following, mode=''):
    label = label.replace('   /   ', ' / ')
    following = following.replace('   /   ', ' / ')
    t = [rect(64, 582, 912, 134, BLACK, 22)]
    for i, color in enumerate(STRIPES):
        t += [rect(64, 582+i*45, 8, 45, color)]
    t += [txt(97, 602, clean(name, 32), 35 if len(name)<25 else 30, PAPER, 7, True, True),
          txt(946, 610, 'ПАУЗА' if paused else site, 20, GOLD, 9, bold=True, gap=1),
          txt(98, 660, clean(label, 24), 25, MINT, bold=True),
          rect(376,663,1,21,'53655F'),
          txt(398, 662, mode or 'ДАЛЕЕ', 21 if mode else 20, GOLD, bold=True, gap=0 if mode else 1),
          txt(545 if mode else 480, 661, clean(following, 24), 23, PAPER),
          txt(946, 660, stamp(pos) + ('   /   '+stamp(duration) if duration else ''), 23, PAPER, 9)]
    t += [rect(64, 716, 912, 4, '50605E'), rect(64, 716, max(4, int(912*min(pos/max(duration,1),1))), 4, GOLD)]
    return '\n'.join(t)


def guide(rows, selected, tuned, groups, current):
    p = [rect(0,0,1280,800,BLACK,146), rect(0,0,680,800,INK,4)]
    p += logo(62, 52) + [txt(112, 44, 'ЭФИР', 33, PAPER, 7, True, True, gap=2),
                           txt(620, 47, time.strftime('%H:%M'), 27, MINT, 9, bold=True)]
    p += [rect(55, 152, 565, 2, '35464C')]
    for j,group in enumerate(groups):
        x = (56,213,438)[j]
        active = current == group
        p += [txt(x,109,group,27,GOLD if active else 'BCBAB1',bold=True)]
        if active:
            p += [rect(x,151,(101,163,58)[j],4,GOLD)]
    pos = next(i for i,row in enumerate(rows) if row[0]==selected)
    start = min(max(0, pos-2), max(0, len(rows)-5))
    if len(rows)>5:
        h = round(440*5/len(rows))
        p += [rect(642,177,3,440,'33464C'),rect(642,177+round((440-h)*start/(len(rows)-5)),3,h,MINT)]
    for j, (i,name,ep,second) in enumerate(rows[start:start+5]):
        y = 172+j*91
        chosen = selected == i
        if chosen:
            p += [rect(44, y, 581, 87, PAPER), rect(44, y, 7, 87, RED)]
        else:
            p += [rect(58, y+88, 558, 1, '38484C')]
        p += [txt(70, y+24, f'{i+1:02}', 35, INK if chosen else MINT, 7, True, True),
              txt(151, y+10, clean(name, 31), 29 if len(name)<27 else 25, INK if chosen else PAPER, bold=True),
              txt(151, y+49, clean(ep, 32), 23, '405A5D' if chosen else MINT)]
        if tuned == i:
            for a,h in enumerate([8,20,14,24]):
                p += [rect(572+6*a, y+53-h, 4, h, RED if chosen else GOLD)]
        elif second >= 5:
            p += [txt(596,y+47,stamp(second),21,'405A5D' if chosen else MINT,9,bold=True)]
    p += [txt(58, 658, '← →  Раздел       ↑ ↓  Канал       Enter  Смотреть', 25, PAPER, bold=True),
          txt(58, 706, '0–9  Номер     P  Режимы     V  Кинескоп     Z  Масштаб     Tab  Назад', 22, MINT)]
    return '\n'.join(p)


def modes(names, selected, active, interval, transitions):
    # The paper band is the cursor. The on-air marker stays put until Enter.
    icons = (
        'm 1 5 l 9 5 24 24 28 24 28 19 36 26 28 33 28 28 22 28 7 9 1 9 '
        'm 1 24 l 7 24 12 18 15 21 9 28 1 28 '
        'm 18 12 l 23 5 28 5 28 0 36 7 28 14 28 9 25 9 21 15',
        'm 0 3 l 25 3 25 19 12 19 5 25 5 19 0 19 '
        'm 28 11 l 35 11 35 27 30 27 30 33 23 27 14 27 14 22 28 22',
        'm 18 0 l 23 12 36 13 26 22 29 35 18 28 7 35 10 22 0 13 13 12',
        'm 4 2 l 26 17 4 32 m 29 3 l 34 3 34 31 29 31',
        'm 6 1 l 30 1 30 33 18 24 6 33',
    )
    timed = selected < 3
    if timed:
        detail = 'Случайная серия со случайного места'
        switch = f'←     {interval}     →'
    elif selected == 3:
        detail, switch = 'Случайные серии от начала до конца', 'После серии'
    else:
        detail, switch = 'Продолжить с закладки, дальше по порядку', 'Вручную'
    p = [rect(0,0,1280,800,BLACK,146), rect(0,0,680,800,INK,4)]
    p += logo(62, 52) + [txt(112, 44, 'ЭФИР', 33, PAPER, 7, True, True, gap=2),
                         txt(620, 51, 'РЕЖИМ ПРОСМОТРА', 22, GOLD, 9, bold=True, gap=2)]
    for i, name in enumerate(names):
        y = 114 + 72*i
        chosen = i == selected
        if chosen:
            p += [rect(44,y,581,69,PAPER), rect(44,y,7,69,RED)]
        else:
            p += [rect(58,y+70,558,1,'38484C')]
        p += [path(icons[i], INK if chosen else MINT, 0, 76, y+17),
              txt(140,y+16,name,31,INK if chosen else PAPER,bold=True)]
        if active == i:
            p += [txt(598,y+22,'В ЭФИРЕ',19,'82401D' if chosen else GOLD,9,bold=True,gap=1)]
    p += [txt(58,494,detail,25,PAPER),
          txt(58,550,'Смена канала',26,MINT,bold=True),
          txt(617,550,switch,26,GOLD if timed else PAPER,9,bold=True),
          txt(58,602,'T   Помехи при переключении',25,MINT,bold=True),
          txt(617,602,'Вкл' if transitions else 'Выкл',25,PAPER,9,bold=True),
          rect(58,658,558,1,'38484C'),
          txt(58,698,'↑ ↓   Выбрать       Enter   Применить       Esc   Назад',25,PAPER,bold=True)]
    return '\n'.join(p)


def number(digits):
    return '\n'.join([rect(1016, 48, 202, 82, BLACK, 8),rect(1016,48,6,82,GOLD),
                      txt(1044,71,'КАНАЛ',20,MINT,bold=True),
                      txt(1190,61,digits+'_',42,PAPER,9,True,True)])


def toast(text):
    return '\n'.join([rect(64, 69, 356, 55, BLACK, 15), rect(64, 69, 6, 55, GOLD),
                      txt(89, 82, text, 24, PAPER, bold=True)])


def crt():
    # One cached libass drawing. No shaders, copying of video frames or animation.
    lines = ' '.join(f'm 0 {y} l 1280 {y} 1280 {y+1} 0 {y+1}' for y in range(0,800,4))
    return path(lines, '160F08', 225)
