"""Repair JSON punctuation only; never invent or alter a model's leaf values."""
import json
import re
from decimal import Decimal

from json_repair import repair_json

TOKEN = re.compile(r'"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"|-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null')


def leaves(text):
    values = []
    index = 0
    while index < len(text):
        if text[index] in ' \t\r\n{}[],:':
            index += 1
            continue
        match = TOKEN.match(text, index)
        if not match:
            raise ValueError('JSON contains an incomplete or unquoted value')
        token = match.group()
        if token.startswith('"'): values.append(('text', json.loads(token)))
        elif token in ('true', 'false', 'null'): values.append(('literal', token))
        else: values.append(('number', Decimal(token)))
        index = match.end()
    return values


def loads(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            # Some providers emit literal line breaks inside quoted strings.
            # This accepts the original string verbatim; it invents no values.
            return json.loads(text, strict=False)
        except json.JSONDecodeError:
            pass
        original = leaves(text)
        repaired = repair_json(text, return_objects=False, skip_json_loads=True, ensure_ascii=False)
        if leaves(repaired) != original:
            raise ValueError('JSON repair would change content')
        return json.loads(repaired)
