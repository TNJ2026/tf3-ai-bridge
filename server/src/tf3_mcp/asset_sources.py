"""Explicit, read-only directory/ZIP mounts for native TF3 resources."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
from pathlib import Path, PurePosixPath
import posixpath
import zipfile

MAX_FILE = 128 * 1024 * 1024
MAX_TOTAL = 1024 * 1024 * 1024
MAX_FILES = 4096
TEXTURES = {'.dds', '.tga', '.png', '.jpg', '.jpeg', '.bmp'}
REFERENCES = TEXTURES | {'.mdl', '.msh', '.mtl', '.ani', '.grp', '.wav', '.ogg', '.snd', '.trf', '.lua', '.tl', '.script'}


def safe_path(value):
    if not isinstance(value, str) or not value or '\\' in value or '\x00' in value or ':' in value:
        raise ValueError('Invalid resource path')
    path = PurePosixPath(value)
    if path.is_absolute() or '..' in path.parts or value.endswith('/'):
        raise ValueError('Resource paths must stay within their content root')
    return path.as_posix()


def resource_key(namespace, path):
    if not isinstance(namespace, str) or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in namespace):
        raise ValueError('Invalid resource namespace')
    return namespace + '::/' + safe_path(path)


def split_resource(resource):
    if not isinstance(resource, str) or resource.count('::/') != 1:
        raise ValueError('Use a fully qualified resource, e.g. ::/vehicle/truck/x/x.mdl')
    namespace, path = resource.split('::/', 1)
    resource_key(namespace, path)
    return namespace, safe_path(path)


def resolve_reference(owner, reference):
    namespace, path = split_resource(owner)
    if '::/' in reference:
        split_resource(reference)
        return reference
    if reference.startswith('/'):
        return resource_key(namespace, reference[1:])
    # Relative ../ is valid only when the final path stays inside the mount.
    combined = posixpath.normpath(posixpath.join(posixpath.dirname(path), reference))
    return resource_key(namespace, combined)


class Sources:
    def __init__(self, sources):
        if not isinstance(sources, list) or not 1 <= len(sources) <= 4096:
            raise ValueError('Provide 1-4096 explicit resource sources')
        self.stack = ExitStack()
        self.mounts = []
        try:
            for item in sources:
                if not isinstance(item, dict) or set(item) - {'path', 'namespace', 'prefix'}:
                    raise ValueError('Source fields are path, namespace, prefix')
                path = Path(item['path']).resolve(strict=True)
                namespace = item.get('namespace', '')
                prefix = item.get('prefix', '').strip('/')
                resource_key(namespace, (prefix + '/' if prefix else '') + 'check')
                archive = self.stack.enter_context(zipfile.ZipFile(path)) if path.is_file() else None
                names = {}
                folded_names = set()
                if archive:
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        name = safe_path(info.orig_filename)
                        if name.casefold() in folded_names:
                            raise ValueError(f'Duplicate archive entry: {name}')
                        names[name] = info
                        folded_names.add(name.casefold())
                self.mounts.append(dict(path=path, namespace=namespace, prefix=prefix,
                                        archive=archive, names=names))
        except BaseException:
            self.stack.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stack.close()

    def read(self, resource):
        namespace, path = split_resource(resource)
        matches = []
        for mount in self.mounts:
            if mount['namespace'] != namespace:
                continue
            prefix = mount['prefix']
            if prefix and not path.startswith(prefix + '/'):
                continue
            name = path[len(prefix) + 1:] if prefix else path
            if mount['archive']:
                info = mount['names'].get(name)
                if info:
                    if info.file_size > MAX_FILE:
                        raise ValueError(f'Resource exceeds 128 MiB: {resource}')
                    matches.append((mount, info))
            else:
                candidate = (mount['path'] / name).resolve()
                if not candidate.is_relative_to(mount['path']):
                    raise ValueError('Source symlink escapes its content root')
                if candidate.is_file():
                    if candidate.stat().st_size > MAX_FILE:
                        raise ValueError(f'Resource exceeds 128 MiB: {resource}')
                    matches.append((mount, candidate))
        if not matches:
            raise FileNotFoundError(f'Missing dependency: {resource}')
        if len(matches) != 1:
            raise ValueError(f'Ambiguous resource in multiple sources: {resource}')
        mount, item = matches[0]
        data = mount['archive'].read(item) if mount['archive'] else item.read_bytes()
        if len(data) > MAX_FILE:
            raise ValueError('Resource grew beyond file limit')
        return data

    def catalog(self, kind='model', search='', offset=0, limit=100):
        extensions = {'model': {'.mdl'}, 'texture': TEXTURES,
                      'material': {'.mtl'}, 'mesh': {'.msh'}, 'all': REFERENCES}
        if kind not in extensions or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError('Invalid catalog kind or pagination (limit 1-500)')
        found = {}
        for mount in self.mounts:
            names = mount['names'] if mount['archive'] else (
                p.relative_to(mount['path']).as_posix() for p in mount['path'].rglob('*') if p.is_file())
            for name in names:
                if PurePosixPath(name).suffix.lower() not in extensions[kind]:
                    continue
                key = resource_key(mount['namespace'], '/'.join(filter(None, [mount['prefix'], name])))
                if search.casefold() in key.casefold():
                    found.setdefault(key, []).append(str(mount['path']))
        rows = [dict(resource=key, sources=value, ambiguous=len(value) > 1)
                for key, value in sorted(found.items())]
        return dict(total=len(rows), offset=offset, resources=rows[offset:offset + limit],
                    complete=offset + limit >= len(rows))

    def resolve_script(self, owner, reference):
        """Resolve native script entry points, including Teal and basename lookup.

        A basename must be unique in the explicit mounts. We never guess game
        load order when more than one script has that name.
        """
        if '::/' in reference or '/' in reference:
            base = resolve_reference(owner, reference)
            candidates = [base, base + '.lua', base + '.tl']
        else:
            namespace = split_resource(owner)[0]
            candidates = []
            for mount in self.mounts:
                if mount['namespace'] != namespace:
                    continue
                names = mount['names'] if mount['archive'] else (
                    p.relative_to(mount['path']).as_posix() for p in mount['path'].rglob(reference + '.*') if p.is_file())
                for name in names:
                    if PurePosixPath(name).name in (reference, reference + '.lua', reference + '.tl'):
                        candidates.append(resource_key(namespace, '/'.join(filter(None, [mount['prefix'], name]))))
        found = []
        for candidate in set(candidates):
            try:
                self.read(candidate)
                found.append(candidate)
            except FileNotFoundError:
                pass
        if not found:
            raise FileNotFoundError(f'Missing script dependency: {reference}')
        if len(found) != 1:
            raise ValueError(f'Ambiguous script entry point: {reference}')
        return found[0]


def discover_sources(content_root, namespace=''):
    """Map the native content layout, where foo/bar.zip mounts at foo/."""
    root = Path(content_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('content_root must be a content directory')
    sources = [dict(path=str(root), namespace=namespace, prefix='')]
    for archive in sorted(root.rglob('*.zip')):
        sources.append(dict(path=str(archive), namespace=namespace,
                            prefix='' if archive.parent == root else archive.parent.relative_to(root).as_posix()))
    return dict(sources=sources, precedence='Ambiguous resource paths are rejected; provide explicit mounts to disambiguate')


def file_record(resource, data, path):
    return dict(resource=resource, path=path, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
