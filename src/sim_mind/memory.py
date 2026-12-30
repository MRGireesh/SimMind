"""What each Sim remembers between talks: the personality you gave them and their last lines. No game imports.

Kept in sim_mind_memory.json next to the mod, so it lasts after the game closes. It is plain text you can read,
edit or delete. Deleting it makes every Sim forget their talks, and nothing else changes.
"""
import json
import os

KEEP_LINES = 40
KEEP_CHOICES = 20
KEEP_EVENTS = 30


class Memory(object):

    def __init__(self, path=None):
        self.path = path
        self.sims = {}
        self.loaded = False

    def load(self):
        self.loaded = True
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('sims'), dict):
                self.sims = {str(k): v for k, v in data['sims'].items() if isinstance(v, dict)}
        except (OSError, ValueError):
            # A damaged file is kept aside, never thrown away.
            try:
                os.replace(self.path, self.path + '.damaged')
            except OSError:
                pass
            self.sims = {}

    def save(self):
        if not self.path:
            return False
        try:
            temp = self.path + '.tmp'
            with open(temp, 'w', encoding='utf-8') as f:
                json.dump({'version': 1, 'sims': self.sims}, f, ensure_ascii=False, indent=1)
            os.replace(temp, self.path)
            return True
        except OSError:
            return False

    def _sim(self, sim_id):
        if not self.loaded:
            self.load()
        return self.sims.setdefault(str(sim_id), {'persona': '', 'lines': []})

    def persona(self, sim_id):
        if not self.loaded:
            self.load()
        return (self.sims.get(str(sim_id)) or {}).get('persona', '')

    def set_persona(self, sim_id, text, name=''):
        entry = self._sim(sim_id)
        entry['persona'] = ' '.join(str(text or '').split())[:1500]
        if name:
            entry['name'] = name
        self.save()

    def add(self, sim_id, who, text, name=''):
        entry = self._sim(sim_id)
        if name:
            entry['name'] = name
        line = '{}: {}'.format(who, ' '.join(str(text or '').split()))
        entry['lines'] = (entry.get('lines') or [])[-(KEEP_LINES - 1):] + [line[:400]]

    def recent(self, sim_id, count=12):
        return list((self._sim(sim_id).get('lines') or [])[-count:])

    def add_choice(self, sim_id, text, goal='', name=''):
        """What the Sim chose to do on their own, and what they are working towards."""
        entry = self._sim(sim_id)
        if name:
            entry['name'] = name
        entry['choices'] = (entry.get('choices') or [])[-(KEEP_CHOICES - 1):] + [' '.join(str(text).split())[:300]]
        if goal:
            entry['goal'] = ' '.join(str(goal).split())[:300]

    def choices(self, sim_id, count=8):
        return list((self._sim(sim_id).get('choices') or [])[-count:])

    def goal(self, sim_id):
        if not self.loaded:
            self.load()
        return (self.sims.get(str(sim_id)) or {}).get('goal', '')

    def add_event(self, sim_id, text, name=''):
        """A life event: something that changed in the game for this Sim, on screen or off it."""
        entry = self._sim(sim_id)
        if name:
            entry['name'] = name
        entry['events'] = (entry.get('events') or [])[-(KEEP_EVENTS - 1):] + [' '.join(str(text).split())[:300]]

    def events(self, sim_id, count=8):
        return list((self._sim(sim_id).get('events') or [])[-count:])

    def plan(self, household_id):
        return (self._sim('household_' + str(household_id)).get('plan') or '')

    def set_plan(self, household_id, text, name=''):
        entry = self._sim('household_' + str(household_id))
        if name:
            entry['name'] = name
        if text:
            entry['plan'] = ' '.join(str(text).split())[:400]

    def household_value(self, household_id, key, default=None):
        return self._sim('household_' + str(household_id)).get(key, default)

    def set_household_value(self, household_id, key, value):
        self._sim('household_' + str(household_id))[key] = value

    def forget(self, sim_id):
        self._sim(sim_id)
        self.sims.pop(str(sim_id), None)
        self.save()
