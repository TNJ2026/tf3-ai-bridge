"""Private Blender worker. Input is exporter-generated JSON, never resource Lua."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from asset_blender_animation import bake_actions, bind_mesh, create_rig, rest_pose


def main():
    source = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
    root = source.parent
    data = json.loads(source.read_text(encoding='utf-8'))
    if bpy.app.version < (4, 3, 0):
        raise RuntimeError('Blender 4.3 or newer is required')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.scale_length = 1
    bpy.context.scene.render.fps = data.get('animationFPS', 30)
    bpy.context.scene.render.fps_base = 1
    materials = {}
    images = {}

    def image_node(material, sampler, non_color=False):
        resource = sampler['resource']
        path = (root / data['textures'][resource]).resolve()
        cache_key = (str(path), non_color)
        if cache_key not in images:
            image = bpy.data.images.load(str(path), check_existing=False)
            image.colorspace_settings.name = 'Non-Color' if non_color else 'sRGB'
            images[cache_key] = image
        node = material.node_tree.nodes.new('ShaderNodeTexImage')
        node.image = images[cache_key]
        node.extension = 'REPEAT' if sampler.get('wrapS', 'REPEAT') == 'REPEAT' else 'EXTEND'
        node.interpolation = 'Closest' if sampler.get('magFilter') == 'NEAREST' else 'Linear'
        return node

    for key, row in data['materials'].items():
        material = bpy.data.materials.new('tf3_' + str(len(materials)))
        material.use_nodes = True
        material['tf3_resource'] = key
        material['tf3_definition'] = json.dumps(row['definition'], ensure_ascii=False)
        shader = material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Base Color'].default_value = (1, 1, 1, 1)
        shader.inputs['Roughness'].default_value = 0.5
        shader.inputs['Metallic'].default_value = 0
        samplers = row['samplers']
        links = material.node_tree.links
        material.use_backface_culling = 'two_sided' not in row['definition'].get('params', {})
        albedo = samplers.get('albedoOpacityTex') or samplers.get('albedoTex')
        if albedo:
            node = image_node(material, albedo)
            links.new(node.outputs['Color'], shader.inputs['Base Color'])
            if 'albedoOpacityTex' in samplers:
                links.new(node.outputs['Alpha'], shader.inputs['Alpha'])
                material.surface_render_method = 'DITHERED'
        emissive = samplers.get('emissiveTex')
        if emissive:
            emission = image_node(material, emissive)
            links.new(emission.outputs['Color'], shader.inputs['Emission Color'])
            shader.inputs['Emission Strength'].default_value = 1
        normal = samplers.get('normalTex')
        if normal:
            node = image_node(material, normal, True)
            # BC5 stores XY only; reconstruct Z so the PNG works outside TF3.
            if normal.get('redGreen'):
                cache_key = (node.image.name, 'normal_z')
                if cache_key not in images:
                    image = node.image.copy()
                    pixels = np.empty(len(image.pixels), dtype=np.float32)
                    image.pixels.foreach_get(pixels)
                    rgba = pixels.reshape(-1, 4)
                    x, y = rgba[:, 0] * 2 - 1, rgba[:, 1] * 2 - 1
                    rgba[:, 2] = (np.sqrt(np.maximum(0, 1 - x*x - y*y)) + 1) / 2
                    rgba[:, 3] = 1
                    image.pixels.foreach_set(pixels)
                    normal_dir = root / 'converted' / 'derived_textures'
                    normal_dir.mkdir(parents=True, exist_ok=True)
                    image.filepath_raw = str(normal_dir / (node.image.name + '_xyz.png'))
                    image.file_format = 'PNG'
                    image.save()
                    images[cache_key] = image
                node.image = images[cache_key]
            mapping = material.node_tree.nodes.new('ShaderNodeNormalMap')
            links.new(node.outputs['Color'], mapping.inputs['Color'])
            links.new(mapping.outputs['Normal'], shader.inputs['Normal'])
        mga = samplers.get('metalGlossAoTex')
        if mga:
            node = image_node(material, mga, True)
            channels = material.node_tree.nodes.new('ShaderNodeSeparateColor')
            channels.mode = 'RGB'
            links.new(node.outputs['Color'], channels.inputs['Color'])
            links.new(channels.outputs['Red'], shader.inputs['Metallic'])
            invert = material.node_tree.nodes.new('ShaderNodeMath')
            invert.operation = 'SUBTRACT'
            invert.inputs[0].default_value = 1
            links.new(channels.outputs['Green'], invert.inputs[1])
            links.new(invert.outputs[0], shader.inputs['Roughness'])
            # Blender glTF exporter recognizes this optional occlusion group.
            group = bpy.data.node_groups.get('glTF Material Output')
            if group is None:
                group = bpy.data.node_groups.new('glTF Material Output', 'ShaderNodeTree')
                group.interface.new_socket(name='Occlusion', in_out='INPUT', socket_type='NodeSocketFloat')
            output = material.node_tree.nodes.new('ShaderNodeGroup')
            output.node_tree = group
            links.new(channels.outputs['Blue'], output.inputs['Occlusion'])
        materials[key] = material

    objects, per_lod, rigs = {}, {lod: [] for lod in data['lods']}, {}
    clips = data.get('clips', [])
    for lod in data['lods']:
        if any(c['lod'] == lod for c in clips) or any(n['lod'] == lod and n.get('skinned') for n in data['nodes']):
            rigs[lod] = create_rig(data, lod)
            per_lod[lod].append(rigs[lod]['object'])
    for row_index, row in enumerate(data['nodes']):
        rig = rigs.get(row['lod'])
        if rig is None:
            obj = bpy.data.objects.new(row['name'], None)
            bpy.context.collection.objects.link(obj)
            if row['parent'] is not None:
                obj.parent = objects[row['parent']]
            obj.matrix_local = Matrix([row['matrix'][i::4] for i in range(4)])
            obj['tf3_lod'] = row['lod']
            objects[row_index] = obj
            per_lod[row['lod']].append(obj)
        for index, primitive in enumerate(row['primitives']):
            attributes = primitive['attributes']
            indices = primitive['indices']
            mesh = bpy.data.meshes.new(row['name'] + f'_submesh_{index}')
            mesh.from_pydata(attributes['position'], [], [indices[i:i + 3] for i in range(0, len(indices), 3)])
            mesh.update()
            for name in ('uv0', 'uv1'):
                if name in attributes:
                    uv = mesh.uv_layers.new(name=name)
                    for loop in mesh.loops:
                        uv.data[loop.index].uv = attributes[name][loop.vertex_index]
            if 'normal' in attributes:
                for polygon in mesh.polygons:
                    polygon.use_smooth = True
                mesh.normals_split_custom_set_from_vertices(attributes['normal'])
            mesh.materials.append(materials[primitive['material']])
            part = bpy.data.objects.new(mesh.name, mesh)
            bpy.context.collection.objects.link(part)
            if rig:
                bind_mesh(part, primitive, row_index, row, rig)
            else:
                part.parent = obj
            per_lod[row['lod']].append(part)

    animation_report = []
    for lod, rig in rigs.items():
        animation_report.extend(bake_actions(rig, [c for c in clips if c['lod'] == lod],
                                            data['animationFPSByLOD'][str(lod)]))

    converted = root / 'converted'
    converted.mkdir(exist_ok=True)
    files = []
    for lod, selection in per_lod.items():
        bpy.context.scene.render.fps = data['animationFPSByLOD'][str(lod)]
        bpy.ops.object.select_all(action='DESELECT')
        for obj in selection:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = selection[0]
        for format_name in data['formats']:
            rig = rigs.get(lod)
            if rig:
                rest_pose(rig)
            bpy.context.scene.frame_set(0)
            bpy.context.view_layer.update()
            path = converted / f'lod_{lod}.{format_name}'
            if format_name == 'obj':
                bpy.ops.wm.obj_export(filepath=str(path), export_selected_objects=True,
                    export_uv=True, export_normals=True, export_materials=True,
                    apply_modifiers=False, forward_axis='Y', up_axis='Z', path_mode='RELATIVE')
            elif format_name == 'fbx':
                animated = any(c['lod'] == lod for c in clips)
                if rig and rig['object'].animation_data:
                    rig['object'].animation_data.use_nla = animated
                bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True,
                    object_types={'EMPTY', 'MESH', 'ARMATURE'}, use_mesh_modifiers=False,
                    bake_anim=animated, bake_anim_use_nla_strips=True,
                    bake_anim_use_all_actions=False, bake_anim_simplify_factor=0,
                    add_leaf_bones=False, path_mode='COPY', embed_textures=True)
            else:
                bpy.ops.export_scene.gltf(filepath=str(path), use_selection=True,
                    export_format='GLB' if format_name == 'glb' else 'GLTF_SEPARATE',
                    export_texture_dir=f'lod_{lod}_textures', export_animations=any(c['lod'] == lod for c in clips),
                    export_animation_mode='NLA_TRACKS', export_force_sampling=True,
                    export_frame_range=False, export_anim_slide_to_zero=True,
                    export_optimize_animation_size=False, export_skins=True,
                    export_normals=True, export_texcoords=True, export_extras=True,
                    export_yup=True, export_materials='EXPORT')
            files.append(dict(format=format_name, lod=lod, path=path.relative_to(root).as_posix()))
    (root / 'conversion.json').write_text(json.dumps(dict(files=files, animations=animation_report,
        blenderVersion=bpy.app.version_string), indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
