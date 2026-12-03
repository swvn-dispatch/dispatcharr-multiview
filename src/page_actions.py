"""Narrow actions used by the sandboxed Multiview pages."""
import http.client
import json
import math
import re
import secrets

from . import config


def run(action, params, context):
    if not isinstance(params, dict):
        raise ValueError('Expected an object')
    if action == 'page_data':
        settings = config.load_settings()
        return {'styles': settings.get('multiview_custom_layouts', {}), 'style_order': settings.get('multiview_custom_layouts_order', [])}
    if action == 'page_style':
        settings = config.load_settings()
        styles = dict(settings.get('multiview_custom_layouts') or {})
        order = list(settings.get('multiview_custom_layouts_order') or styles)
        operation = params.get('operation')
        if operation == 'add':
            if len(styles) >= 100:
                raise ValueError('Too many styles')
            style_id = secrets.token_hex(4)
            while style_id in styles:
                style_id = secrets.token_hex(4)
            styles[style_id] = {'name': 'New Style', 'elements': []}
            order.append(style_id)
        elif operation in ('save', 'remove'):
            style_id = params.get('id')
            if not isinstance(style_id, str) or style_id not in styles:
                raise ValueError('Unknown style')
            if operation == 'remove':
                styles.pop(style_id)
                order = [key for key in order if key != style_id]
            else:
                name, elements = params.get('name'), params.get('elements')
                if not isinstance(name, str) or not name.strip() or len(name) > 100 or not isinstance(elements, list) or len(elements) > 50:
                    raise ValueError('Invalid style')
                clean = []
                for element in elements:
                    if not isinstance(element, dict) or element.get('type') not in ('static', 'row', 'grid'):
                        raise ValueError('Invalid element')
                    item = {key: element[key] for key in ('id', 'type', 'x', 'y', 'w', 'h', 'valign', 'halign', 'direction', 'max') if key in element}
                    if not isinstance(item.get('id'), str) or len(item['id']) > 64:
                        raise ValueError('Invalid element ID')
                    for key in ('x', 'y', 'w', 'h'):
                        value = item.get(key)
                        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
                            raise ValueError('Invalid geometry')
                    if not item['w'] or not item['h'] or item['x'] + item['w'] > 1.000001 or item['y'] + item['h'] > 1.000001:
                        raise ValueError('Element must fit inside the canvas')
                    if item.get('valign', 'center') not in ('top', 'center', 'bottom') or item.get('halign', 'center') not in ('left', 'center', 'right') or item.get('direction', 'horizontal') not in ('horizontal', 'vertical'):
                        raise ValueError('Invalid element alignment')
                    if item.get('max') is not None and (type(item['max']) is not int or not 1 <= item['max'] <= 100):
                        raise ValueError('Invalid element maximum')
                    clean.append(item)
                styles[style_id] = {**styles[style_id], 'name': name.strip(), 'elements': clean}
        else:
            raise ValueError('Unknown style operation')
        config.update_settings({'multiview_custom_layouts': styles, 'multiview_custom_layouts_order': order})
        return {'status': 'ok', 'id': style_id, '_dispatcharr': {'refresh': 'ui'}}
    if action in ('page_streams', 'page_stream_command'):
        command = {'command': 'list'} if action == 'page_streams' else {'command': params.get('command'), 'layout': params.get('layout'), 'channel': params.get('channel')}
        if action == 'page_stream_command' and (command['command'] not in ('reload', 'reconnect') or not isinstance(command['layout'], str) or not re.fullmatch(r'[0-9a-f]{8}', command['layout'])):
            raise ValueError('Invalid stream command')
        conn = http.client.HTTPConnection('127.0.0.1', 9292, timeout=5)
        try:
            conn.request('POST', '/internal/page-streams', body=json.dumps(command), headers={'Content-Type': 'application/json'})
            response = conn.getresponse()
            result = json.loads(response.read(1024 * 1024))
            if response.status != 200:
                raise ValueError('Stream service rejected the request')
            return result
        finally:
            conn.close()
    raise ValueError('Unknown page action')
