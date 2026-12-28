"""Offline checks for navigation, bookmarks, stream errors and the catalogue."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import efir
import catalogue
from sources import channels


class PlayerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root/'bookmark.json'
        self.lib = channels(self.root)
        for obj in ('subprocess.Popen', 'threading.Thread', 'Resolver'):
            p = patch('efir.'+obj)
            p.start()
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


if __name__ == '__main__':
    unittest.main()
