"""Declarative animation tracks and native skin influence decoding.

Native .ani time units are milliseconds. The installed skinning util.vs uses
integer influence parts for joint indices and fractional parts / .999 as weights.
No resource code or procedural game transformator is executed here.
"""
from __future__ import annotations

import math
from fractions import Fraction

from .asset_lua import array, parse_resource
from .asset_sources import resolve_reference


def vector(value, size, label):
    if (not isinstance(value, list) or len(value) != size or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in value)):
        raise ValueError(f'{label} requires {size} finite numbers')
    return value


def matrix(value):
    vector(value, 16, 'Animation matrix')
    if any(abs(value[i]) > 1e-7 for i in (3, 7, 11)) or abs(value[15] - 1) > 1e-7:
        raise ValueError('Animation matrix must be affine')
    return value


def normalize_track(owner, definition, files):
    if not isinstance(definition, dict):
        raise ValueError('Animation definition must be a table')
    kind = definition.get('type')
    params = definition.get('params', {})
    source = None
    if kind == 'FILE_REF':
        source = resolve_reference(owner, params['id'])
        data = parse_resource(files[source].decode('utf-8-sig'))
        times = array(data.get('times', []))
        matrices = array(data.get('transfs', []))
        if len(times) != len(matrices):
            raise ValueError('Animation timestamp/matrix counts disagree')
        values = [matrix(value) for value in matrices]
        kind = 'matrix'
    elif kind in ('KEYFRAME', 'KEYFRAME_MATRIX'):
        keys = array(params.get('keyframes', []))
        times = [key['time'] for key in keys]
        if kind == 'KEYFRAME_MATRIX':
            values = [matrix(key['transf']) for key in keys]
            kind = 'matrix'
        else:
            values = [dict(rotation=vector(key.get('rot', [0, 0, 0]), 3, 'Euler rotation'),
                           translation=vector(key.get('transl', [0, 0, 0]), 3, 'Translation'))
                      for key in keys]
            kind = 'euler'
    else:
        raise ValueError(f'Unsupported stored animation type {kind!r}; use include_animations=False for a static export')
    if (not 1 <= len(times) <= 8192 or
            any(type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in times) or
            times[0] != 0 or any(a >= b for a, b in zip(times, times[1:]))):
        raise ValueError('Animation requires 1-8192 strictly increasing timestamps starting at zero')
    forward = definition.get('forward', True)
    if type(forward) is not bool:
        raise ValueError('Animation forward must be a boolean')
    duration = times[-1]
    if not forward:
        times = [duration - t for t in reversed(times)]
        values = list(reversed(values))
    result = dict(kind=kind, times=[t / 1000 for t in times], values=values,
                  duration=duration / 1000, source=source, forward=forward)
    if kind == 'euler':
        result['origin'] = vector(params.get('origin', [0, 0, 0]), 3, 'Animation origin')
    return result


def collect_clips(owner, nodes, files, selected=None, fps=30):
    if type(fps) is not int or not 1 <= fps <= 120:
        raise ValueError('animation_fps must be an integer from 1 to 120')
    if selected is not None and (not isinstance(selected, list) or not selected or
            any(not isinstance(name, str) or not name for name in selected) or len(selected) != len(set(selected))):
        raise ValueError('animation_names must be a nonempty list of unique event names')
    for node in nodes:
        definitions = node.get('animationDefinitions', {})
        if not isinstance(definitions, dict) or any(not isinstance(event, str) or not event for event in definitions):
            raise ValueError('Node animations must be a table keyed by nonempty event names')
    available = {event for node in nodes for event in node.get('animationDefinitions', {})}
    if selected is not None and set(selected) - available:
        raise ValueError('Unknown animation events: ' + ', '.join(sorted(set(selected) - available)))
    clips = {}
    for index, node in enumerate(nodes):
        for event, definition in node.get('animationDefinitions', {}).items():
            if not isinstance(event, str) or not event:
                raise ValueError('Animation events require nonempty string names')
            if selected is not None and event not in selected:
                continue
            track = normalize_track(owner, definition, files)
            key = (node['lod'], event)
            clip = clips.setdefault(key, dict(lod=node['lod'], name=event, duration=0, tracks=[]))
            track['node'] = index
            clip['tracks'].append(track)
            clip['duration'] = max(clip['duration'], track['duration'])
    if len(clips) > 256:
        raise ValueError('Animation export exceeds 256 LOD/event clips')
    samples = sum((max(1, math.ceil(c['duration'] * fps)) + 1) * len(c['tracks']) for c in clips.values())
    if samples > 2_000_000:
        raise ValueError('Animation export exceeds two million sampled track frames')
    return [clips[key] for key in sorted(clips)]


def skin_influences(packed, joints):
    result = []
    for values in packed:
        vector(values, 4, 'Packed skin influence')
        weights = {}
        for value in values:
            if value < 0:
                raise ValueError('Negative skin influence')
            index = math.floor(value)
            weight = (value - index) / .999
            if weight <= 1e-9:
                continue
            if index >= len(joints):
                raise ValueError('Skin influence refers outside its skeleton')
            weights[joints[index]] = weights.get(joints[index], 0) + weight
        total = sum(weights.values())
        if not .995 <= total <= 1.005:
            raise ValueError('Native skin weights do not sum to .999 before normalization')
        result.append([[joint, weight / total] for joint, weight in sorted(weights.items())])
    return result


def aligned_rates(clips, lods, requested, node_counts=None):
    """Avoid Blender's integer-frame truncation of fractional clip endpoints.

    Increase the sampling rate only when an endpoint needs it. Rounded native
    timestamps (e.g. 1333.333 ms) are matched within one microsecond.
    """
    rates = {lod: requested for lod in lods}
    for clip in clips:
        if clip['duration'] == 0:
            continue
        rational = Fraction(clip['duration']).limit_denominator(1000)
        if abs(float(rational) - clip['duration']) > 1e-6:
            raise ValueError('Animation duration cannot be aligned within one microsecond')
        lod = clip['lod']
        rates[lod] = math.lcm(rates[lod], rational.denominator)
        if rates[lod] > 3000:
            raise ValueError('Animation endpoint alignment requires more than 3000 FPS; select fewer animation events')
    node_counts = node_counts or {}
    samples = sum((max(1, math.ceil(c['duration'] * rates[c['lod']])) + 1)
                  * max(len(c['tracks']), node_counts.get(c['lod'], 0)) for c in clips)
    if samples > 2_000_000:
        raise ValueError('Aligned animation export exceeds two million sampled track frames')
    return rates
