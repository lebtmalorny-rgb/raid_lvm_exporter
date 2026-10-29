"""Mode-aware local readiness; never an end-to-end network verdict."""
import copy

LACP_FLAGS = ('activity', 'timeout', 'aggregation', 'synchronization',
              'collecting', 'distributing', 'defaulted', 'expired')


def lacp_flags(value):
    if type(value) is not int or not 0 <= value <= 255:
        raise ValueError('invalid LACP bitmap')
    return {flag: bool(value & (1 << bit)) for bit, flag in enumerate(LACP_FLAGS)}


def lacp_ready(member):
    states = member.get('lacp_state', {})
    if not all(side in states for side in ('actor', 'partner')):
        return None
    return all(all(states[s].get(f) for f in ('aggregation', 'synchronization', 'collecting', 'distributing'))
               and not any(states[s].get(f) for f in ('defaulted', 'expired')) for s in states)


def evaluate_bond(bond, expected=None):
    b = copy.deepcopy(bond)
    expected = expected or {}
    b['role'] = expected.get('role', 'unassigned')
    b['maintenance'] = expected.get('maintenance', False)
    b['expected'] = expected
    b['counts'], b['policy'] = {}, {}
    members = b['members']
    b['counts']['configured'] = len(members)
    if 'members' in expected:
        b['counts']['expected'] = len(expected['members'])
        b['policy']['expected_members'] = int({m['name'] for m in members} == {m['name'] for m in expected['members']})
    if all('link_up' in m for m in members):
        b['counts']['link_up'] = sum(bool(m['link_up']) for m in members)
    mode = b.get('effective_mode', b.get('mode'))
    supported = mode in ('active-backup', '802.3ad', 'balance-slb', 'balance-tcp')
    eligible = []
    for m in members:
        ready = m.get('link_up')
        if b['backend'] == 'ovs':
            ready = False if ready is False or m.get('enabled') is False else (
                True if ready is True and m.get('enabled') is True else None)
        needs_lacp = mode == '802.3ad' or (b.get('lacp_enabled') and not b.get('fallback_active'))
        if needs_lacp:
            selected = m.get('attached') if b['backend'] == 'ovs' else m.get('selected')
            if selected is False:
                ready = False
            elif selected is None:
                ready = None
            else:
                lacp = lacp_ready(m)
                if lacp is not None:
                    m['lacp_ok'] = lacp
                ready = False if ready is False or lacp is False else (True if ready is True and lacp is True else None)
            if b['backend'] == 'ovs' and b.get('lacp_status') == 'configured':
                ready = False
        # OVS cannot forward in balance-tcp without negotiated LACP, even
        # when LACP is disabled. An observed fallback uses effective_mode
        # active-backup and therefore keeps its independent readiness path.
        if b['backend'] == 'ovs' and mode == 'balance-tcp' and b.get('lacp_status') != 'negotiated':
            ready = False
        if not supported or b.get('runtime_complete') is False:
            ready = None
        if ready is not None:
            m['eligible'] = bool(ready)
        eligible.append(ready)
    if supported and all(x is not None for x in eligible) and b.get('runtime_complete') is not False:
        count = sum(bool(x) for x in eligible)
        b['counts']['eligible'] = count
        if 'min_ready_members' in expected:
            b['policy']['min_ready'] = int(count >= expected['min_ready_members'])
        if mode == 'active-backup':
            if all('selected' in m for m in members):
                b['local_forwarding_available'] = int(any(m['selected'] and m.get('eligible') for m in members))
        elif mode == '802.3ad':
            if 'carrier' in b and 'min_links' in b:
                b['local_forwarding_available'] = int(b['carrier'] and count >= max(1, b['min_links']))
        else:
            b['local_forwarding_available'] = int(count > 0)
    for key in ('speed_bits', 'mtu'):
        if key in expected and all(key in m for m in members):
            b['policy'][key] = int(bool(members) and all(m[key] == expected[key] for m in members))
    roles = {m['name']: m.get('role', 'any') for m in expected.get('members', [])}
    constrained = [m for m in members if roles.get(m['name'], 'any') != 'any']
    if constrained and all('selected' in m for m in constrained):
        b['policy']['member_roles'] = int(all(m['selected'] == (roles[m['name']] == 'forwarding') for m in constrained))
    if 'fallback_active' in b:
        b['policy']['lacp_fallback'] = int(not b['fallback_active'] or expected.get('allow_lacp_fallback', False))
    return b
