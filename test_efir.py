"""Offline checks for navigation, bookmarks, stream errors and the catalogue."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import efir
import catalogue
from broadcast import Broadcast, KEYS
from sources import channels
from tuning import Tuner, FRAME_BYTES, LOCK, LOSS


class PlayerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root/'bookmark.json'
        self.lib = channels(self.root)
        self.state.write_text('{"mode":"ordered","transitions":false}')
        for obj in ('subprocess.Popen', 'threading.Thread', 'Resolver','Tuner'):
            p = patch('efir.'+obj)
            obj_mock = p.start()
            if obj == 'Tuner':
                obj_mock.return_value.active = False
            self.addCleanup(p.stop)
        s = patch('efir.socket.socketpair')
        s.start().return_value = (unittest.mock.Mock(), unittest.mock.Mock())
        self.addCleanup(s.stop)
        self.tv = efir.TV(self.lib,self.state)

    def simulate(self,index=1,seconds=12):
        tv = self.tv
        tv.phase = 'loading'
        tv.event({'event':'start-file','playlist_entry_id':index})
        tv.event({'event':'file-loaded'})
        tv.event({'event':'playback-restart'})
        tv.event({'event':'property-change','name':'time-pos','data':seconds})
        self.assertTrue(tv.loaded)

    def test_bookmarks(self):
        t = self.tv
        self.simulate(seconds=105)
        t.key('up')
        self.simulate(2, 75)
        t.key('down')
        self.assertEqual((t.ch,t.seek_to),(0,105))
        t.save()
        u = efir.TV(self.lib,self.state)
        self.assertEqual((u.ch,u.seek_to),(1,75))
        u.key('down')
        self.assertEqual((u.ch,u.seek_to),(0,105))

    def test_wrap_and_finish(self):
        t = self.tv
        t.key('prev')
        self.assertEqual(t.index,len(t.station['items'])-1)
        self.simulate(4)
        t.event({'event':'end-file','reason':'eof','playlist_entry_id':4})
        self.assertEqual((t.index,t.seek_to),(0,0))
        self.assertEqual(t.bookmark(t.ch),(0,0))
        t.key('down')
        self.assertEqual(t.ch,len(self.lib)-1)
        t.key('up')
        self.assertEqual(t.ch,0)

    def test_ignore_old_events(self):
        t = self.tv
        self.simulate(10)
        before = t.serial
        t.key('next')
        self.simulate(11)
        t.event({'event':'end-file','reason':'eof','playlist_entry_id':10})
        t.event({'event':'unavailable','n':before})
        self.assertEqual((t.index,t.phase),(1,'play'))

    def test_skip(self):
        t = self.tv
        for expected in ('retry','skip','skip','wait'):
            t.failure()
            self.assertEqual(t.phase,expected)
        t.deadline = 1
        t.events.put({'event':'tick'})
        t.step()
        self.assertEqual((t.index,t.failures),(1,0))

    def test_guide(self):
        t = self.tv
        t.key('guide')
        t.key('down')
        self.assertEqual((t.guide,t.ch),(1,0))
        t.key('enter')
        self.assertEqual((t.guide,t.ch),(None,1))
        t.key('fit')
        self.assertFalse(t.fill)

    def test_custom(self):
        folder = self.root/'Мой сериал'
        folder.mkdir()
        for f in ('10.mp4','2.mkv','1.avi','hidden.txt'):
            (folder/f).touch()
        lib = channels(self.root)
        self.assertEqual([x[1] for x in lib[-1]['items']],['1','2','10'])
        self.assertEqual(len(lib),len(self.lib)+1)
        for c in lib[:-1]:
            self.assertTrue(c['items'])
            self.assertEqual(len(c['items']),len(set(a for a,_ in c['items'])))

    def test_programme_sections(self):
        t = self.tv
        t.key('guide')
        t.key('next')
        self.assertEqual(t.guide,15)
        t.key('up')
        self.assertEqual(t.guide,29)
        t.key('prev')
        self.assertEqual(t.guide,0)
        t.key('next')
        self.assertEqual(t.guide,29)
        t.key('enter')
        self.assertEqual(t.ch,29)
        self.assertFalse(t.show_guide)

    def test_number_entry(self):
        t = self.tv
        t.key('2')
        self.assertEqual(t.ch,0)
        t.key('5')
        self.assertEqual(t.ch,24)
        t.key('3')
        t.key('escape')
        self.assertEqual(t.ch,24)
        self.assertTrue(t.running)
        t.key('2')
        t.number_until=1
        t.events.put({})
        t.step()
        self.assertEqual(t.ch,1)
        t.key('0')
        t.key('7')
        self.assertEqual(t.ch,6)
        t.key('3')
        t.key('1')
        self.assertEqual(t.ch,6)

    def test_back_and_next(self):
        t = self.tv
        self.simulate(seconds=65)
        self.assertEqual(t.following(),'Серия 2')
        t.key('up')
        self.simulate(2,89)
        t.key('back')
        self.assertEqual((t.ch,t.seek_to),(0,65))
        self.simulate(3,68)
        t.key('back')
        self.assertEqual((t.ch,t.seek_to),(1,89))
        t.key('prev')
        self.assertIn('Сезон 1 ',t.following())

    def test_index(self):
        self.assertEqual(len(self.lib),30)
        self.assertEqual(len(set(c['source'] for c in self.lib)),30)
        self.assertEqual([len(g) for g in self.tv.groups.values()],[15,15])
        self.assertEqual([c['name'] for c in self.lib],list(catalogue.SOURCES.values()))
        ids = [row[0] for c in self.lib for row in c['items']]
        self.assertEqual(len(set(ids)),len(ids))
        for code in ids:
            self.assertRegex(code,r'^ru:[a-f0-9]{32}$')

    def test_episode_parsing(self):
        self.assertEqual(catalogue.episode('672762','Chip.n.Dale.s02e02.mkv'),(2,2,None))
        self.assertEqual(catalogue.episode('376545','9 сезон 23 , 24 серия'),(9,23,24))
        self.assertEqual(catalogue.episode('1228765','Сезон 1 серия 7'),(1,7,None))
        self.assertIsNone(catalogue.episode('607603','Спецвыпуски 2 серия'))
        self.assertIsNone(catalogue.episode('1439170','7 сезон 1 серия'))

    def test_default_and_shuffle(self):
        state = self.root/'fresh.json'
        t = efir.TV(self.lib, state)
        self.assertEqual(t.air.mode,'mix')
        self.assertTrue(t.start_random)
        self.assertTrue(180 <= t.air.remaining <= 300)
        self.assertTrue(t.transition)
        seen = [t.ch]
        for _ in range(29):
            t.advance()
            seen.append(t.ch)
        self.assertEqual(len(set(seen)),30)
        t.advance()
        self.assertNotEqual(t.ch,seen[-1])

    def test_manual_protection(self):
        t = self.tv
        self.simulate(seconds=105)
        t.key('modes')
        t.key('down')
        t.key('prev')
        t.key('enter')
        self.assertEqual(t.air.mode,'mix')
        self.assertEqual(t.air.tempo,0)
        self.simulate(2,450)
        t.save()
        self.assertEqual(t.bookmark(0),(0,105))
        self.assertEqual(len(t.history),1)
        self.assertEqual(json.loads(self.state.read_text())['mode'],'mix')
        t.key('modes')
        t.key('up')
        t.key('enter')
        self.assertEqual((t.ch,t.index,t.seek_to),(0,0,105))
        self.assertTrue(t.air.ordered)

    def test_timing(self):
        t = self.tv
        t.air.select('cartoons',1)
        t.advance()
        self.simulate(1,100)
        t.air.remaining = 1.5
        def prop(name,value):
            t.event({'event':'property-change','name':name,'data':value})
        prop('time-pos',100.5)
        self.assertEqual(t.air.remaining,1)
        for name in ('pause','paused-for-cache'):
            prop(name,True)
            prop('time-pos',101)
            prop(name,False)
            prop('time-pos',102)
        prop('time-pos',500)
        for k in ('modes','guide'):
            t.key(k)
            prop('time-pos',501)
            t.key('escape')
            prop('time-pos',502)
        t.key('hold')
        prop('time-pos',503)
        self.assertEqual(t.air.remaining,1)
        self.assertEqual(t.following(),'До конца серии')
        ch = t.ch
        t.key('hold')
        prop('time-pos',504)
        prop('time-pos',505)
        self.assertNotEqual(t.ch,ch)
        self.assertGreaterEqual(t.ch,15)
        self.assertFalse(t.loaded)

    def test_random_start_and_restart(self):
        t = self.tv
        t.air.select('sitcoms',1)
        t.advance()
        def resolve():
            t.phase='resolve'
            t.cmd = unittest.mock.Mock()
            t.event(dict(event='resolved',n=t.serial,title='',options={},duration=1400,url='test'))
            return t.cmd.call_args_list[0].args[-1]
        offset = int(resolve()['start'])
        self.assertGreaterEqual(offset,70)
        self.assertLessEqual(offset,1400-t.air.remaining-45)
        t.failure()
        self.assertEqual(int(resolve()['start']),offset)
        t.key('restart')
        self.assertNotIn('start',resolve())
        self.assertEqual(t.seek_to,0)

    def test_whole_episodes_and_categories(self):
        extra = dict(name='private',source='local:home',items=[['/private','']])
        a = Broadcast(self.lib+[extra],{})
        for mode,expected in [('sitcoms',range(15)),('cartoons',range(15,30)),('mix',range(30))]:
            a.select(mode,1)
            self.assertEqual({a.channel() for _ in expected},set(expected))
        t = self.tv
        t.air.select('whole',1)
        t.advance()
        self.assertFalse(t.start_random)
        self.simulate()
        ch=t.ch
        self.assertFalse(t.air.tick(13,False))
        t.event({'event':'end-file','reason':'eof','playlist_entry_id':1})
        self.assertNotEqual(t.ch,ch)
        self.assertEqual(t.seek_to,0)
        self.assertFalse(t.history)

    def test_back_after_eof_and_short_countdown(self):
        t = self.tv
        t.air.select('mix',1)
        t.advance()
        self.simulate(seconds=80)
        previous = (t.ch,t.index)
        t.event({'event':'property-change','name':'duration','data':92})
        self.assertEqual(t.following(),'Смена через 00:12')
        t.key('hold')
        t.event({'event':'property-change','name':'time-pos','data':92})
        t.event({'event':'end-file','reason':'eof','playlist_entry_id':1})
        self.assertNotEqual(t.ch,previous[0])
        self.simulate(2)
        t.key('back')
        self.assertEqual((t.ch,t.index),previous)
        self.assertEqual(t.seek_to,0)

    def test_menu_cancel_and_transition(self):
        t = self.tv
        t.key('modes')
        t.key('down')
        t.key('next')
        t.key('transitions')
        t.key('escape')
        self.assertTrue(t.running)
        self.assertTrue(t.air.ordered)
        self.assertEqual(t.air.tempo,1)
        self.assertTrue(t.transition)
        self.assertTrue(json.loads(self.state.read_text())['transitions'])
        self.simulate()
        t.key('up')
        self.assertEqual(t.tuner.start.call_count,2)


class TunerTests(unittest.TestCase):
    def test_interrupted_transition_and_cleanup(self):
        calls = []
        tuner = Tuner(lambda *args: calls.append(args))
        self.addCleanup(tuner.close)
        tuner.resize(1440,900)
        tuner.start(0)
        path = Path(calls[0][4])
        self.assertEqual(path.stat().st_size,FRAME_BYTES*(len(LOSS)+len(LOCK)))
        self.assertEqual(calls[0][-2:],(1440,900))
        tuner.tick(.15)
        self.assertGreater(calls[-1][5],0)
        tuner.start(.16,entering=True)
        self.assertEqual(calls[-1][5],len(LOSS)*FRAME_BYTES)
        tuner.tick(.35)
        self.assertFalse(tuner.active)
        self.assertEqual(calls[-1][0],'overlay-remove')
        tuner.close()
        self.assertFalse(path.exists())

    def test_no_temporary_storage(self):
        with patch('tuning.tempfile.TemporaryDirectory',side_effect=OSError):
            tuner = Tuner(self.fail)
            tuner.start(0)
            self.assertFalse(tuner.active)
            tuner.close()


if __name__ == '__main__':
    unittest.main()
