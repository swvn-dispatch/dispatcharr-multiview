"""Plugin-page layout editing, preserving the existing settings format."""
import re

from . import config, layouts

_LAYOUT_ID = re.compile(r"^[0-9a-f]{8}$")
_FIELD_ID = re.compile(r"^multiview_([0-9a-f]{8})_")


def list_layouts(context):
    settings = config.load_settings()
    fields = config.build_plugin_fields(settings, context['data_dir'], dashboard=True)
    grouped = {key: [] for key in settings.get('multiview_order', [])}
    values = {}
    for field in fields:
        key = field.get('id', '')
        match = _FIELD_ID.match(key)
        if match and match.group(1) in grouped and field.get('type') in ('string', 'text', 'number', 'select'):
            grouped[match.group(1)].append(field)
            values[key] = settings.get(key, field.get('default'))
    previews = {}
    targets = {}
    registry = settings.get('multiview_custom_layouts', {})
    if not isinstance(registry, dict):
        registry = {}
    for layout_id, layout_fields in grouped.items():
        count = settings.get(f'multiview_{layout_id}_channel_count', 4)
        count = count if type(count) is int and 1 <= count <= 9 else 4
        try:
            from .server import _layout_channels
            channels = _layout_channels(settings, layout_id, count)
            targets[layout_id] = [{'name': ch.name, 'logo_id': ch.logo_id} for ch in channels]
        except Exception:
            targets[layout_id] = []
        preview_count = len(targets[layout_id]) if len(targets[layout_id]) >= 2 else count
        style_field = next((field for field in layout_fields if field['id'] == f'multiview_{layout_id}_layout'), None)
        previews[layout_id] = {}
        for option in (style_field or {}).get('options', []):
            style = option['value']
            try:
                fallback = False
                if style.startswith('custom:'):
                    elements = (registry.get(style[7:]) or {}).get('elements')
                    fallback = not elements or not layouts._resolve_elements(elements, preview_count, 1920, 1080)
                rects = layouts.tile_rects(style, preview_count, 1920, 1080, registry)
                previews[layout_id][style] = {
                    'tiles': [[x / 1920, y / 1080, w / 1920, h / 1080] for x, y, w, h, *_ in rects],
                    'fallback': fallback,
                }
            except (TypeError, ValueError, KeyError, IndexError):
                previews[layout_id][style] = None
    row_ids = {layout_id: [row.get('_row_id') for row in settings.get(f'multiview_{layout_id}_channels', [])]
               for layout_id in grouped}
    return {'order': list(grouped), 'fields': grouped, 'values': values, 'previews': previews, 'row_ids': row_ids, 'targets': targets}


def edit_layout(params, context):
    if not isinstance(params, dict):
        raise ValueError('Invalid layout request')
    operation = params.get('operation')
    layout_id = params.get('layout')
    if operation not in ('add', 'remove', 'move', 'set', 'move_channel', 'add_channel', 'remove_channel'):
        raise ValueError('Unknown layout operation')
    if operation != 'add' and (not isinstance(layout_id, str) or not _LAYOUT_ID.fullmatch(layout_id)):
        raise ValueError('Invalid layout ID')
    created = []

    def make_updates(settings):
        order = list(settings.get('multiview_order', []))
        if operation == 'add':
            if len(order) >= 100:
                raise ValueError('Too many layouts')
            new_id = config._new_layout_id()
            while new_id in order:
                new_id = config._new_layout_id()
            created.append(new_id)
            return {'multiview_order': [*order, new_id],
                    f'multiview_{new_id}_name': f'Multiview {len(order) + 1}',
                    f'multiview_{new_id}_layout': 'auto',
                    f'multiview_{new_id}_selector_type': 'classic',
                    f'multiview_{new_id}_channel_count': 4,
                    f'multiview_{new_id}_epg_source_mode': 'dummy'}
        if layout_id not in order:
            raise ValueError('Unknown layout')
        if operation == 'remove':
            if len(order) <= 1:
                raise ValueError('At least one layout is required')
            order.remove(layout_id)
            return {'multiview_order': order, **{key: None for key in settings if key.startswith(f'multiview_{layout_id}_')}}
        if operation == 'move':
            step = params.get('step')
            if type(step) is not int or step not in (-1, 1):
                raise ValueError('Invalid move')
            index = order.index(layout_id)
            target = index + step
            if 0 <= target < len(order):
                order[index], order[target] = order[target], order[index]
            return {'multiview_order': order}
        if operation in ('add_channel', 'remove_channel', 'move_channel'):
            index, step = params.get('index'), params.get('step')
            count = settings.get(f'multiview_{layout_id}_channel_count', 4)
            if settings.get(f'multiview_{layout_id}_selector_type', 'classic') != 'classic' or type(count) is not int:
                raise ValueError('Channel rows are not available for this layout')
            key = f'multiview_{layout_id}_channels'
            rows = list(settings.get(key, []))
            if len(rows) != count:
                raise ValueError('Channel rows changed; refresh and try again')
            if operation == 'add_channel':
                if len(rows) >= 9:
                    raise ValueError('A layout can have at most 9 channels')
                return {key: [*rows, {'channel': '_none'}]}
            if type(index) is not int or not 1 <= index <= count:
                raise ValueError('Invalid channel row')
            row_id = params.get('row_id')
            if (operation == 'remove_channel' or row_id is not None) and (
                not isinstance(row_id, str) or rows[index - 1].get('_row_id') != row_id
            ):
                raise ValueError('Channel rows changed; refresh and try again')
            if operation == 'remove_channel':
                if count <= 2:
                    raise ValueError('A layout needs at least 2 channels')
                return {key: rows[:index - 1] + rows[index:]}
            if type(step) is not int or step not in (-1, 1) or not 1 <= index + step <= count:
                raise ValueError('Invalid channel move')
            first, second = index - 1, index + step - 1
            rows[first], rows[second] = rows[second], rows[first]
            return {key: rows}
        key, value = params.get('field'), params.get('value')
        if not isinstance(key, str) or not key.startswith(f'multiview_{layout_id}_'):
            raise ValueError('Invalid layout field')
        row_match = re.fullmatch(rf'multiview_{layout_id}_channel_(\d+)', key)
        if row_match and params.get('row_id') is not None:
            rows = settings.get(f'multiview_{layout_id}_channels', [])
            row_index = int(row_match.group(1)) - 1
            if not 0 <= row_index < len(rows) or rows[row_index].get('_row_id') != params['row_id']:
                raise ValueError('Channel rows changed; refresh and try again')
        fields = config.build_plugin_fields(settings, context['data_dir'], dashboard=True)
        field = next((item for item in fields if item.get('id') == key and item.get('type') in ('string', 'text', 'number', 'select')), None)
        if not field:
            raise ValueError('Unknown or unavailable layout field')
        if field['type'] == 'number':
            if type(value) is not int or not field.get('min', 0) <= value <= field.get('max', 100):
                raise ValueError('Invalid number')
        elif not isinstance(value, str) or len(value) > 4096:
            raise ValueError('Invalid value')
        elif field['type'] == 'select' and value not in {str(item.get('value')) for item in field.get('options', [])}:
            raise ValueError('Invalid option')
        return {key: value}

    config.update_settings_transaction(make_updates)
    result = {'status': 'ok'}
    if created:
        result['layout'] = created[0]
    if operation in ('add', 'remove', 'move'):
        try:
            context['dispatch_task']('generate_m3u', {})
        except Exception:
            context['logger'].exception('Layout changed but M3U refresh could not be queued')
            result.update(status='partial', message='Layout saved, but M3U refresh could not be queued. Run Regenerate M3U & EPG.')
    return result
