"""Offline TF3 resource, texture, model and stored animation export.

Never connects to the game, executes resource Lua, installs mods, or edits inputs.
Native files are lossless. Interchange formats use Blender in an isolated process.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import tempfile

from PIL import Image

from .asset_lua import array, parse_resource, resource_strings
from .asset_sources import (MAX_FILES, MAX_TOTAL, REFERENCES, TEXTURES, Sources,
                            file_record, resolve_reference, split_resource)

IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
FORMATS = {'native', 'obj', 'fbx', 'gltf', 'glb'}


def find_blender(executable=None):
    candidate = executable or os.environ.get('TF3_MCP_BLENDER') or shutil.which('blender')
    if not candidate and os.environ.get('LOCALAPPDATA'):
        local_tool = Path(os.environ['LOCALAPPDATA']) / 'TF3MCP' / 'tools' / 'blender' / 'blender.exe'
        if local_tool.is_file():
            candidate = str(local_tool)
    if not candidate:
        raise ValueError('OBJ/FBX/glTF export requires Blender 4.3+; pass blender_executable or set TF3_MCP_BLENDER. Native/texture export needs no Blender.')
    path = Path(candidate).resolve(strict=True)
    if not path.is_file():
        raise ValueError('blender_executable must be a local executable file')
    return str(path)


def capabilities():
    try:
        blender = find_blender()
    except (ValueError, OSError):
        blender = None
    return dict(offline=True, gameConnectionRequired=False,
                modelFormats=sorted(FORMATS), textureFormats=['original', 'png', 'tga'],
                blender=blender, interchangeReady=blender is not None,
                nativeReady=True, textureReady=True,
                scope='All LODs, hierarchy, geometry, normals, UVs, materials, stored animation clips and skinning',
                animationFormats=['fbx', 'gltf', 'glb'],
                animationTypes=['FILE_REF', 'KEYFRAME', 'KEYFRAME_MATRIX'],
                skinning=True,
                limitations=['Executable Lua generators are copied but never evaluated',
                             'OBJ contains the rest pose only',
                             'Procedural game controllers and game shaders are retained but not executed or baked'])


@contextmanager
def destination(output_dir, sources):
    output = Path(output_dir).resolve()
    if output.exists():
        raise ValueError('Output must be a new directory; existing files are never overwritten')
    for mount in sources.mounts:
        if mount['archive'] is None and output.is_relative_to(mount['path']):
            raise ValueError('Export output must be outside source content directories')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.tf3-export-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'package'
        stage.mkdir()
        yield stage, output
        if output.exists():
            raise FileExistsError('Output appeared while exporting; refusing to overwrite')
        stage.rename(output)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def output_record(path, stage):
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(path=path.relative_to(stage).as_posix(), bytes=path.stat().st_size, sha256=digest)


def texture_name(resource):
    _, path = split_resource(resource)
    stem = ''.join(c if c.isalnum() or c in '_-' else '_' for c in PurePosixPath(path).stem)[:60]
    return stem + '_' + hashlib.sha256(resource.encode()).hexdigest()[:12]


def convert_texture(data, resource, stage, formats=('png', 'tga'), flip_dds=True):
    suffix = PurePosixPath(split_resource(resource)[1]).suffix.lower()
    name = texture_name(resource)
    folder = stage / 'textures'
    folder.mkdir(exist_ok=True)
    result = dict(resource=resource, files={}, normalizedDDS=flip_dds and suffix == '.dds')
    if 'original' in formats:
        path = folder / (name + suffix)
        path.write_bytes(data)
        result['files']['original'] = path.relative_to(stage).as_posix()
    if any(f in formats for f in ('png', 'tga')):
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > 64 * 1024 * 1024:
                raise ValueError('Texture exceeds 64 million pixels')
            image = source.convert('RGBA')
        result['size'] = list(image.size)
        if result['normalizedDDS']:
            image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        for format_name in formats:
            if format_name == 'original':
                continue
            path = folder / (name + '.' + format_name)
            image.save(path)
            result['files'][format_name] = path.relative_to(stage).as_posix()
    return result


def export_textures(sources, resources, output_dir, formats=None, flip_dds=True):
    formats = ['original', 'png', 'tga'] if formats is None else formats
    if (not formats or len(formats) != len(set(formats)) or set(formats) - {'original', 'png', 'tga'}
            or not isinstance(resources, list) or not 1 <= len(resources) <= 256):
        raise ValueError('Provide 1-256 texture resources and unique original/png/tga formats')
    if len(resources) != len(set(resources)):
        raise ValueError('Duplicate texture resources')
    with Sources(sources) as mounted, destination(output_dir, mounted) as (stage, output):
        rows, total = [], 0
        for resource in resources:
            if PurePosixPath(split_resource(resource)[1]).suffix.lower() not in TEXTURES:
                raise ValueError('Expected a supported texture resource')
            data = mounted.read(resource)
            total += len(data)
            if total > MAX_TOTAL:
                raise ValueError('Texture batch exceeds 1 GiB')
            row = convert_texture(data, resource, stage, formats, flip_dds)
            row['sha256'] = hashlib.sha256(data).hexdigest()
            rows.append(row)
        report = dict(kind='textures', complete=True, outputDirectory=str(output), textures=rows,
                      gameModified=False, installed=False)
        write_json(stage / 'manifest.json', report)
    return report


def collect_dependencies(mounted, root):
    pending, files, missing = [root], {}, []
    total = 0
    while pending:
        resource = pending.pop()
        if resource in files or resource in missing:
            continue
        try:
            data = mounted.read(resource)
        except FileNotFoundError:
            if PurePosixPath(split_resource(resource)[1]).suffix.lower() in {'.snd', '.trf', '.grp', '.script'}:
                # Native script resources are referenced without their .lua suffix.
                resource += '.lua'
                if resource in files:
                    continue
                try:
                    data = mounted.read(resource)
                except FileNotFoundError:
                    missing.append(resource)
                    continue
            else:
                missing.append(resource)
                continue
        files[resource] = data
        total += len(data)
        if len(files) > MAX_FILES or total > MAX_TOTAL:
            raise ValueError('Dependency graph exceeds 4096 files or 1 GiB')
        path = split_resource(resource)[1]
        suffix = PurePosixPath(path).suffix.lower()
        if suffix == '.msh':
            pending.append(resource + '.blob')
        if suffix in {'.mdl', '.msh', '.mtl', '.ani', '.grp', '.snd', '.trf', '.lua', '.tl'}:
            for reference in resource_strings(data.decode('utf-8-sig')):
                reference = reference.split('@', 1)[0]
                if PurePosixPath(reference).suffix.lower() in REFERENCES:
                    if reference.endswith('.script'):
                        try:
                            pending.append(mounted.resolve_script(resource, reference))
                        except FileNotFoundError:
                            pending.append(resolve_reference(resource, reference))
                    else:
                        pending.append(resolve_reference(resource, reference))
    return files, sorted(set(missing))


def mesh_primitives(definition, blob, materials):
    attrs = definition['vertexAttr']

    def read(span, code, components=1):
        offset, count = span['offset'], span['count']
        if (type(offset) is not int or type(count) is not int or offset < 0 or count < 0
                or offset % 4 or count % (4 * components) or offset + count > len(blob)):
            raise ValueError('Mesh buffer range/alignment is invalid')
        values = struct.unpack_from('<' + code * (count // 4), blob, offset)
        if code == 'f' and not all(math.isfinite(v) for v in values):
            raise ValueError('Non-finite mesh attribute')
        return [list(values[i:i + components]) for i in range(0, len(values), components)] if components > 1 else list(values)

    positions = attrs['position']
    if positions['numComp'] != 3:
        raise ValueError('Position attributes must have three components')
    decoded = {}
    # Tangents are regenerated by Blender from exported normals/UVs. Some native
    # files contain NaN tangents at degenerate UVs; preserve those only in .blob.
    for name in ('position', 'normal', 'uv0', 'uv1', 'jointWeights'):
        if name in attrs:
            components = attrs[name]['numComp']
            if components != {'position': 3, 'normal': 3, 'uv0': 2, 'uv1': 2, 'jointWeights': 4}[name]:
                raise ValueError(f'Unsupported component count: {name}')
            decoded[name] = read(attrs[name], 'f', components)
    submeshes = array(definition['subMeshes'])
    if len(materials) != len(submeshes):
        raise ValueError('Submesh/material count mismatch')
    primitives = []
    for submesh, material in zip(submeshes, materials):
        indices = {name: read(span, 'I') for name, span in submesh['indices'].items() if name in decoded}
        if 'position' not in indices or not indices['position'] or len(indices['position']) % 3:
            raise ValueError('Expected nonempty triangle position indices')
        count = len(indices['position'])
        if any(len(i) != count for i in indices.values()):
            raise ValueError('Mesh attribute index counts disagree')
        names = list(indices)
        output = {name: [] for name in names}
        output_indices, unique = [], {}
        for i in range(count):
            key = tuple(indices[name][i] for name in names)
            if key not in unique:
                unique[key] = len(unique)
                for name, index in zip(names, key):
                    if index >= len(decoded[name]):
                        raise ValueError('Mesh index is outside its attribute buffer')
                    output[name].append(decoded[name][index])
            output_indices.append(unique[key])
        primitives.append(dict(attributes=output, indices=output_indices, material=material))
    return primitives


def build_scene(root, files, lods, include_animations=True, animation_names=None, animation_fps=30):
    model = parse_resource(files[root].decode('utf-8-sig'))
    levels = array(model.get('lods', []))
    if not levels:
        raise ValueError('Model has no LODs')
    selected = list(range(len(levels))) if lods is None else lods
    if not selected or len(selected) != len(set(selected)) or any(type(i) is not int or not 0 <= i < len(levels) for i in selected):
        raise ValueError('LOD indices must be unique, zero-based and present in the model')
    nodes, materials, meshes, warnings = [], {}, {}, set()

    def visit(node, parent, lod):
        transform = node.get('transf', IDENTITY)
        if (not isinstance(transform, list) or len(transform) != 16 or
                not all(isinstance(v, (int, float)) and math.isfinite(v) for v in transform)):
            raise ValueError('Expected a finite 4x4 column-major node transform')
        if any(abs(transform[i]) > 1e-7 for i in (3, 7, 11)) or abs(transform[15] - 1) > 1e-7:
            raise ValueError('Non-affine model node matrix')
        index = len(nodes)
        row = dict(name=node.get('name', f'node_{index}'), parent=parent, lod=lod, matrix=transform,
                   primitives=[], animationDefinitions=node.get('animations', {}), skinned=bool(node.get('skin')))
        nodes.append(row)
        if node.get('mesh') and node.get('skin'):
            raise ValueError('A node cannot declare both mesh and skin')
        if node.get('mesh') or node.get('skin'):
            mesh_resource = resolve_reference(root, node.get('skin') or node['mesh'])
            if mesh_resource not in meshes:
                meshes[mesh_resource] = parse_resource(files[mesh_resource].decode('utf-8-sig'))
            mesh = meshes[mesh_resource]
            material_ids = []
            for ref in array(node.get('skinMaterials' if node.get('skin') else 'materials', [])):
                resource = resolve_reference(root, ref)
                if resource not in materials:
                    definition = parse_resource(files[resource].decode('utf-8-sig'))
                    materials[resource] = dict(resource=resource, definition=definition, samplers={})
                    for group in definition.get('params', {}).values():
                        if not isinstance(group, dict):
                            continue
                        for name, sampler in group.get('fragmentSamplers', {}).items():
                            if isinstance(sampler, dict) and sampler.get('fileName'):
                                materials[resource]['samplers'][name] = dict(sampler,
                                    resource=resolve_reference(resource, sampler['fileName']))
                material_ids.append(resource)
            row['primitives'] = mesh_primitives(mesh, files[mesh_resource + '.blob'], material_ids)
        for child in array(node.get('children', [])):
            visit(child, index, lod)

    for lod in selected:
        visit(levels[lod]['node'], None, lod)
    from .asset_animation import aligned_rates, collect_clips, skin_influences
    for index, node in enumerate(nodes):
        if not node['skinned']:
            continue
        joints = []
        def subtree(i):
            joints.append(i)
            for child, row in enumerate(nodes):
                if row['parent'] == i:
                    subtree(child)
        subtree(index)
        node['joints'] = joints
        for primitive in node['primitives']:
            packed = primitive['attributes'].pop('jointWeights', None)
            if packed is None:
                raise ValueError('Skin mesh is missing native jointWeights')
            primitive['influences'] = skin_influences(packed, joints)
    clips = collect_clips(root, nodes, files, animation_names, animation_fps) if include_animations else []
    rates = aligned_rates(clips, selected, animation_fps,
                          {lod: sum(n['lod'] == lod for n in nodes) for lod in selected})
    warnings.add('Procedural game controllers (including speed-dependent wheel/rotor motion) are not executed or recorded')
    if not include_animations and any(n['animationDefinitions'] for n in nodes):
        warnings.add('Stored animation conversion was explicitly disabled; native files are retained')
    warnings.add('Game color-blend/dirt/rust/emissive shaders are not baked; original materials and every referenced texture are retained')
    warnings.add('Interchange tangents are regenerated from normals and UVs; original tangents remain in native blobs')
    return dict(modelResource=root, lods=selected, nodes=nodes, materials=materials,
                metadata=model, warnings=sorted(warnings), clips=clips, animationFPS=animation_fps,
                animationFPSByLOD=rates)


def export_model(sources, model_resource, output_dir, formats=None, lods=None,
                 blender_executable=None, allow_missing=False, include_animations=True,
                 animation_names=None, animation_fps=30):
    formats = ['native', 'obj', 'fbx', 'gltf', 'glb'] if formats is None else formats
    if not formats or len(formats) != len(set(formats)) or set(formats) - FORMATS:
        raise ValueError('Model formats: native, obj, fbx, gltf, glb (unique, nonempty)')
    if not split_resource(model_resource)[1].endswith('.mdl'):
        raise ValueError('model_resource must name a .mdl resource')
    interchange = [f for f in formats if f != 'native']
    animation_formats = [f for f in interchange if f in ('fbx', 'gltf', 'glb')]
    if animation_names is not None and not animation_formats:
        raise ValueError('Animation selection requires an FBX/glTF/GLB output')
    if type(include_animations) is not bool or (not include_animations and animation_names is not None):
        raise ValueError('Animation selection requires include_animations=True')
    if type(animation_fps) is not int or not 1 <= animation_fps <= 120:
        raise ValueError('animation_fps must be an integer from 1 to 120')
    blender = find_blender(blender_executable) if interchange else None
    with Sources(sources) as mounted, destination(output_dir, mounted) as (stage, output):
        files, missing = collect_dependencies(mounted, model_resource)
        if model_resource not in files:
            raise FileNotFoundError(model_resource)
        if missing and (not allow_missing or interchange):
            raise ValueError('Missing dependencies (add source mounts): ' + ', '.join(missing[:20]))
        records, textures = [], []
        # Always retain the native source bundle: interchange formats cannot carry
        # all game-specific shader parameters, mechanics, animation and skin data.
        output_paths = set()
        for resource, data in sorted(files.items()):
            namespace, path = split_resource(resource)
            relative = 'native/' + ('mods/' + namespace if namespace else 'base') + '/' + path
            if relative.casefold() in output_paths:
                raise ValueError('Resource paths collide on a case-insensitive filesystem')
            output_paths.add(relative.casefold())
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            records.append(file_record(resource, data, relative))
            if PurePosixPath(path).suffix.lower() in TEXTURES:
                textures.append(convert_texture(data, resource, stage, ('png', 'tga')))
        scene = build_scene(root=model_resource, files=files, lods=lods,
                            include_animations=include_animations and bool(animation_formats),
                            animation_names=animation_names, animation_fps=animation_fps) if interchange else None
        if scene:
            scene['textures'] = {row['resource']: row['files']['png'] for row in textures}
            scene['formats'] = interchange
            write_json(stage / 'scene.json', scene)
            worker = Path(__file__).with_name('asset_blender.py')
            try:
                completed = subprocess.run([blender, '--background', '--factory-startup',
                    '--disable-autoexec', '--python-exit-code', '1', '--python', str(worker),
                    '--', str(stage / 'scene.json')], capture_output=True, text=True,
                    encoding='utf-8', errors='replace', timeout=600)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError('Blender export timed out; no final output was published') from exc
            if completed.returncode:
                raise RuntimeError('Blender export failed: ' + (completed.stdout + completed.stderr)[-5000:])
            write_json(stage / 'blender_log.json', dict(stdout=completed.stdout[-12000:], stderr=completed.stderr[-5000:]))
            conversion = json.loads((stage / 'conversion.json').read_text(encoding='utf-8'))
            for row in conversion['files']:
                path = stage / row['path']
                if not path.is_file() or not path.stat().st_size:
                    raise RuntimeError('Converter did not produce a requested output')
        else:
            conversion = dict(files=[])
        report = dict(kind='model', outputDirectory=str(output), complete=not missing,
            modelResource=model_resource, formats=formats, missing=missing, sourceFiles=records,
            textures=textures, converted=conversion['files'],
            lods=scene['lods'] if scene else [],
            vertices=sum(len(p['attributes']['position']) for n in scene['nodes'] for p in n['primitives']) if scene else None,
            triangles=sum(len(p['indices']) // 3 for n in scene['nodes'] for p in n['primitives']) if scene else None,
            animations=dict(enabled=include_animations, fps=animation_fps, formats=animation_formats,
                samplingFPSByLOD=scene['animationFPSByLOD'] if scene else {},
                clips=[dict(lod=c['lod'], name=c['name'], duration=c['duration'], tracks=len(c['tracks'])) for c in scene['clips']] if scene else [],
                skinnedNodes=sum(n['skinned'] for n in scene['nodes']) if scene else 0,
                proceduralControllersBaked=False),
            warnings=scene['warnings'] if scene else ['Native source bundle only; Lua generators were not evaluated'],
            dependencyDiscovery='Literal resource references, implicit script suffixes and unique native script entry points; procedural filenames are not evaluated',
            gameModified=False, installed=False)
        report['outputs'] = [output_record(p, stage)
                             for p in sorted(stage.rglob('*')) if p.is_file()]
        write_json(stage / 'manifest.json', report)
    return report


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['discover', 'list', 'model', 'textures', 'capabilities'])
    parser.add_argument('--sources', help='JSON file with explicit source mount list')
    parser.add_argument('--content-root')
    parser.add_argument('--namespace', default='')
    parser.add_argument('--resource', action='append', default=[])
    parser.add_argument('--output')
    parser.add_argument('--formats', help='Comma-separated output formats')
    parser.add_argument('--lod', type=int, action='append')
    parser.add_argument('--blender')
    parser.add_argument('--no-animations', action='store_true')
    parser.add_argument('--animation', action='append', help='Export only these event names (repeatable)')
    parser.add_argument('--animation-fps', type=int, default=30)
    parser.add_argument('--kind', default='model')
    parser.add_argument('--search', default='')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args()
    from .asset_sources import discover_sources
    if args.operation == 'capabilities':
        result = capabilities()
    elif args.operation == 'discover':
        result = discover_sources(args.content_root, args.namespace)
    else:
        if not args.sources:
            parser.error('--sources is required')
        sources = json.loads(Path(args.sources).read_text(encoding='utf-8-sig'))
        if isinstance(sources, dict):
            sources = sources['sources']
        formats = args.formats.split(',') if args.formats else None
        if args.operation == 'list':
            with Sources(sources) as mounted:
                result = mounted.catalog(args.kind, args.search, args.offset, args.limit)
        elif args.operation == 'model':
            if len(args.resource) != 1 or not args.output:
                parser.error('model requires one --resource and --output')
            result = export_model(sources, args.resource[0], args.output, formats, args.lod, args.blender,
                                  include_animations=not args.no_animations,
                                  animation_names=args.animation, animation_fps=args.animation_fps)
        else:
            if not args.output:
                parser.error('--output is required')
            result = export_textures(sources, args.resource, args.output, formats)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
