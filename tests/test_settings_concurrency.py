"""Tests for serialized plugin settings updates and normalization."""

import copy
import sys
import threading
import types
import unittest
from unittest.mock import Mock, patch

from src import config, layout_editor, server, transfer


class SettingsConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.lock = threading.Lock()
        self.settings = {"multiview_order": ["old"], "multiview_count": 1,
                         "multiview_old_name": "Existing"}
        self.first_read = threading.Event()
        self.release = threading.Event()
        self.pause_first = False
        test = self

        class Atomic:
            def __enter__(self):
                test.lock.acquire()

            def __exit__(self, *args):
                test.lock.release()

        class Manager:
            def select_for_update(self):
                return self

            def get(self, **kwargs):
                self.assert_locked()
                cfg = types.SimpleNamespace(settings=copy.deepcopy(test.settings))

                def save(update_fields):
                    test.assertEqual(update_fields, ["settings", "updated_at"])
                    test.settings = copy.deepcopy(cfg.settings)

                cfg.save = save
                if test.pause_first:
                    test.pause_first = False
                    test.first_read.set()
                    if not test.release.wait(3):
                        raise RuntimeError("test timed out")
                return cfg

            def assert_locked(self):
                test.assertTrue(test.lock.locked())

        modules = {
            "django": types.ModuleType("django"),
            "django.db": types.ModuleType("django.db"),
            "apps": types.ModuleType("apps"),
            "apps.plugins": types.ModuleType("apps.plugins"),
            "apps.plugins.models": types.ModuleType("apps.plugins.models"),
        }
        modules["django.db"].transaction = types.SimpleNamespace(atomic=Atomic)
        modules["apps.plugins.models"].PluginConfig = types.SimpleNamespace(objects=Manager())
        self.modules = patch.dict(sys.modules, modules)
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def test_overlapping_updates_preserve_both_changes(self):
        self.pause_first = True
        errors = []

        def run(updates):
            try:
                config.update_settings(updates)
            except Exception as exc:
                errors.append(exc)

        first = threading.Thread(target=run, args=({"first": 1},))
        second = threading.Thread(target=run, args=({"second": 2},))
        first.start()
        try:
            self.assertTrue(self.first_read.wait(2))
            second.start()
        finally:
            self.release.set()
            first.join(3)
            if second.ident is not None:
                second.join(3)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.settings["first"], 1)
        self.assertEqual(self.settings["second"], 2)
        self.assertEqual(self.settings["multiview_old_name"], "Existing")

    def test_unrelated_settings_update_preserves_hidden_api_mount_path(self):
        self.settings['dash_path'] = '/custom'
        config.update_settings({'output_fps': '30'})
        self.assertEqual(self.settings['dash_path'], '/custom')

    def test_layout_additions_are_serialized_and_keep_existing_settings(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_name": "Existing", "other": "preserved"}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        self.pause_first = True
        errors = []

        def add():
            try:
                layout_editor.edit_layout({"operation": "add"}, context)
            except Exception as exc:
                errors.append(exc)

        first, second = threading.Thread(target=add), threading.Thread(target=add)
        first.start()
        try:
            self.assertTrue(self.first_read.wait(2))
            second.start()
        finally:
            self.release.set()
            first.join(3)
            if second.ident is not None:
                second.join(3)
        self.assertEqual(errors, [])
        self.assertEqual(len(set(self.settings["multiview_order"])), 3)
        self.assertEqual(self.settings["multiview_count"], 3)
        self.assertEqual(self.settings["other"], "preserved")
        self.assertEqual(context["dispatch_task"].call_count, 2)

    def test_layout_channel_move_preserves_order_and_rejects_unknown_fields(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_channels": [{"channel": "11"}, {"channel": "22"}],
                         "multiview_12345678_audio_source": "0"}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        layout_editor.edit_layout({"operation": "move_channel", "layout": "12345678", "index": 1, "step": 1}, context)
        self.assertEqual([row["channel"] for row in self.settings["multiview_12345678_channels"]], ["22", "11"])
        self.assertEqual(self.settings["multiview_12345678_audio_source"], "1")
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({"operation": "set", "layout": "12345678", "field": "dash_enabled", "value": "enabled"}, context)

    def test_channel_rows_can_be_added_and_removed_without_losing_audio_identity(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_channels": [{"channel": "11"}, {"channel": "22"}],
                         "multiview_12345678_audio_source": "1"}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        before = config.load_settings()['multiview_12345678_channels']
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({'operation': 'remove_channel', 'layout': '12345678', 'index': 1, 'row_id': before[0]['_row_id']}, context)
        layout_editor.edit_layout({'operation': 'add_channel', 'layout': '12345678'}, context)
        self.assertEqual(len(self.settings['multiview_12345678_channels']), 3)
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({'operation': 'remove_channel', 'layout': '12345678', 'index': 1, 'row_id': 'stale'}, context)
        layout_editor.edit_layout({'operation': 'remove_channel', 'layout': '12345678', 'index': 1, 'row_id': before[0]['_row_id']}, context)
        self.assertEqual([row['channel'] for row in self.settings['multiview_12345678_channels']], ['22', '_none'])
        self.assertEqual(self.settings['multiview_12345678_audio_source'], '0')

    def test_stale_channel_edit_cannot_change_a_different_row(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_channels": [{"channel": "11"}, {"channel": "22"}]}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        before = config.load_settings()['multiview_12345678_channels']
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({'operation': 'set', 'layout': '12345678', 'field': 'multiview_12345678_channel_1',
                                       'value': '22', 'row_id': before[1]['_row_id']}, context)
        self.assertEqual([row['channel'] for row in self.settings['multiview_12345678_channels']], ['11', '22'])

    def test_cannot_add_more_than_nine_channel_rows(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_channels": [{"channel": str(i)} for i in range(9)]}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({'operation': 'add_channel', 'layout': '12345678'}, context)

    def test_classic_channel_row_operations_are_rejected_for_regex_layouts(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_selector_type": "regex", "multiview_12345678_channel_count": 4,
                         "multiview_12345678_channels": [{"channel": "11"}, {"channel": "22"}]}
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        with self.assertRaises(ValueError):
            layout_editor.edit_layout({'operation': 'add_channel', 'layout': '12345678'}, context)

    def test_backup_round_trip_remaps_layout_and_preserves_channel_order(self):
        self.settings = {"multiview_order": ["12345678"], "multiview_count": 1,
                         "multiview_12345678_name": "Existing", "output_fps": "30",
                         "multiview_12345678_channels": [{"channel": "11"}, {"channel": "22"}]}
        backup = transfer.export_backup()
        self.assertEqual(backup['layouts'][0]['channels'], ['11', '22'])
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        result = transfer.restore_backup(backup, context)
        new_id = self.settings['multiview_order'][0]
        self.assertNotEqual(new_id, '12345678')
        self.assertEqual(self.settings[f'multiview_{new_id}_name'], 'Existing')
        self.assertEqual([row['channel'] for row in self.settings[f'multiview_{new_id}_channels']], ['11', '22'])
        self.assertEqual(self.settings['output_fps'], '30')
        self.assertEqual(result['_dispatcharr'], {'refresh': 'ui'})
        context['dispatch_task'].assert_called_once_with('generate_m3u', {})

    def test_invalid_backup_does_not_modify_settings(self):
        before = copy.deepcopy(self.settings)
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        with self.assertRaises(ValueError):
            transfer.restore_backup({'layouts': [{'name': 'Broken', 'channel_count': 999}]}, context)
        self.assertEqual(self.settings, before)
        context['dispatch_task'].assert_not_called()

    def test_legacy_flat_backup_is_supported(self):
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        transfer.restore_backup({
            'multiview_order': ['abcdef01'], 'multiview_count': 1,
            'multiview_abcdef01_name': 'Legacy', 'multiview_abcdef01_channel_count': 2,
            'multiview_abcdef01_channel_1': '11', 'multiview_abcdef01_channel_2': '22',
            'output_fps': '25',
        }, context)
        new_id = self.settings['multiview_order'][0]
        self.assertNotEqual(new_id, 'abcdef01')
        self.assertEqual(self.settings[f'multiview_{new_id}_name'], 'Legacy')
        self.assertEqual([row['channel'] for row in self.settings[f'multiview_{new_id}_channels']], ['11', '22'])
        self.assertEqual(self.settings['output_fps'], '25')

    def test_style_import_is_atomic_and_assigns_new_ids(self):
        context = {"data_dir": "/example", "dispatch_task": Mock(), "logger": Mock()}
        style = {'name': 'Imported', 'elements': [{'type': 'grid', 'x': 0, 'y': 0, 'w': 1, 'h': 1}]}
        result = transfer.import_styles(style, context)
        self.assertEqual(result['count'], 1)
        registry = self.settings['multiview_custom_layouts']
        self.assertEqual(len(registry), 1)
        self.assertEqual(next(iter(registry.values()))['name'], 'Imported')
        before = copy.deepcopy(self.settings)
        with self.assertRaises(ValueError):
            transfer.import_styles({'bad': {**style, 'background_image_data': 'abc'}}, context)
        self.assertEqual(self.settings, before)

    def test_style_edit_and_import_do_not_overwrite_each_other(self):
        self.settings['multiview_custom_layouts'] = {'abc12345': {'name': 'Before', 'elements': []}}
        self.settings['multiview_custom_layouts_order'] = ['abc12345']
        context = {'data_dir': '/example', 'dispatch_task': Mock(), 'logger': Mock()}
        self.pause_first = True
        errors = []
        def edit():
            try:
                transfer.edit_style({'operation': 'save', 'id': 'abc12345', 'name': 'After', 'elements': []}, context)
            except Exception as exc:
                errors.append(exc)
        def import_style():
            try:
                transfer.import_styles({'name': 'Imported', 'elements': []}, context)
            except Exception as exc:
                errors.append(exc)
        first, second = threading.Thread(target=edit), threading.Thread(target=import_style)
        first.start()
        try:
            self.assertTrue(self.first_read.wait(2))
            second.start()
        finally:
            self.release.set()
            first.join(3)
            if second.ident is not None:
                second.join(3)
        self.assertEqual(errors, [])
        self.assertEqual({style['name'] for style in self.settings['multiview_custom_layouts'].values()}, {'After', 'Imported'})

    def test_legacy_slots_migrate_to_ordered_table_without_changing_identity(self):
        self.settings.update({
            "multiview_old_channel_count": 3,
            "multiview_old_channel_1": "11",
            "multiview_old_channel_2": "22",
            "multiview_old_channel_3": "11",
        })
        result = config.load_settings()
        self.assertEqual(self.settings["multiview_order"], ["old"])
        self.assertEqual([row["channel"] for row in self.settings["multiview_old_channels"]], ["11", "22", "11"])
        self.assertNotIn("multiview_old_channel_1", self.settings)
        self.assertEqual(result["multiview_old_channel_3"], "11")
        self.assertEqual(self.settings["multiview_pre_channel_table_backup"]["settings"]["multiview_old_channel_2"], "22")
        saved = copy.deepcopy(self.settings)
        config.load_settings()
        self.assertEqual(self.settings, saved)

    def test_dashboard_slot_updates_write_the_canonical_table(self):
        self.settings["multiview_old_channels"] = [{"channel": "1"}, {"channel": "2"}]
        config.update_settings({"multiview_old_channel_count": 3, "multiview_old_channel_3": "7"})
        self.assertEqual([row["channel"] for row in self.settings["multiview_old_channels"]], ["1", "2", "7"])
        self.assertNotIn("multiview_old_channel_3", self.settings)
        self.assertEqual(config.load_settings()["multiview_old_channel_count"], 3)

    def test_overlapping_dashboard_channel_edits_preserve_both_rows(self):
        self.settings["multiview_old_channels"] = [{"channel": "1"}, {"channel": "2"}]
        self.pause_first = True
        errors = []

        def update(value):
            try:
                config.update_settings(value)
            except Exception as exc:
                errors.append(exc)

        first = threading.Thread(target=update, args=({"multiview_old_channel_1": "10"},))
        second = threading.Thread(target=update, args=({"multiview_old_channel_2": "20"},))
        first.start()
        try:
            self.assertTrue(self.first_read.wait(2))
            second.start()
        finally:
            self.release.set()
            first.join(3)
            if second.ident is not None:
                second.join(3)
        self.assertEqual(errors, [])
        self.assertEqual([row["channel"] for row in self.settings["multiview_old_channels"]], ["10", "20"])

    def test_native_table_edit_updates_dashboard_projection(self):
        self.settings["multiview_old_channels"] = [{"channel": "22"}, {"channel": "11"}, {"channel": "33"}]
        result = config.load_settings()
        self.assertEqual(result["multiview_old_channel_count"], 3)
        self.assertEqual([result[f"multiview_old_channel_{n}"] for n in range(1, 4)], ["22", "11", "33"])

    def test_native_row_deletion_keeps_audio_on_the_same_remaining_row(self):
        self.settings.update({
            "multiview_old_channels": [{"channel": "11"}, {"channel": "22"}, {"channel": "33"}],
            "multiview_old_audio_source": "2",
        })
        config.load_settings()
        self.settings["multiview_old_channels"].pop(0)
        result = config.load_settings()
        self.assertEqual(result["multiview_old_audio_source"], "1")
        self.assertEqual(result["multiview_old_channel_2"], "33")

    def test_explicit_audio_change_wins_over_anchor(self):
        self.settings.update({
            "multiview_old_channels": [{"channel": "11"}, {"channel": "22"}, {"channel": "33"}],
            "multiview_old_audio_source": "2",
        })
        config.load_settings()
        self.settings["multiview_old_channels"].pop(0)
        self.settings["multiview_old_audio_source"] = "0"
        self.assertEqual(config.load_settings()["multiview_old_audio_source"], "0")

    def test_regex_keeps_its_independent_maximum(self):
        self.settings.update({"multiview_old_selector_type": "regex", "multiview_old_channel_count": 7,
                              "multiview_old_channels": [{"channel": "1"}, {"channel": "2"}]})
        result = config.load_settings()
        self.assertEqual(result["multiview_old_channel_count"], 7)
        self.assertEqual(result["multiview_old_channel_2"], "2")

    def test_switching_selection_modes_normalizes_audio_choice(self):
        self.settings.update({"multiview_old_channels": [{"channel": "1"}, {"channel": "2"}],
                              "multiview_old_audio_source": "1"})
        config.update_settings({"multiview_old_selector_type": "regex"})
        self.assertEqual(self.settings["multiview_old_audio_source"], "regex_first")
        config.update_settings({"multiview_old_selector_type": "classic"})
        self.assertEqual(self.settings["multiview_old_audio_source"], "0")

    def test_channel_count_update_out_of_range_is_rejected(self):
        self.settings["multiview_old_channels"] = [{"channel": "1"}, {"channel": "2"}]
        with self.assertRaises(ValueError):
            config.update_settings({"multiview_old_channel_count": 10})

    def test_server_does_not_fabricate_layouts_when_database_fails(self):
        with patch.object(config, "load_settings", side_effect=RuntimeError("database unavailable")):
            with self.assertRaisesRegex(RuntimeError, "database unavailable"):
                server._settings()

    def test_order_updates_count_and_null_removes_key(self):
        config.update_settings({"multiview_order": ["old", "new"],
                                "multiview_old_name": None})
        self.assertEqual(self.settings["multiview_count"], 2)
        self.assertNotIn("multiview_old_name", self.settings)

    def test_normalization_preserves_existing_settings(self):
        del self.settings["multiview_order"]
        self.settings["multiview_1_name"] = "Legacy"
        result = config.load_settings()
        layout_id = result["multiview_order"][0]
        self.assertEqual(result[f"multiview_{layout_id}_name"], "Legacy")
        self.assertEqual(config.project_channel_rows(self.settings), result)


if __name__ == "__main__":
    unittest.main()
