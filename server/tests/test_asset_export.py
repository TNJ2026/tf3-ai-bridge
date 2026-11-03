"""Resource provenance, independent mesh indices, safe IO and interchange round trips."""
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import zipfile

from PIL import Image
import pytest

from tf3_mcp.asset_export import (build_scene, collect_dependencies, export_model,
                                  export_textures, mesh_primitives)
from tf3_mcp.asset_lua import ResourceSyntaxError, parse_resource
from tf3_mcp.asset_sources import Sources, discover_sources, resolve_reference


IDENTITY = '{1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1}'


@pytest.fixture
def resource_set(tmp_path):
    image = Image.new('RGBA', (2, 2))
    image.putdata([(255,0,0,255), (0,255,0,255), (0,0,255,255), (255,255,255,128)])
    stream = io.BytesIO(); image.save(stream, format='DDS')
    blob = bytearray()
    def span(values, kind='f', components=None):
        offset = len(blob)
        blob.extend(struct.pack('<' + kind * len(values), *values))
        return '{count=%d,offset=%d%s}' % (len(values) * 4, offset,
                ',numComp=' + str(components) if components else '')
    position = span([0,0,0, 1,0,0, 0,1,0, 1,1,0], components=3)
    normal = span([0,0,1], components=3)
    uv = span([0,0, 1,0, 0,1, 1,1, .5,.5], components=2)
    parts = []
    for positions, uvs in [([0,1,2],[0,1,2]), ([1,3,2],[4,3,2])]:
        parts.append('{indices={position=%s,normal=%s,uv0=%s}}' %
                     (span(positions,'I'), span([0,0,0],'I'), span(uvs,'I')))
    mesh = 'function data() return {vertexAttr={position=%s,normal=%s,uv0=%s},subMeshes={%s}} end' % (position, normal, uv, ','.join(parts))
    node = '{name="panel",transf={-1,0,0,0,0,1,0,0,0,0,1,0,10,2,3,1},mesh="msh/a.msh",materials={"mat/a.mtl","mat/a.mtl"}}'
    model = 'function data() return {lods={{node={name="root",transf=%s,children={%s}}},{node=%s}},metadata={description={name=_("Panel")}}} end' % (IDENTITY,node,node)
    material = '''function data() return {type="PHYSICAL",params={
        map_albedo_opacity={fragmentSamplers={albedoOpacityTex={fileName="other::/shared/color.dds",type="TWOD"}}},
        map_normal={fragmentSamplers={normalTex={fileName="other::/shared/normal.dds",redGreen=true,type="TWOD"}}},
        map_metal_gloss_ao={fragmentSamplers={metalGlossAoTex={fileName="other::/shared/color.dds",type="TWOD"}}}
    }} end'''
    archive = tmp_path / 'model.zip'
    with zipfile.ZipFile(archive,'w') as z:
        for name, data in {'a/a.mdl':model, 'a/msh/a.msh':mesh, 'a/msh/a.msh.blob':bytes(blob),
                           'a/mat/a.mtl':material}.items():
            z.writestr(name, data)
    other = tmp_path / 'other'
    (other / 'shared').mkdir(parents=True)
    (other / 'shared/color.dds').write_bytes(stream.getvalue())
    normal_stream = io.BytesIO()
    Image.new('RGBA',(2,2),(128,128,0,255)).save(normal_stream,format='DDS')
    (other / 'shared/normal.dds').write_bytes(normal_stream.getvalue())
    sources = [dict(path=str(archive),prefix='vehicle'),dict(path=str(other),namespace='other')]
    return sources, '::/vehicle/a/a.mdl', tmp_path


def test_declarative_parser_and_translation():
    result = parse_resource('-- ignored "bad.lua"\nfunction data() return {x=-1e-3,name=_("中\\n文"),a={true,false,3},empty={}} end')
    assert result == dict(x=-.001,name='中\n文',a=[True,False,3],empty={})


@pytest.mark.parametrize('source', [
    'os.execute("anything"); function data() return {} end',
    'function data() return require("a") end',
    'function data() return {x=1/0} end',
    'function data() return {x=1,x=2} end',
    'function data() return {x=1e999} end',
    'function data() return {} end print("run")'])
def test_resource_code_is_not_executed(source):
    with pytest.raises(ResourceSyntaxError):
        parse_resource(source)


def test_native_dependencies_and_texture_provenance(resource_set):
    sources, model, root = resource_set
    result = export_model(sources, model, root/'native', formats=['native'])
    assert result['complete'] and not result['installed'] and not result['gameModified']
    with Sources(sources) as mounted:
        for row in result['sourceFiles']:
            raw = mounted.read(row['resource'])
            target = (root/'native'/row['path']).read_bytes()
            assert raw == target
            assert row['sha256'] == hashlib.sha256(raw).hexdigest()
    assert len(result['sourceFiles']) == 6
    assert result['textures'][0]['normalizedDDS']
    converted = Image.open(root/'native'/result['textures'][0]['files']['png'])
    assert converted.getpixel((0,1)) == (255,0,0,255)
    with pytest.raises(ValueError, match='new directory'):
        export_model(sources, model, root/'native', formats=['native'])


def test_independent_indices_nested_transform_and_lod(resource_set):
    sources, model, _ = resource_set
    with Sources(sources) as mounted:
        files, missing = collect_dependencies(mounted, model)
    assert not missing
    scene = build_scene(model, files, [0])
    assert scene['lods'] == [0]
    assert scene['nodes'][1]['parent'] == 0
    assert scene['nodes'][1]['matrix'][12:15] == [10,2,3]
    a,b = scene['nodes'][1]['primitives']
    assert a['attributes']['position'][1] == b['attributes']['position'][0]
    assert a['attributes']['uv0'][1] != b['attributes']['uv0'][0]
    assert len(a['indices']) == len(b['indices']) == 3
    with pytest.raises(ValueError, match='LOD'):
        build_scene(model, files, [3])


def test_separate_texture_export_needs_no_blender(resource_set):
    sources, _, root = resource_set
    resource = 'other::/shared/color.dds'
    result = export_textures(sources, [resource], root/'textures', flip_dds=False)
    files = result['textures'][0]['files']
    assert set(files) == {'original','png','tga'}
    assert Image.open(root/'textures'/files['png']).getpixel((0,0)) == (255,0,0,255)
    assert (root/'textures'/files['original']).read_bytes() == (root/'other/shared/color.dds').read_bytes()


def test_missing_dependencies_are_explicit_and_no_partial_output(resource_set):
    sources, model, root = resource_set
    with pytest.raises(ValueError, match='Missing dependencies'):
        export_model(sources[:1], model, root/'failed', formats=['native'])
    assert not (root/'failed').exists()
    result = export_model(sources[:1], model, root/'partial', formats=['native'], allow_missing=True)
    assert not result['complete'] and result['missing'] == ['other::/shared/color.dds','other::/shared/normal.dds']


def test_ambiguous_mounts_and_input_output_separation(resource_set):
    sources, model, root = resource_set
    with Sources([sources[0],sources[0]]) as mounted:
        with pytest.raises(ValueError, match='Ambiguous'):
            mounted.read(model)
    with pytest.raises(ValueError, match='outside source'):
        export_textures(sources, ['other::/shared/color.dds'], root/'other/export')


@pytest.mark.parametrize('path', ['../escape.mdl','/absolute.mdl','C:/evil.mdl','a\\evil.mdl'])
def test_archive_traversal_rejected(tmp_path, path):
    archive = tmp_path/'bad.zip'
    with zipfile.ZipFile(archive,'w') as z:
        info = zipfile.ZipInfo('safe')
        info.filename = path  # ZipInfo otherwise normalizes backslashes on Windows.
        z.writestr(info,b'anything')
    with pytest.raises(ValueError):
        Sources([dict(path=str(archive))])
    assert not (tmp_path/'escape.mdl').exists()


def test_catalog_and_zip_mount_discovery(resource_set):
    sources, model, root = resource_set
    with Sources(sources) as mounted:
        result = mounted.catalog('model','a.mdl',0,1)
        assert result['total'] == 1 and result['resources'][0]['resource'] == model
        assert mounted.catalog('texture')['resources'][0]['resource'] == 'other::/shared/color.dds'
    discovered = discover_sources(root)['sources']
    assert next(r for r in discovered if r['path'].endswith('model.zip'))['prefix'] == ''
    assert resolve_reference(model, '../shared/x.mtl') == '::/vehicle/shared/x.mtl'
    with pytest.raises(ValueError):
        resolve_reference(model, '../../../../escape.mtl')


def test_bad_mesh_buffer_rejected(resource_set):
    sources, model, _ = resource_set
    with Sources(sources) as mounted:
        files,_ = collect_dependencies(mounted,model)
    mesh = parse_resource(files['::/vehicle/a/msh/a.msh'].decode())
    mesh['vertexAttr']['position']['count'] += 100000
    with pytest.raises(ValueError,match='buffer'):
        mesh_primitives(mesh, files['::/vehicle/a/msh/a.msh.blob'], ['a','a'])


def test_implicit_script_suffix_and_teal_entry_points(tmp_path):
    content = tmp_path/'content'
    (content/'model').mkdir(parents=True)
    (content/'scripts').mkdir()
    (content/'model/a.mdl').write_text('function data() return {transform="a.trf"} end')
    (content/'model/a.trf.lua').write_text('function data() return {fileName="update.script@run"} end')
    (content/'scripts/update.script.tl').write_text('return {run=function() end}')
    with Sources([dict(path=str(content))]) as mounted:
        files,missing = collect_dependencies(mounted,'::/model/a.mdl')
    assert not missing
    assert set(files) == {'::/model/a.mdl','::/model/a.trf.lua','::/scripts/update.script.tl'}


def test_converter_failure_is_atomic(resource_set, monkeypatch):
    import subprocess
    from tf3_mcp import asset_export
    sources, model, root = resource_set
    monkeypatch.setattr(asset_export, 'find_blender', lambda *_: 'test-converter')
    monkeypatch.setattr(asset_export.subprocess,'run',lambda *a,**k: subprocess.CompletedProcess(a[0],1,'conversion failed',''))
    with pytest.raises(RuntimeError, match='Blender export failed'):
        export_model(sources, model, root/'failed-conversion')
    assert not (root/'failed-conversion').exists()
    assert not list(root.glob('.tf3-export-*'))


def test_mcp_tools_registered_and_offline(resource_set, monkeypatch):
    import asyncio
    from tf3_mcp import server
    sources, model, _ = resource_set
    def unexpected_game_call(*args, **kwargs):
        raise AssertionError('Offline export must not connect to the game')
    monkeypatch.setattr(server, 'no_gui_client', unexpected_game_call)
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert {'asset_export_capabilities','discover_asset_sources','list_asset_resources',
            'export_model_assets','export_texture_assets'} <= names
    result = asyncio.run(server.list_asset_resources(sources))
    assert result['resources'][0]['resource'] == model
    assert asyncio.run(server.asset_export_capabilities())['nativeReady']


@pytest.mark.skipif(not os.environ.get('TF3_MCP_BLENDER'), reason='Set TF3_MCP_BLENDER for native converter round trips')
def test_all_interchange_formats_roundtrip(resource_set):
    sources, model, root = resource_set
    result = export_model(sources, model, root/'converted')
    assert len(result['converted']) == 8  # 4 formats x 2 LODs
    import assimp_py
    import numpy as np
    for row in result['converted']:
        path = root/'converted'/row['path']
        scene = assimp_py.import_file(str(path), assimp_py.Process_Triangulate | assimp_py.Process_PreTransformVertices)
        assert sum(mesh.num_faces for mesh in scene.meshes) == 2
        assert all(mesh.num_vertices >= 3 for mesh in scene.meshes)
        vertices = np.concatenate([np.asarray(mesh.vertices).reshape(-1,3) for mesh in scene.meshes])
        if row['format'] == 'obj':
            expected_min,expected_max = [9,2,3],[10,3,3]
        else:
            if row['format'] == 'fbx':
                vertices /= 100  # FBX uses declared centimeters; glTF uses meters.
            expected_min,expected_max = [9,3,-3],[10,3,-2]
        assert np.allclose(vertices.min(0),expected_min,atol=1e-5)
        assert np.allclose(vertices.max(0),expected_max,atol=1e-5)
    gltf = json.loads((root/'converted/converted/lod_0.gltf').read_text())
    assert gltf['images'] and gltf['materials']
    assert any(n.get('name') == 'panel' for n in gltf['nodes'])
    assert 'normalTexture' in gltf['materials'][0]
    assert 'metallicRoughnessTexture' in gltf['materials'][0]['pbrMetallicRoughness']
    derived = list((root/'converted/converted/derived_textures').glob('*_xyz.png'))
    assert derived and Image.open(derived[0]).convert('RGBA').getpixel((0,0)) == (128,128,255,255)
    for image in gltf['images']:
        assert (root/'converted/converted'/image['uri']).is_file()
