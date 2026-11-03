"""Blender-only skeleton construction and independent event/action baking."""
import bisect
import math

import bpy
from mathutils import Euler, Matrix, Vector


def from_flat(value):
    return Matrix([value[i::4] for i in range(4)])


def create_rig(data, lod):
    indices = [i for i, row in enumerate(data['nodes']) if row['lod'] == lod]
    armature = bpy.data.armatures.new(f'tf3_skeleton_lod_{lod}')
    rig = bpy.data.objects.new(armature.name, armature)
    bpy.context.collection.objects.link(rig)
    bpy.ops.object.select_all(action='DESELECT')
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    native_world, names = {}, {}
    for i in indices:
        row = data['nodes'][i]
        parent = row['parent']
        world = (native_world[parent] if parent is not None else Matrix.Identity(4)) @ from_flat(row['matrix'])
        if abs(world.determinant()) < 1e-10:
            raise ValueError('Animated/skinned model has a singular bind transform: ' + row['name'])
        native_world[i] = world
        bone = armature.edit_bones.new(row['name'])
        names[i] = bone.name  # Blender may truncate a long name or disambiguate it.
        bone.head = world.translation
        bone.tail = bone.head + Vector((0, .1, 0))
        bone.matrix = world
        bone.length = .1
        if parent is not None:
            bone.parent = armature.edit_bones[names[parent]]
        bone.use_connect = False
    bpy.ops.object.mode_set(mode='OBJECT')
    bind = {i: armature.bones[names[i]].matrix_local.copy() for i in indices}
    for i in indices:
        armature.bones[names[i]]['tf3_node_index'] = i
        rig.pose.bones[names[i]].rotation_mode = 'QUATERNION'
    return dict(object=rig, indices=indices, names=names, nativeWorld=native_world, bind=bind)


def bind_mesh(part, primitive, row_index, row, rig):
    """Native skin geometry is expressed in the skin root's *parent* bind space."""
    part.parent = rig['object']
    if row['skinned']:
        parent = row['parent']
        part.matrix_local = rig['nativeWorld'][parent] if parent is not None else Matrix.Identity(4)
        influences = primitive['influences']
    else:
        part.matrix_local = rig['nativeWorld'][row_index]
        influences = [[[row_index, 1.0]] for _ in primitive['attributes']['position']]
    groups = {}
    for vertex, values in enumerate(influences):
        for joint, weight in values:
            if joint not in groups:
                groups[joint] = part.vertex_groups.new(name=rig['names'][joint])
            groups[joint].add([vertex], weight, 'REPLACE')
    modifier = part.modifiers.new('TF3 skin', 'ARMATURE')
    modifier.object = rig['object']
    modifier.use_deform_preserve_volume = False


def prepared_track(track):
    result = dict(track)
    if track['kind'] == 'matrix':
        result['components'] = [from_flat(value).decompose() for value in track['values']]
    return result


def sample_track(track, time):
    times = track['times']
    if len(times) == 1 or time <= times[0]:
        a = b = 0
        factor = 0
    elif time >= times[-1]:
        a = b = len(times) - 1
        factor = 0
    else:
        b = bisect.bisect_right(times, time)
        a = b - 1
        factor = (time - times[a]) / (times[b] - times[a])
    if track['kind'] == 'matrix':
        la, qa, sa = track['components'][a]
        lb, qb, sb = track['components'][b]
        return Matrix.LocRotScale(la.lerp(lb, factor), qa.slerp(qb, factor), sa.lerp(sb, factor))
    va, vb = track['values'][a], track['values'][b]
    translation = Vector(va['translation']).lerp(Vector(vb['translation']), factor)
    angles = [math.radians(x + (y - x) * factor) for x, y in zip(va['rotation'], vb['rotation'])]
    origin = Vector(track['origin'])
    # Keep unwrapped Euler values until sampling: 0 -> 360 is a full rotation,
    # not two equal quaternions that would erase the movement.
    return (Matrix.Translation(translation) @ Matrix.Translation(origin)
            @ Euler(angles, 'XYZ').to_matrix().to_4x4() @ Matrix.Translation(-origin))


def rest_pose(rig):
    obj = rig['object']
    if obj.animation_data:
        obj.animation_data.action = None
        obj.animation_data.use_nla = False
    for bone in obj.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)


def bake_actions(rig, clips, fps):
    obj = rig['object']
    obj.animation_data_create()
    obj.animation_data.use_nla = False
    timeline = 1
    result = []
    for clip in clips:
        rest_pose(rig)
        action = bpy.data.actions.new(f"lod_{clip['lod']}__{clip['name']}")
        action['tf3_event'] = clip['name']
        action['tf3_duration_seconds'] = clip['duration']
        obj.animation_data.action = action
        duration = max(clip['duration'], 1 / fps)
        frame_count = max(1, round(duration * fps))
        if abs(frame_count / fps - duration) > 1e-6:
            raise ValueError('Clip endpoint is not aligned to the configured sampling rate')
        tracks = {t['node']: prepared_track(t) for t in clip['tracks']}
        for i in rig['indices']:
            bone = obj.pose.bones[rig['names'][i]]
            track = tracks.get(i)
            times = {0.0, duration}
            if track:
                times.update(track['times'])
                times.update(k / fps for k in range(math.ceil(duration * fps)) if k / fps < duration)
            previous = None
            native = rig['nativeWorld'][i]
            bind = rig['bind'][i]
            left, right = bind.inverted() @ native, native.inverted() @ bind
            for time in sorted(times):
                delta = sample_track(track, time) if track else Matrix.Identity(4)
                # Native tracks are local deltas from the authored bind matrix.
                # Conjugation preserves bind geometry even if Blender normalizes
                # bone axes or the authored hierarchy uses scaled transforms.
                basis = left @ delta @ right
                location, rotation, scale = basis.decompose()
                rebuilt = Matrix.LocRotScale(location, rotation, scale)
                if max(abs(basis[r][c] - rebuilt[r][c]) for r in range(4) for c in range(4)) > 2e-3:
                    raise ValueError('Animation contains shear that cannot be represented by bone TRS: ' + bone.name)
                if previous is not None and rotation.dot(previous) < 0:
                    rotation.negate()
                previous = rotation.copy()
                bone.location, bone.rotation_quaternion, bone.scale = location, rotation, scale
                frame = 1 + time / duration * frame_count
                for path in ('location', 'rotation_quaternion', 'scale'):
                    bone.keyframe_insert(data_path=path, frame=frame, group=bone.name)
        for curve in action.fcurves:
            for key in curve.keyframe_points:
                key.interpolation = 'LINEAR'
        obj.animation_data.action = None
        track = obj.animation_data.nla_tracks.new()
        track.name = clip['name']
        strip = track.strips.new(clip['name'], timeline, action)
        strip.extrapolation = 'NOTHING'
        strip.blend_type = 'REPLACE'
        strip.use_auto_blend = False
        strip.name = clip['name']
        if track.name != clip['name'] or strip.name != clip['name']:
            raise ValueError('Animation event name exceeds Blender naming limits: ' + clip['name'])
        timeline = math.ceil(strip.frame_end) + 2
        result.append(dict(name=clip['name'], lod=clip['lod'], duration=clip['duration'],
                           action=action.name, bakedDuration=frame_count / fps, samplingFPS=fps,
                           curves=len(action.fcurves)))
    rest_pose(rig)
    return result
