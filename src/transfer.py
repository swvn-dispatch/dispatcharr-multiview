"""Validated settings backup and custom style import/export operations."""
import copy
import math
import re

from . import config, storage

_LAYOUT_KEY = re.compile(r'^multiview_([0-9a-f]{8})_(.+)$')
_SUFFIX = re.compile(r'^[a-z][a-z0-9_]{0,100}$')


def _styles(value, data_dir, *, importing_style=False):
    if not isinstance(value, dict) or len(value) > 100:
        raise ValueError('Invalid custom style registry')
    result = copy.deepcopy(value)
    for style_id, style in result.items():
        if not isinstance(style_id, str) or not style_id or len(style_id) > 128 or any(ch in style_id for ch in ('/', '\\', '\x00', ':')):
            raise ValueError('Invalid custom style ID')
        if not isinstance(style, dict) or not isinstance(style.get('elements'), list) or len(style['elements']) > 50:
            raise ValueError('Invalid custom style')
        if style.get('name') is not None and (not isinstance(style['name'], str) or len(style['name']) > 100):
            raise ValueError('Invalid custom style name')
        if style.get('background_image_data') or style.get('background_image_filename'):
            raise ValueError('Embedded background images are not supported by this editor')
        if style.get('background_image'):
            if importing_style:
                raise ValueError('Style imports cannot include background image references')
            storage.background_path(data_dir, style['background_image'])
        for element in style['elements']:
            if not isinstance(element, dict) or element.get('type') not in ('static', 'row', 'grid'):
                raise ValueError('Invalid custom style element')
            for key in ('x', 'y', 'w', 'h'):
                value = element.get(key)
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError('Invalid custom style geometry')
            if element['w'] <= 0 or element['h'] <= 0 or element['x'] + element['w'] > 1.000001 or element['y'] + element['h'] > 1.000001:
                raise ValueError('Custom style element must fit inside the canvas')
            if element.get('valign', 'center') not in ('top', 'center', 'bottom') or element.get('halign', 'center') not in ('left', 'center', 'right'):
                raise ValueError('Invalid custom style alignment')
            if element.get('direction', 'horizontal') not in ('horizontal', 'vertical'):
                raise ValueError('Invalid custom style direction')
            if element.get('max') is not None and (type(element['max']) is not int or not 1 <= element['max'] <= 100):
                raise ValueError('Invalid custom style maximum')
            if element.get('lockAspect') is not None and type(element['lockAspect']) is not bool:
                raise ValueError('Invalid custom style aspect lock')
            if element.get('name') is not None and (not isinstance(element['name'], str) or len(element['name']) > 100):
                raise ValueError('Invalid custom style element name')
            if importing_style or not isinstance(element.get('id'), str) or not element['id']:
                element['id'] = config.secrets.token_hex(4)
            if len(element['id']) > 64:
                raise ValueError('Invalid custom style element ID')
    return result


def export_backup():
    settings = config.load_settings()
    order = settings.get('multiview_order', [])
    layouts = []
    for layout_id in order:
        item = {'id': layout_id}
        prefix = f'multiview_{layout_id}_'
        channels = []
        for key, value in settings.items():
            if not key.startswith(prefix):
                continue
            suffix = key[len(prefix):]
            channel = re.fullmatch(r'channel_(\d+)', suffix)
            if channel:
                index = int(channel.group(1))
                while len(channels) < index:
                    channels.append(None)
                channels[index - 1] = value
            elif suffix not in ('channels', 'channel_audio_anchor'):
                item[suffix] = value
        if channels:
            item['channels'] = channels
        layouts.append(item)
    omitted = {'multiview_order', 'multiview_count', 'multiview_custom_layouts', 'multiview_custom_layouts_order',
               'multiview_pre_migration_backup', 'multiview_pre_reconcile_backup', 'multiview_pre_channel_table_backup'}
    global_settings = {key: value for key, value in settings.items() if key not in omitted and not _LAYOUT_KEY.match(key)}
    registry = settings.get('multiview_custom_layouts', {})
    ordered = {key: registry[key] for key in settings.get('multiview_custom_layouts_order', list(registry)) if key in registry}
    try:
        import version
        dispatcharr_version = getattr(version, '__version__', '')
    except ImportError:
        dispatcharr_version = ''
    return {'global': global_settings, 'layouts': layouts, 'custom_styles': ordered,
            'plugin_version': config.PLUGIN_CONFIG.get('version', ''), 'dispatcharr_version': dispatcharr_version}


def _decode_backup(backup, context):
    if not isinstance(backup, dict):
        raise ValueError('Backup must be an object')
    if isinstance(backup.get('layouts'), list):
        entries = backup['layouts']
        global_settings = backup.get('global', {})
        styles = backup.get('custom_styles', {})
    else:
        order = backup.get('multiview_order')
        if not isinstance(order, list) or any(not isinstance(item, str) or not re.fullmatch(r'[0-9a-f]{8}', item) for item in order) or len(set(order)) != len(order):
            raise ValueError('Invalid legacy layout order')
        entries = [{'id': item} for item in order]
        by_id = {item['id']: item for item in entries}
        global_settings = {}
        styles = backup.get('multiview_custom_layouts', {})
        for key, value in backup.items():
            match = _LAYOUT_KEY.match(key)
            if match:
                if match.group(1) not in by_id:
                    raise ValueError('Backup contains an unlisted layout')
                by_id[match.group(1)][match.group(2)] = value
            elif key not in ('multiview_order', 'multiview_count', 'multiview_custom_layouts', 'multiview_custom_layouts_order'):
                global_settings[key] = value
    if not 1 <= len(entries) <= 100 or not isinstance(global_settings, dict):
        raise ValueError('Invalid backup layouts or global settings')
    if any(not isinstance(key, str) or len(key) > 128 or key in ('multiview_order', 'multiview_count', 'multiview_custom_layouts', 'multiview_custom_layouts_order') or _LAYOUT_KEY.match(key) for key in global_settings):
        raise ValueError('Invalid global setting in backup')
    styles = _styles(styles, context['data_dir'])
    decoded = []
    for layout in entries:
        if not isinstance(layout, dict):
            raise ValueError('Invalid layout in backup')
        fields = {}
        for suffix, value in layout.items():
            if suffix == 'id' or suffix == 'channel_audio_anchor':
                continue
            if not isinstance(suffix, str) or not _SUFFIX.fullmatch(suffix):
                raise ValueError('Invalid layout setting')
            if suffix == 'channels':
                if not isinstance(value, list) or len(value) > 9:
                    raise ValueError('Invalid channels in backup')
                for index, channel in enumerate(value, 1):
                    if isinstance(channel, dict):
                        channel = channel.get('channel')
                    if channel is not None and (not isinstance(channel, str) or len(channel) > 128):
                        raise ValueError('Invalid channel in backup')
                    fields[f'channel_{index}'] = channel or '_none'
            else:
                if not isinstance(value, (str, int, float, bool, type(None))) or isinstance(value, str) and len(value) > 4096:
                    raise ValueError('Invalid layout setting value')
                fields[suffix] = value
        count = fields.get('channel_count')
        if count is not None and (type(count) is not int or not 2 <= count <= 9):
            raise ValueError('Invalid layout channel count')
        for key in ('name', 'layout', 'selector_type', 'regex_sort', 'regex_pattern', 'audio_source',
                    'epg_source_mode', 'epg_forward_channel', 'epg_title', 'epg_subtitle', 'epg_categories'):
            if fields.get(key) is not None and not isinstance(fields[key], str):
                raise ValueError(f'Invalid layout {key}')
        if fields.get('selector_type', 'classic') not in ('classic', 'regex'):
            raise ValueError('Invalid channel selection mode')
        if fields.get('epg_source_mode', 'dummy') not in ('dummy', 'forward'):
            raise ValueError('Invalid EPG source mode')
        decoded.append(fields)
    return global_settings, decoded, styles


def restore_backup(backup, context):
    global_settings, layouts, styles = _decode_backup(backup, context)
    warnings = []
    try:
        from apps.channels.models import Channel
        channel_ids = {str(item) for item in Channel.objects.values_list('id', flat=True)}
    except Exception:
        channel_ids = set()
        warnings.append('Channel IDs could not be checked; verify selections after restoring.')
    cleared = 0
    for fields in layouts:
        for key, value in fields.items():
            if (channel_ids and (key == 'epg_forward_channel' or re.fullmatch(r'channel_\d+', key))
                    and value and str(value) != '_none' and str(value) not in channel_ids):
                fields[key] = '_none'
                cleared += 1
    if cleared:
        warnings.append(f'{cleared} unavailable channel selection(s) were cleared.')
    def apply(settings):
        updates = {key: None for key in settings if key.startswith('multiview_')}
        updates.update(global_settings)
        order = []
        existing = set(settings.get('multiview_order', []))
        for fields in layouts:
            layout_id = config._new_layout_id()
            while layout_id in existing:
                layout_id = config._new_layout_id()
            existing.add(layout_id)
            order.append(layout_id)
            updates.update({f'multiview_{layout_id}_{key}': value for key, value in fields.items()})
        updates.update(multiview_order=order, multiview_custom_layouts=styles, multiview_custom_layouts_order=list(styles))
        return updates
    config.update_settings_transaction(apply)
    result = {'status': 'ok', 'warnings': warnings, '_dispatcharr': {'refresh': 'ui'}}
    try:
        context['dispatch_task']('generate_m3u', {})
    except Exception:
        context['logger'].exception('Backup restored but M3U refresh could not be queued')
        result.update(status='partial', message='Backup restored, but regeneration could not be queued.')
    return result


def import_styles(value, context):
    if not isinstance(value, dict):
        raise ValueError('Style file must be an object')
    entries = {'single': value} if isinstance(value.get('elements'), list) else value
    entries = _styles(entries, context['data_dir'], importing_style=True)
    if not entries:
        raise ValueError('No styles to import')
    def apply(settings):
        registry = dict(settings.get('multiview_custom_layouts') or {})
        order = list(settings.get('multiview_custom_layouts_order') or registry)
        if len(registry) + len(entries) > 100:
            raise ValueError('Too many styles')
        for style in entries.values():
            style_id = config.secrets.token_hex(4)
            while style_id in registry:
                style_id = config.secrets.token_hex(4)
            registry[style_id] = style
            order.append(style_id)
        return {'multiview_custom_layouts': registry, 'multiview_custom_layouts_order': order}
    config.update_settings_transaction(apply)
    return {'status': 'ok', 'count': len(entries), '_dispatcharr': {'refresh': 'ui'}}


def edit_style(params, context):
    operation = params.get('operation')
    if operation not in ('add', 'save', 'remove'):
        raise ValueError('Unknown style operation')
    selected = []
    def apply(settings):
        styles = dict(settings.get('multiview_custom_layouts') or {})
        order = list(settings.get('multiview_custom_layouts_order') or styles)
        if operation == 'add':
            if len(styles) >= 100:
                raise ValueError('Too many styles')
            style_id = config.secrets.token_hex(4)
            while style_id in styles:
                style_id = config.secrets.token_hex(4)
            styles[style_id] = {'name': 'New Style', 'elements': []}
            order.append(style_id)
        else:
            style_id = params.get('id')
            if not isinstance(style_id, str) or style_id not in styles:
                raise ValueError('Unknown style')
            if operation == 'remove':
                styles.pop(style_id)
                order = [key for key in order if key != style_id]
            else:
                name, elements = params.get('name'), params.get('elements')
                if not isinstance(name, str) or not name.strip() or len(name) > 100 or not isinstance(elements, list):
                    raise ValueError('Invalid style')
                validated = _styles({style_id: {'name': name.strip(), 'elements': elements}}, context['data_dir'])[style_id]
                styles[style_id] = {**styles[style_id], **validated}
        selected.append(style_id)
        return {'multiview_custom_layouts': styles, 'multiview_custom_layouts_order': order}
    config.update_settings_transaction(apply)
    return {'status': 'ok', 'id': selected[0], '_dispatcharr': {'refresh': 'ui'}}
