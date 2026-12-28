"""Channel rotation and elapsed playback time, independent of the mpv clock."""
import math
import random

KEYS = ('mix', 'sitcoms', 'cartoons', 'whole', 'ordered')
NAMES = ('По всем каналам', 'Только ситкомы', 'Только мультики', 'Целые серии', 'По порядку')
SHORT = ('Все каналы', 'Ситкомы', 'Мультики', 'Целые серии', '')
INTERVALS = ((1, 2), (3, 5), (7, 10))


class Broadcast:
    def __init__(self, library, data):
        self.library = library
        self.mode = data.get('mode', 'mix')
        if self.mode not in KEYS:
            self.mode = 'mix'
        tempo = data.get('interval', 1)
        self.tempo = tempo if type(tempo) is int and 0 <= tempo < len(INTERVALS) else 1
        self.deck = []
        self.last = {}
        self.remaining = 0
        self.anchor = None
        self.held = False

    @property
    def timed(self):
        return self.mode in KEYS[:3]

    @property
    def ordered(self):
        return self.mode == 'ordered'

    @property
    def title(self):
        return SHORT[KEYS.index(self.mode)]

    def select(self, mode, tempo):
        self.mode, self.tempo = mode, tempo
        self.deck.clear()
        self.reset_timer()

    def candidates(self):
        # Personal folders never come on unexpectedly in the background.
        group = {'sitcoms': 'Ситкомы', 'cartoons': 'Мультсериалы'}.get(self.mode)
        available = [i for i,c in enumerate(self.library) if c.get('group') in ('Ситкомы','Мультсериалы')]
        return [i for i in available if not group or self.library[i]['group']==group] or available or [0]

    def channel(self, avoid=None):
        if not self.deck:
            self.deck = self.candidates()
            random.shuffle(self.deck)
        if self.deck[-1] == avoid:
            if len(self.deck)>1:
                self.deck[-1], self.deck[0] = self.deck[0], self.deck[-1]
            elif len(self.candidates())>1:
                # The last card was just picked manually.
                self.deck.clear()
                return self.channel(avoid)
        return self.deck.pop()

    def episode(self, ch):
        size = len(self.library[ch]['items'])
        previous = self.last.get(ch)
        if size > 1 and previous is not None:
            i = random.randrange(size-1)
            return i + (i >= previous)
        return random.randrange(size)

    def reset_timer(self):
        self.anchor = None
        self.held = False
        if self.timed:
            low, high = INTERVALS[self.tempo]
            self.remaining = random.randint(low*60, high*60)
        else:
            self.remaining = 0

    def offset(self, duration):
        """Leave space for the fragment and credits. Short features may end first."""
        if not self.timed or not duration or not math.isfinite(duration) or duration < 40:
            return 0
        head = max(4, min(70, int(duration*.08)))
        tail = min(45, int(duration*.07))
        end = min(int(duration*.80), int(duration-tail-self.remaining))
        if end < head:
            end = max(head, int(duration*.22))
        return random.randint(head, end)

    def tick(self, position, blocked):
        # Seeking, network stalls, paused video and menu use cost no airtime.
        earlier = self.anchor
        self.anchor = None if blocked else position
        if self.held or not self.timed or earlier is None or blocked:
            return False
        delta = position-earlier
        if 0 < delta <= 2:
            self.remaining = max(0, self.remaining-delta)
        return self.remaining <= 0

    def hint(self, until_end=None):
        if self.held:
            return 'До конца серии'
        if not self.timed:
            return 'Целиком'
        left = self.remaining if until_end is None else min(self.remaining, max(0, until_end))
        minutes, seconds = divmod(math.ceil(left), 60)
        return f'Смена через {minutes:02}:{seconds:02}'
