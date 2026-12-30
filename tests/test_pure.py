"""Tests for the parts with no game imports. Run with Python 3.7 (the game's) and any newer Python:
    python -m unittest discover -s tests
"""
import json
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from sim_mind import acting, catalog_index, logbook, memory, mind_plan, protocol, settings  # noqa: E402


class Acting(unittest.TestCase):

    def test_no_romance_for_young_or_family(self):
        self.assertIn('kiss', acting.allowed_actions('ADULT', 'YOUNGADULT'))
        for pair in (('TEEN', 'ADULT'), ('ADULT', 'CHILD'), ('TEEN', 'TEEN')):
            allowed = acting.allowed_actions(*pair)
            self.assertFalse(acting.ROMANTIC & set(allowed), pair)
        self.assertNotIn('flirt', acting.allowed_actions('ADULT', 'ADULT', same_household_family=True))

    def test_pick(self):
        allowed = acting.allowed_actions('TEEN', 'ADULT')
        self.assertEqual(acting.pick('kiss', allowed), 'talk')
        self.assertIsNone(acting.pick('none', allowed))
        self.assertEqual(acting.pick('hug', allowed), 'hug')

    def test_every_action_has_ids_and_menu_ids_are_unique(self):
        for action in acting.ACTIONS:
            if action != 'none':
                self.assertTrue(acting.ids_for(action), action)
        ids = [acting.entry_id(k) for k in acting.MENU]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue(all(i >> 63 for i in ids))


class Protocol(unittest.TestCase):

    def test_chat_reply_is_checked(self):
        allowed = acting.allowed_actions('TEEN', 'ADULT')
        self.assertEqual(protocol.clean_chat({'say': ' Hi   there ', 'action': 'hug'}, allowed), ('Hi there', 'hug', None))
        self.assertEqual(protocol.clean_chat({'say': 'x', 'action': 'kiss'}, allowed)[1], 'talk')
        self.assertEqual(protocol.clean_chat({'error': 'limit reached'}, allowed)[2], 'limit reached')
        self.assertTrue(protocol.clean_chat('nonsense', allowed)[2])
        self.assertTrue(protocol.clean_chat({'say': '', 'action': 'none'}, allowed)[2])
        self.assertEqual(len(protocol.clean_chat({'say': 'a' * 5000, 'action': 'none'}, allowed)[0]), protocol.MAX_SAY)

    def test_furnish_reply_is_checked(self):
        kinds = {'sofa', 'rug'}
        items, line, error = protocol.clean_furnish({'say': 'Cozy.', 'items': [
            {'kind': 'sofa', 'x': 99, 'z': -2, 'rotation': 100},
            {'kind': 'dragon', 'x': 0, 'z': 0, 'rotation': 0},
            {'kind': 'rug', 'x': 'nan', 'z': float('nan'), 'rotation': 270}]}, kinds)
        self.assertIsNone(error)
        self.assertEqual(items[0], {'kind': 'sofa', 'x': 8.0, 'z': -2.0, 'rotation': 90})
        self.assertEqual(items[1], {'kind': 'rug', 'x': 0.0, 'z': 0.0, 'rotation': 270})
        self.assertEqual(len(items), 2)
        self.assertTrue(protocol.clean_furnish({'items': []}, kinds)[2])
        many = {'items': [{'kind': 'rug', 'x': 0, 'z': 0, 'rotation': 0}] * 50}
        self.assertEqual(len(protocol.clean_furnish(many, kinds)[0]), protocol.MAX_ITEMS)

    def test_new_sim_reply_is_checked(self):
        plan, error = protocol.clean_new_sim({'first_name': 'Mara', 'last_name': '', 'age': 'BABY',
                                              'gender': 'X', 'traits': ['Grumpy', 'Grumpy', 'Made Up', 'Loner',
                                                                        'Foodie', 'Snob'],
                                              'persona': 'A chef.'}, {'Grumpy', 'Loner', 'Foodie', 'Snob'})
        self.assertIsNone(error)
        self.assertEqual(plan['age'], 'YOUNGADULT')
        self.assertEqual(plan['gender'], 'FEMALE')
        self.assertEqual(plan['traits'], ['Grumpy', 'Loner', 'Foodie'])
        self.assertEqual(plan['last_name'], 'Mara')
        self.assertTrue(protocol.clean_new_sim({'last_name': 'X'}, set())[1])

    def test_requests_are_json(self):
        json.dumps(protocol.chat_request({'name': 'A'}, {'name': 'B'}, 'hi', '', ['a: b'] * 30, ('none',)))
        self.assertEqual(len(protocol.chat_request({}, {}, 'hi', '', ['x'] * 30, ())['memory']), 12)


class Mind(unittest.TestCase):

    def test_blocked_interactions_and_labels(self):
        self.assertFalse(mind_plan.usable('bed_WooHoo'))
        self.assertFalse(mind_plan.usable('computer_Sell_Item'))
        self.assertFalse(mind_plan.usable('debug_ResetSim'))
        self.assertTrue(mind_plan.usable('fridge_GrabSnack'))
        self.assertEqual(mind_plan.label('object_fridge_Basic', 'fridge_GrabSnack'), 'Fridge basic: grab snack')
        self.assertEqual(mind_plan.label('', 'sit'), 'Object: sit')

    def test_no_romance_for_young_or_family(self):
        self.assertIn('kiss', mind_plan.social_actions('ADULT', 'ADULT', False))
        self.assertNotIn('kiss', mind_plan.social_actions('ADULT', 'TEEN', False))
        self.assertNotIn('flirt', mind_plan.social_actions('ADULT', 'ADULT', True))
        self.assertNotIn('cry', mind_plan.social_actions('ADULT', 'ADULT', False))

    def test_needs_and_choice_checks(self):
        self.assertEqual(mind_plan.need_percent(-100), 0)
        self.assertEqual(mind_plan.need_percent(0), 50)
        self.assertEqual(mind_plan.need_percent(100), 100)
        self.assertIsNone(mind_plan.need_percent('x'))
        ok = mind_plan.clean_mind({'choice': 'o3', 'thought': ' So   hungry ', 'say': '', 'goal': 'Eat'}, {'o3'})
        self.assertEqual(ok, ('o3', 'So hungry', '', 'Eat', None))
        self.assertIn('did not offer', mind_plan.clean_mind({'choice': 'o9'}, {'o3'})[4])
        self.assertEqual(mind_plan.clean_mind({'error': 'down'}, {'o3'})[4], 'down')
        request = mind_plan.mind_request({'name': 'A'}, {'fun': 40, 'x': None}, [], [],
                                         [{'id': 'o{}'.format(i), 'what': 'w'} for i in range(500)], '', [], '', [])
        self.assertEqual(len(request['choices']), mind_plan.MAX_CHOICES)
        self.assertEqual(request['needs'], {'fun': 40})
        json.dumps(request)

    def test_memory_keeps_choices_and_goal(self):
        with tempfile.TemporaryDirectory() as folder:
            book = memory.Memory(os.path.join(folder, 'm.json'))
            for i in range(30):
                book.add_choice('7', 'chose {}'.format(i), goal='Learn guitar' if i == 3 else '')
            self.assertEqual(len(book.choices('7', 100)), memory.KEEP_CHOICES)
            self.assertEqual(book.goal('7'), 'Learn guitar')
            book.save()
            again = memory.Memory(os.path.join(folder, 'm.json'))
            self.assertEqual(again.goal('7'), 'Learn guitar')


class TalkDoes(unittest.TestCase):
    def test_clean_do_keeps_only_offered_ids_in_order(self):
        ids = {'c0', 'o1', 'y2', 'wait'}
        self.assertEqual(mind_plan.clean_do({'do': ['o1', 'c0', 'o1', 'zz', 'wait', 'y2', 'c0']}, ids),
                         ['o1', 'c0', 'y2'])
        self.assertEqual(mind_plan.clean_do({'do': 'c0'}, ids), [])
        self.assertEqual(mind_plan.clean_do(None, ids), [])
        self.assertEqual(len(mind_plan.clean_do({'do': ['c0', 'o1', 'y2']}, ids)), mind_plan.MAX_DO)

    def test_outfit_words_and_clothes_names(self):
        self.assertEqual(mind_plan.outfit_words('formal'), 'formal clothes')
        self.assertEqual(mind_plan.outfit_words('CAREER'), '')
        self.assertTrue(mind_plan.about_clothes('sim_ChangeOutfit_Everyday'))
        self.assertFalse(mind_plan.about_clothes('sim_PracticeSpeech'))

    def test_romance_words_and_menu_words(self):
        self.assertTrue(mind_plan.romantic('With Max: ask on date'))
        self.assertTrue(mind_plan.romantic('With Max: Romance_KissHand'))
        self.assertFalse(mind_plan.romantic('With Max: join activity'))
        self.assertEqual(mind_plan.label('object_bar_Venue', 'bar_MakeDrink_Picker'), 'Bar venue: make drink')
        self.assertEqual(mind_plan.words('recipe_Drink_WildBerryJuice'), 'drink wild berry juice')

    def test_chat_request_carries_choices(self):
        request = protocol.chat_request({}, {}, 'hi', '', [], ('none',),
                                        [{'id': 'c0', 'what': ' change   clothes '}] * 200)
        self.assertEqual(request['choices'][0], {'id': 'c0', 'what': 'change clothes'})
        self.assertEqual(len(request['choices']), protocol.MAX_CHOICES)


class Catalog(unittest.TestCase):

    def rows(self):
        return [
            {'id': 1, 'words': catalog_index.words('sitLivingSofa_EP01', 'Func_Sofa'), 'price': 900, 'available': True},
            {'id': 2, 'words': catalog_index.words('sofaCheap', 'Func_Sofa'), 'price': 300, 'available': True},
            {'id': 3, 'words': catalog_index.words('sofaFromPackIDoNotOwn'), 'price': 100, 'available': False},
            {'id': 4, 'words': catalog_index.words('bedDouble_GP01', 'Func_DoubleBed'), 'price': 1200, 'available': True},
            {'id': 5, 'words': catalog_index.words('lampWall', 'Func_Lamp'), 'price': 50, 'available': True},
            {'id': 6, 'words': catalog_index.words('lampFloor_Modern', 'Func_Lamp'), 'price': 80, 'available': True},
            {'id': 7, 'words': catalog_index.words('debugSofa'), 'price': 0, 'available': True},
        ]

    def test_words(self):
        self.assertEqual(catalog_index.words('Func_DoubleBed', 'BuyCatLD_TV'), {'func', 'double', 'bed', 'buy', 'cat',
                                                                                  'ld', 'tv'})

    def test_kinds_and_candidates(self):
        index = catalog_index.Index(self.rows())
        self.assertEqual(set(index.kinds()), {'sofa', 'double_bed', 'floor_lamp'})
        sofas = index.candidates('sofa', 500, False, random.Random(1))
        self.assertEqual([r['id'] for r in sofas], [2])        # affordable, owned, not debug
        self.assertEqual({r['id'] for r in index.candidates('sofa', 0, True, random.Random(1))}, {1, 2})
        self.assertEqual([r['id'] for r in index.candidates('floor_lamp', 999, False)], [6])
        self.assertEqual(index.candidates('piano', 999, False), [])
        hits, total = index.find('sofa')
        self.assertEqual(total, 4)


class Memory(unittest.TestCase):

    def test_memory_round_trip_and_damage(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'm.json')
            m = memory.Memory(path)
            m.set_persona(7, 'A shy   baker', name='Bea Bun')
            for n in range(60):
                m.add(7, 'You', 'line {}'.format(n))
            m.save()
            again = memory.Memory(path)
            self.assertEqual(again.persona(7), 'A shy baker')
            self.assertEqual(len(again.recent(7, 100)), memory.KEEP_LINES)
            self.assertEqual(again.recent(7, 1), ['You: line 59'])
            with open(path, 'w') as f:
                f.write('{broken')
            broken = memory.Memory(path)
            self.assertEqual(broken.persona(7), '')
            self.assertTrue(os.path.exists(path + '.damaged'))


class Settings(unittest.TestCase):

    def test_defaults_and_bad_values(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'sim_mind_settings.json'), 'w') as f:
                json.dump({'free_furniture': 'yes', 'keep_talking': False, 'other': 1}, f)
            values = settings.load(folder)
            self.assertEqual(values, dict(settings.DEFAULTS, keep_talking=False))
            settings.set_value('free_furniture', True)
            self.assertTrue(settings.load(folder)['free_furniture'])
            settings.set_mind(123, True)
            settings.set_mind(456, True)
            settings.set_mind(123, False)
            self.assertEqual(settings.load(folder)['mind_sims'], ['456'])
            settings.set_value('mind_every_seconds', 1)
            self.assertEqual(settings.mind_every_seconds(), 20)


class Log(unittest.TestCase):

    def test_logbook_never_raises_and_names_the_mod(self):
        written = {}
        book = logbook.Logbook(writer=lambda name, text: written.setdefault(name, []).append(text))
        book.event('talk', 'hello')
        book.event('weird kind', 'still fine')
        try:
            raise ValueError('boom')
        except ValueError:
            book.error('test')
        self.assertIn('Sim Mind', written['events.txt'][0])
        self.assertIn('ValueError', ''.join(written['problems.txt']))
        self.assertIn('SIM MIND HEALTH REPORT', book.report())


if __name__ == '__main__':
    unittest.main()
