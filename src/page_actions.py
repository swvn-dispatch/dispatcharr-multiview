"""Narrow actions used by the sandboxed Multiview pages."""
import http.client
import json
import re

from . import config, layout_editor, transfer


def run(action, params, context):
    if not isinstance(params, dict):
        raise ValueError('Expected an object')
    if action == 'styles.list':
        settings = config.load_settings()
        return {'styles': settings.get('multiview_custom_layouts', {}), 'style_order': settings.get('multiview_custom_layouts_order', [])}
    if action == 'styles.import':
        return transfer.import_styles(params.get('styles'), context)
    if action == 'backup.export':
        return transfer.export_backup()
    if action == 'backup.restore':
        return transfer.restore_backup(params.get('backup'), context)
    if action == 'layouts.list':
        return layout_editor.list_layouts(context)
    if action == 'layouts.edit':
        result = layout_editor.edit_layout(params, context)
        if params.get('operation') == 'remove':
            try:
                run('streams.command', {'command': 'reload', 'layout': params['layout']}, context)
            except Exception:
                context['logger'].warning('Could not stop removed layout %s', params['layout'])
        return result
    if action == 'styles.edit':
        return transfer.edit_style(params, context)
    if action in ('streams.list', 'streams.command'):
        command = {'command': 'list'} if action == 'streams.list' else {'command': params.get('command'), 'layout': params.get('layout'), 'channel': params.get('channel')}
        if action == 'streams.command' and (command['command'] not in ('reload', 'reconnect') or not isinstance(command['layout'], str) or not re.fullmatch(r'[0-9a-f]{8}', command['layout'])):
            raise ValueError('Invalid stream command')
        conn = http.client.HTTPConnection('127.0.0.1', 9292, timeout=5)
        try:
            conn.request('POST', '/internal/page-streams', body=json.dumps(command), headers={'Content-Type': 'application/json'})
            response = conn.getresponse()
            result = json.loads(response.read(1024 * 1024))
            if response.status != 200:
                raise ValueError('Stream service rejected the request')
            if action == 'streams.list':
                settings = config.load_settings()
                order = settings.get('multiview_order', [])
                positions = {layout_id: index + 1 for index, layout_id in enumerate(order)}
                for stream in result.get('active', []):
                    layout_id = stream.get('n')
                    name = settings.get(f'multiview_{layout_id}_name')
                    stream['name'] = name if isinstance(name, str) and name.strip() else (
                        f'Multiview {positions[layout_id]}' if layout_id in positions else 'Unknown layout'
                    )
            return result
        finally:
            conn.close()
    raise ValueError('Unknown page action')
