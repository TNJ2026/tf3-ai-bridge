"""Read declarative TF3 resource tables without executing Lua code.

Intentionally rejects require(), expressions and imperative model generators.
Those files can still be copied verbatim by the native resource exporter.
"""
from __future__ import annotations

import math
import re


class ResourceSyntaxError(ValueError):
    pass


TOKEN = re.compile(
    r'\s+|--\[(=*)\[.*?\]\1\]|--[^\n]*|'
    r'(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|'
    r'(?P<number>(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?))|'
    r'(?P<name>[A-Za-z_][A-Za-z_0-9]*)|(?P<punct>[^\s])', re.S)


def tokens(source):
    result = []
    for match in TOKEN.finditer(source.lstrip('\ufeff')):
        if match.lastgroup:
            result.append((match.lastgroup, match.group()))
    return result


def string_value(token):
    body = token[1:-1]
    def escape(m):
        value = m[1]
        if value.isdigit():
            return chr(int(value, 10))
        if value.startswith('x'):
            return chr(int(value[1:], 16))
        return {'n': '\n', 'r': '\r', 't': '\t', 'a': '\a', 'b': '\b',
                'f': '\f', 'v': '\v', '\\': '\\', '"': '"', "'": "'"}.get(value, value)
    return re.sub(r'\\(\d{1,3}|x[0-9a-fA-F]{2}|.)', escape, body, flags=re.S)


def resource_strings(source):
    return [string_value(v) for kind, v in tokens(source) if kind == 'string']


def parse_resource(source):
    items = tokens(source)
    position = 0

    def peek(offset=0):
        return items[position + offset][1] if position + offset < len(items) else None

    def take(expected=None):
        nonlocal position
        if position >= len(items):
            raise ResourceSyntaxError('Unexpected end of declarative resource')
        token = items[position]
        if expected is not None and token[1] != expected:
            raise ResourceSyntaxError(f'Expected {expected!r}, got {token[1]!r}; executable Lua is unsupported')
        position += 1
        return token

    def value(depth=0):
        if depth > 128:
            raise ResourceSyntaxError('Resource table nesting exceeds 128')
        kind, text = take()
        if text == '{':
            fields, index = {}, 1
            while peek() != '}':
                if peek() == '[':
                    take('['); key = value(depth + 1); take(']'); take('=')
                elif position + 1 < len(items) and items[position][0] == 'name' and peek(1) == '=':
                    key = take()[1]; take('=')
                else:
                    key = index; index += 1
                if not isinstance(key, (int, str)) or isinstance(key, bool):
                    raise ResourceSyntaxError('Only integer and string table keys are supported')
                if key in fields:
                    raise ResourceSyntaxError('Duplicate resource table key')
                fields[key] = value(depth + 1)
                if peek() in (',', ';'):
                    take()
                elif peek() != '}':
                    raise ResourceSyntaxError('Expected table separator')
            take('}')
            if fields and set(fields) == set(range(1, len(fields) + 1)):
                return [fields[i] for i in range(1, len(fields) + 1)]
            return fields
        if kind == 'string':
            return string_value(text)
        if kind == 'number' or text in ('-', '+'):
            number = take()[1] if text in ('-', '+') else text
            try:
                result = float(number) if any(x in number.lower() for x in ('.', 'e')) and not number.lower().startswith('0x') else int(number, 0 if number.lower().startswith('0x') else 10)
                result = -result if text == '-' else result
            except ValueError as exc:
                raise ResourceSyntaxError('Invalid numeric literal') from exc
            if not math.isfinite(result):
                raise ResourceSyntaxError('Non-finite resource number')
            return result
        if text in ('true', 'false', 'nil'):
            return {'true': True, 'false': False, 'nil': None}[text]
        if text == '_':
            take('('); translated = value(depth + 1); take(')')
            if not isinstance(translated, str):
                raise ResourceSyntaxError('Translation requires a literal string')
            return translated
        raise ResourceSyntaxError(f'Unsupported Lua token {text!r}; resource code is never executed')

    for part in ('function', 'data', '(', ')', 'return'):
        take(part)
    result = value()
    take('end')
    if peek() == ';':
        take(';')
    if position != len(items) or not isinstance(result, dict):
        raise ResourceSyntaxError('Expected exactly one data() table function')
    return result


def array(value):
    if value == {}:
        return []
    if not isinstance(value, list):
        raise ValueError('Expected a contiguous resource array')
    return value
