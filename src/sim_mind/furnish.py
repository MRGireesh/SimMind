"""Furnishing around your Sim. You say what you want ("a cozy reading corner"); Claude picks kinds of furniture
and where they go; the mod finds real catalog objects of those kinds, checks every spot with the game's own
placement test, and buys them with the household's money unless you set it to free.

Walls, floors, roofs, rooms, stairs, pools and terrain cannot be made by a script mod: the game builds those
in a part that Python cannot reach. This places furniture and objects only.
"""
import math
import random

import build_buy
import services
import sims4.math
from objects.system import create_object
from protocolbuffers import Consts_pb2
from sims4.math import Location, Transform, Vector3

from sim_mind import catalog, game, logbook, protocol, settings, ui

LAST = []                   # (object id, price paid) of the last furnishing, for undo
NUDGES = [(0, 0)] + [(round(r * math.cos(a), 2), round(r * math.sin(a), 2))
                     for r in (0.5, 1.0, 1.5, 2.0) for a in [i * math.pi / 4 for i in range(8)]]


@game.guarded
def start(sim_info):
    def done(text):
        if text:
            request(sim_info.sim_id, text)
    ui.type_text('Furnish around ' + sim_info.first_name, 'Say what you want here, for example "a cozy reading '
                 'corner" or "a small home gym". Claude picks the furniture and where it goes, around where {} '
                 'stands. {}'.format(sim_info.first_name, 'It is free.' if settings.free_furniture() else
                                    'The household pays for it.'),
                 'A cozy reading corner...', done, portrait=sim_info, button='Furnish')


@game.guarded
def request(sim_id, text):
    if not catalog.CATALOG.ready():
        ui.card('Sim Mind', 'Getting the catalog ready. The first time takes a minute or two.')
    catalog.CATALOG.when_ready(lambda index: _ask(sim_id, text, index))
    return 'Asking Claude for furniture...'


def _ask(sim_id, text, index):
    household = services.active_household()
    funds = int(household.funds.money) if household is not None else 0
    kinds = index.kinds()
    payload = protocol.furnish_request(text, kinds, funds, settings.free_furniture(),
                                       {'size_metres': 8, 'centre': 'where the Sim stands'})
    logbook.event('build', 'furnish asked: {}'.format(text[:120]))
    game.LINK.send('/furnish', payload, lambda reply, error: _answered(sim_id, index, kinds, reply, error))


def _location(x, z, rotation, surface):
    terrain_y = 0.0
    try:
        terrain_y = services.terrain_service.terrain_object().get_routing_surface_height_at(x, z, surface)
    except Exception:
        pass
    orientation = sims4.math.angle_to_yaw_quaternion(math.radians(rotation))
    return Location(Transform(Vector3(x, terrain_y, z), orientation), surface)


def _fits(def_id, location):
    try:
        result, _ = build_buy.test_location_for_object(None, def_id, location, [])
    except Exception:
        return False
    if not result:
        return False
    try:
        return bool(services.current_zone().lot.is_position_on_lot(location.transform.translation))
    except Exception:
        return True


@game.guarded
def _answered(sim_id, index, kinds, reply, error):
    items, line, problem = protocol.clean_furnish(reply, kinds) if error is None else ([], '', error)
    if problem:
        logbook.warn('build', 'no furniture: ' + problem)
        ui.card('Sim Mind', problem)
        return
    sim = game.sim(sim_id)
    household = services.active_household()
    if sim is None or household is None:
        ui.card('Sim Mind', 'Your Sim needs to be on the lot to furnish it.')
        return
    origin, surface = sim.position, sim.routing_surface
    free = settings.free_furniture()
    del LAST[:]
    placed, skipped, spent = [], [], 0
    for item in items:
        done = False
        for row in index.candidates(item['kind'], household.funds.money, free, random):
            for dx, dz in NUDGES:
                location = _location(origin.x + item['x'] + dx, origin.z + item['z'] + dz, item['rotation'],
                                     surface)
                if not _fits(row['id'], location):
                    continue
                price = 0 if free else row['price']
                if price and household.funds.money < price:
                    break
                obj = create_object(row['id'])
                if obj is None:
                    break
                try:
                    obj.location = location
                    obj.set_household_owner_id(household.id)
                    if price and not household.funds.try_remove(price, Consts_pb2.TELEMETRY_OBJECT_BUY):
                        raise RuntimeError('could not pay')
                except Exception:
                    obj.destroy(source=obj, cause='Sim Mind: placing failed')
                    logbook.error('placing ' + item['kind'])
                    break
                LAST.append((obj.id, price))
                spent += price
                placed.append(item['kind'])
                done = True
                break
            if done:
                break
        if not done:
            skipped.append(item['kind'])
    text = (line + '\n\n' if line else '') + 'Placed: {}.'.format(', '.join(k.replace('_', ' ') for k in placed)
                                                                 or 'nothing')
    if skipped:
        text += ' No room or money for: {}.'.format(', '.join(k.replace('_', ' ') for k in skipped))
    if spent:
        text += ' Paid §{}.'.format(spent)
    if placed:
        text += ' Type simmind.undo in the cheat console to take it all back.'
    logbook.check('furniture placed', bool(placed), 'placed {}, skipped {}, paid {}'.format(
        len(placed), len(skipped), spent))
    ui.card('Furnished', text)


@game.guarded
def undo():
    if not LAST:
        return 'Nothing to take back.'
    household = services.active_household()
    manager = services.object_manager()
    removed, refund = 0, 0
    for object_id, price in LAST:
        obj = manager.get(object_id)
        if obj is None:
            continue
        obj.destroy(source=obj, cause='Sim Mind: undo')
        removed += 1
        refund += price
    if refund and household is not None:
        household.funds.add(refund, Consts_pb2.TELEMETRY_OBJECT_SELL)
    del LAST[:]
    logbook.event('build', 'undo: {} objects removed, §{} back'.format(removed, refund))
    return 'Took back {} objects{}.'.format(removed, ', §{} returned'.format(refund) if refund else '')
