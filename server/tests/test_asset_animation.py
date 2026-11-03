"""Stored animation decoding and independently evaluated exported skin poses."""
import io
import json
import math
import os
from pathlib import Path
import struct
import zipfile

from PIL import Image
import pytest

from tf3_mcp.asset_animation import aligned_rates, collect_clips, normalize_track, skin_influences
from tf3_mcp.asset_export import build_scene, collect_dependencies, export_model
from tf3_mcp.asset_sources import Sources

IDENTITY = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]


def lua(value):
    if isinstance(value, dict):
        return '{' + ','.join('[' + json.dumps(k) + ']=' + lua(v) for k,v in value.items()) + '}'
    if isinstance(value, list):
        return '{' + ','.join(lua(v) for v in value) + '}'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return json.dumps(value)


def resource(value):
    return ('function data() return ' + lua(value) + ' end').encode()


def translated(x=0,y=0,z=0):
    result = list(IDENTITY); result[12:15] = [x,y,z]
    return result


@pytest.fixture
def animated_model(tmp_path):
    blob = bytearray()
    def span(values, kind='f', size=None):
        result = dict(offset=len(blob),count=4*len(values))
        blob.extend(struct.pack('<' + kind * len(values),*values))
        if size is not None:
            result['numComp'] = size
        return result
    attrs = dict(position=span([0,0,0,1,0,0,0,1,0],size=3),
                 normal=span([0,0,1],size=3),uv0=span([0,0,1,0,0,1],size=2),
                 jointWeights=span([.999,0,0,0, 1.999,0,0,0, .4995,1.4995,0,0],size=4))
    mesh = dict(vertexAttr=attrs,subMeshes=[dict(indices=dict(
        position=span([0,1,2],'I'),normal=span([0,0,0],'I'),uv0=span([0,1,2],'I'),
        jointWeights=span([0,1,2],'I')))])
    forward = dict(type='FILE_REF',params=dict(id='ani/wave.ani'))
    backward = dict(forward,forward=False)
    spin = dict(type='KEYFRAME',params=dict(origin=[0,0,0],keyframes=[
        dict(time=0,rot=[0,0,0]),dict(time=1000,rot=[0,0,360])]))
    pivot = dict(type='KEYFRAME',params=dict(origin=[1,0,0],keyframes=[
        dict(time=0,rot=[0,0,0]),dict(time=1000,rot=[0,0,90])]))
    slide = dict(type='KEYFRAME_MATRIX',params=dict(keyframes=[
        dict(time=0,transf=IDENTITY),dict(time=1000,transf=translated(x=1))]))
    fractional = dict(type='KEYFRAME_MATRIX',params=dict(keyframes=[
        dict(time=0,transf=IDENTITY),dict(time=1250,transf=translated(x=1))]))
    off = dict(type='KEYFRAME_MATRIX',params=dict(keyframes=[
        dict(time=0,transf=[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,1])]))
    tip = dict(name='tip_joint',transf=translated(x=1),animations=dict(wave=forward,undo=backward))
    skeleton = dict(name='root_joint',transf=IDENTITY,skin='msh/skin.msh',
                    skinMaterials=['mat/a.mtl'],children=[tip],animations=dict(turn=spin,pivot=pivot,slide=slide,off=off,fractional=fractional))
    model = dict(lods=[dict(node=dict(name='scene',transf=translated(z=2),children=[skeleton]))],version=2)
    material = dict(type='SKINNING_PHYS_NRML_MAP',params=dict(map_albedo=dict(
        fragmentSamplers=dict(albedoTex=dict(fileName='tex/color.png',type='TWOD')))))
    image = io.BytesIO();Image.new('RGBA',(2,2),'white').save(image,format='PNG')
    archive = tmp_path/'skin.zip'
    entries = {'skin/skin.mdl':resource(model), 'skin/msh/skin.msh':resource(mesh),
               'skin/msh/skin.msh.blob':bytes(blob), 'skin/mat/a.mtl':resource(material),
               'skin/mat/tex/color.png':image.getvalue(),
               'skin/ani/wave.ani':resource(dict(times=[0,1000],transfs=[IDENTITY,translated(y=1)]))}
    with zipfile.ZipFile(archive,'w') as z:
        for name,data in entries.items():
            z.writestr(name,data)
    return [dict(path=str(archive),prefix='characters')], '::/characters/skin/skin.mdl', tmp_path


def test_file_times_reverse_and_matrix_validation():
    files = {'::/a/test.ani':resource(dict(times=[0,250,1000],transfs=[IDENTITY,translated(x=1),translated(x=2)]))}
    track = normalize_track('::/a/a.mdl',dict(type='FILE_REF',params=dict(id='test.ani'),forward=False),files)
    assert track['times'] == [0,.75,1]
    assert [m[12] for m in track['values']] == [2,1,0]
    assert track['duration'] == 1


@pytest.mark.parametrize('times,matrices', [([],[]),([1],[IDENTITY]),([0,0],[IDENTITY,IDENTITY]),
    ([0,-1],[IDENTITY,IDENTITY]),([0,1],[IDENTITY]),([0],[[1]*16])])
def test_bad_animation_rejected(times, matrices):
    files = {'::/a/test.ani':resource(dict(times=times,transfs=matrices))}
    with pytest.raises(ValueError):
        normalize_track('::/a/a.mdl',dict(type='FILE_REF',params=dict(id='test.ani')),files)


def test_unknown_animation_and_nonboolean_forward_rejected():
    with pytest.raises(ValueError,match='Unsupported'):
        normalize_track('::/a/a.mdl',dict(type='CUSTOM'),{})
    with pytest.raises(ValueError,match='boolean'):
        normalize_track('::/a/a.mdl',dict(type='KEYFRAME',forward=1,params=dict(keyframes=[dict(time=0)])),{})


def test_packed_influences_and_invalid_weights():
    weights = skin_influences([[3.4995,4.4995,0,0],[2.999,0,0,0]],[10,11,12,13,14])
    assert weights[0][0] == pytest.approx([13,.5])
    assert weights[0][1] == pytest.approx([14,.5])
    assert weights[1] == [[12,1]]
    for packed in [[7.999,0,0,0],[0,0,0,0],[-.2,0,0,0],[.4,0,0,0]]:
        with pytest.raises(ValueError):
            skin_influences([packed],[0,1])


def test_skin_hierarchy_event_grouping_and_filters(animated_model):
    sources, model, _ = animated_model
    with Sources(sources) as mounted:
        files,missing = collect_dependencies(mounted,model)
    assert not missing
    scene = build_scene(model,files,None)
    assert {c['name'] for c in scene['clips']} == {'wave','undo','turn','pivot','slide','off','fractional'}
    assert scene['animationFPSByLOD'] == {0:60}
    skin = scene['nodes'][1]
    assert skin['joints'] == [1,2]
    assert skin['primitives'][0]['influences'][2][0][1] == pytest.approx(.5,abs=1e-5)
    selected = build_scene(model,files,None,animation_names=['wave'])
    assert [c['name'] for c in selected['clips']] == ['wave']
    assert build_scene(model,files,None,include_animations=False)['clips'] == []
    with pytest.raises(ValueError,match='Unknown animation'):
        build_scene(model,files,None,animation_names=['missing'])
    with pytest.raises(ValueError,match='animation_fps'):
        build_scene(model,files,None,animation_fps=0)


def test_fractional_endpoint_alignment():
    clips=[dict(lod=0,duration=1.25,tracks=[{}]),dict(lod=1,duration=1.333333,tracks=[{}])]
    assert aligned_rates(clips,[0,1],30)=={0:60,1:30}


def read_accessor(gltf, binary, index):
    """Small independent glTF 2.0 reader for the uncompressed Blender output."""
    import numpy as np
    accessor = gltf['accessors'][index]
    view = gltf['bufferViews'][accessor['bufferView']]
    dtype = {5121:'u1',5123:'<u2',5125:'<u4',5126:'<f4'}[accessor['componentType']]
    width = {'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4,'MAT4':16}[accessor['type']]
    item = np.dtype(dtype).itemsize
    start = view.get('byteOffset',0) + accessor.get('byteOffset',0)
    stride = view.get('byteStride',item * width)
    values = np.ndarray((accessor['count'],width),dtype=dtype,buffer=binary,offset=start,strides=(stride,item)).copy()
    if accessor.get('normalized'):
        values = values.astype(float)/np.iinfo(dtype).max
    return values


def quaternion_matrix(q):
    import numpy as np
    x,y,z,w = q / np.linalg.norm(q)
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w),0],
        [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w),0],
        [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y),0],[0,0,0,1]])


def evaluate_gltf(gltf_path, clip_name=None, time=0):
    import numpy as np
    gltf = json.loads(Path(gltf_path).read_text())
    binary = (Path(gltf_path).parent/gltf['buffers'][0]['uri']).read_bytes()
    channels = {}
    if clip_name is not None:
        clip = next(a for a in gltf['animations'] if a['name']==clip_name)
        for channel in clip['channels']:
            sampler = clip['samplers'][channel['sampler']]
            times = read_accessor(gltf,binary,sampler['input'])[:,0]
            values = read_accessor(gltf,binary,sampler['output'])
            end = min(int(np.searchsorted(times,time,side='right')),len(times)-1)
            begin = max(0,end-1)
            factor = float(np.clip((time-times[begin])/(times[end]-times[begin]),0,1)) if end!=begin else 0
            a,b = values[begin],values[end]
            if channel['target']['path']=='rotation':
                if np.dot(a,b)<0:b=-b
                dot = float(np.clip(np.dot(a,b),-1,1))
                angle = math.acos(dot)
                value = ((1-factor)*a+factor*b) if angle<1e-6 else (math.sin((1-factor)*angle)*a+math.sin(factor*angle)*b)/math.sin(angle)
            else:
                value = (1-factor)*a+factor*b
            channels[(channel['target']['node'],channel['target']['path'])]=value
    world = {}
    def visit(index,parent):
        node = gltf['nodes'][index]
        if 'matrix' in node:
            local=np.array(node['matrix']).reshape(4,4).T
        else:
            translation=np.eye(4);translation[:3,3]=channels.get((index,'translation'),node.get('translation',[0,0,0]))
            rotation=quaternion_matrix(np.asarray(channels.get((index,'rotation'),node.get('rotation',[0,0,0,1]))))
            scale=np.diag([*channels.get((index,'scale'),node.get('scale',[1,1,1])),1])
            local=translation@rotation@scale
        world[index]=parent@local
        for child in node.get('children',[]):visit(child,world[index])
    for index in gltf['scenes'][gltf.get('scene',0)]['nodes']:visit(index,np.eye(4))
    results=[]
    for index,node in enumerate(gltf['nodes']):
        if 'mesh' not in node:continue
        skin = gltf['skins'][node['skin']] if 'skin' in node else None
        inverse = read_accessor(gltf,binary,skin['inverseBindMatrices']) if skin else None
        for primitive in gltf['meshes'][node['mesh']]['primitives']:
            attrs = primitive['attributes']
            positions=read_accessor(gltf,binary,attrs['POSITION'])
            positions=np.column_stack([positions,np.ones(len(positions))])
            if skin:
                joints=read_accessor(gltf,binary,attrs['JOINTS_0'])
                weights=read_accessor(gltf,binary,attrs['WEIGHTS_0'])
                transformed=[]
                for position,js,ws in zip(positions,joints,weights):
                    transformed.append(sum(weight*(world[skin['joints'][int(joint)]]@inverse[int(joint)].reshape(4,4).T@position)
                                           for joint,weight in zip(js,ws)))
                results.append(np.asarray(transformed)[:,:3])
            else:
                results.append((world[index]@positions.T).T[:,:3])
    return results


def evaluate_assimp(path, clip_name, time):
    """Evaluate imported FBX/glTF channels and weighted vertices independently."""
    import assimp_py
    import numpy as np
    scene=assimp_py.import_file(str(path),0)
    clip=next(a for a in scene.animations if a.name==clip_name or a.name.endswith('|' + clip_name))
    channels={c.node_name:c for c in clip.channels}
    world,mesh_nodes={},{}
    def sample(times,values,width):
        times=np.asarray(times)/clip.ticks_per_second
        values=np.asarray(values).reshape(-1,width)
        end=min(int(np.searchsorted(times,time,side='right')),len(times)-1)
        begin=max(0,end-1)
        factor=float(np.clip((time-times[begin])/(times[end]-times[begin]),0,1)) if end!=begin else 0
        a,b=values[begin],values[end]
        if width==4:
            if np.dot(a,b)<0:b=-b
            angle=math.acos(float(np.clip(np.dot(a,b),-1,1)))
            return (1-factor)*a+factor*b if angle<1e-6 else (math.sin((1-factor)*angle)*a+math.sin(factor*angle)*b)/math.sin(angle)
        return (1-factor)*a+factor*b
    def visit(node,parent):
        local=np.array(node.transformation)
        if node.name in channels:
            c=channels[node.name]
            location=sample(c.position_key_times,c.position_key_values,3)
            rotation=sample(c.rotation_key_times,c.rotation_key_values,4)
            scale=sample(c.scaling_key_times,c.scaling_key_values,3)
            translation=np.eye(4);translation[:3,3]=location
            local=translation@quaternion_matrix(rotation)@np.diag([*scale,1])
        world[node.name]=parent@local
        for index in node.mesh_indices:mesh_nodes[index]=world[node.name]
        for child in node.children:visit(child,world[node.name])
    visit(scene.root_node,np.eye(4))
    result=[]
    for index,mesh in enumerate(scene.meshes):
        vertices=np.asarray(mesh.vertices).reshape(-1,3)
        vertices=np.column_stack([vertices,np.ones(len(vertices))])
        posed=np.zeros_like(vertices)
        if not mesh.bones:
            posed=(mesh_nodes[index]@vertices.T).T
        else:
            for bone in mesh.bones:
                if not bone.num_weights:continue
                ids=np.asarray(bone.weight_vertex_ids)
                weights=np.asarray(bone.weights)
                if not len(ids):continue
                posed[ids]+=((world[bone.name]@np.asarray(bone.offset_matrix)@vertices[ids].T).T)*weights[:,None]
        result.append(posed[:,:3]/(100 if str(path).endswith('.fbx') else 1))
    return result


@pytest.mark.skipif(not os.environ.get('TF3_MCP_BLENDER'),reason='Requires Blender and export-test extras')
def test_animated_skin_roundtrip_poses_and_formats(animated_model):
    import assimp_py
    import numpy as np
    sources, model, root = animated_model
    report = export_model(sources,model,root/'animated')
    expected_names = {'wave','undo','turn','pivot','slide','off','fractional'}
    assert {c['name'] for c in report['animations']['clips']} == expected_names
    assert report['animations']['skinnedNodes'] == 1
    for format_name in ('fbx','gltf','glb'):
        scene=assimp_py.import_file(str(root/'animated/converted'/('lod_0.'+format_name)),0)
        assert scene.num_animations==7
        assert all(any(name in a.name for a in scene.animations) for name in expected_names)
        assert scene.meshes[0].num_bones>=2
        for clip in scene.animations:
            duration=clip.duration/clip.ticks_per_second
            expected_duration = 1/60 if 'off' in clip.name else 1.25 if 'fractional' in clip.name else 1
            assert duration==pytest.approx(expected_duration,abs=1e-4)
    path=root/'animated/converted/lod_0.gltf'
    base=np.array([[0,2,0],[1,2,0],[0,2,-1]],dtype=float)
    assert np.allclose(evaluate_gltf(path)[0],base,atol=2e-5)
    for time in (0,.25,.5,1):
        wave=base.copy();wave[1,2]-=time;wave[2,2]-=time*.5
        assert np.allclose(evaluate_gltf(path,'wave',time)[0],wave,atol=2e-5)
        for ext in ('fbx','gltf','glb'):
            imported=evaluate_assimp(path.with_suffix('.'+ext),'wave',time)[0]
            assert np.allclose(imported,wave,atol=2e-5), (ext,time,imported,wave)
        undo=base.copy();undo[1,2]-=1-time;undo[2,2]-=(1-time)*.5
        assert np.allclose(evaluate_gltf(path,'undo',time)[0],undo,atol=2e-5)
        for ext in ('fbx','gltf','glb'):
            assert np.allclose(evaluate_assimp(path.with_suffix('.'+ext),'undo',time)[0],undo,atol=2e-5)
        slide=base.copy();slide[:,0]+=time
        assert np.allclose(evaluate_gltf(path,'slide',time)[0],slide,atol=2e-5)
    # Unwrapped 360-degree rotation survives conversion: quarter-cycle is 90deg.
    turned=np.array([[0,2,0],[0,2,-1],[-1,2,0]],dtype=float)
    assert np.allclose(evaluate_gltf(path,'turn',.25)[0],turned,atol=2e-5)
    assert np.allclose(evaluate_gltf(path,'off',0)[0],[[0,2,0]]*3,atol=2e-5)
    for ext in ('fbx','gltf','glb'):
        assert np.allclose(evaluate_assimp(path.with_suffix('.'+ext),'turn',.25)[0],turned,atol=2e-5)
        fractional=base.copy();fractional[:,0]+=1
        assert np.allclose(evaluate_assimp(path.with_suffix('.'+ext),'fractional',1.25)[0],fractional,atol=2e-5)
        pivoted=np.array([[1,2,1],[1,2,0],[0,2,1]],dtype=float)
        assert np.allclose(evaluate_assimp(path.with_suffix('.'+ext),'pivot',1)[0],pivoted,atol=2e-5)
        assert np.allclose(evaluate_assimp(path.with_suffix('.'+ext),'off',0)[0],[[0,2,0]]*3,atol=2e-5)


@pytest.mark.skipif(not os.environ.get('TF3_MCP_BLENDER'),reason='Requires Blender')
def test_explicit_static_export_and_obj_rest_pose(animated_model):
    import assimp_py
    import numpy as np
    sources,model,root=animated_model
    result=export_model(sources,model,root/'static',formats=['obj','gltf'],include_animations=False)
    assert result['animations']['clips']==[]
    scene=assimp_py.import_file(str(root/'static/converted/lod_0.gltf'),0)
    assert scene.num_animations==0
    obj=assimp_py.import_file(str(root/'static/converted/lod_0.obj'),assimp_py.Process_PreTransformVertices)
    assert np.allclose(np.asarray(obj.meshes[0].vertices).reshape(-1,3),[[0,0,2],[1,0,2],[0,1,2]],atol=1e-5)
    # Native animation files are still present when conversion was disabled.
    assert any(f['resource'].endswith('wave.ani') for f in result['sourceFiles'])
