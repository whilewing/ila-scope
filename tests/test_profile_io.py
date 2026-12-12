"""Profile file I/O tests: stdlib unittest, no hardware or application server."""
from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ila_scope.profile import load_profile, validate_profile


LEGACY = {
    "name": "接收配置",
    "ltx": "setup.ltx",
    "probes": {
        "i": {"column": "i[15:0]", "bits": 16},
        "q": {"column": "q[15:0]", "bits": 16},
    },
    "points": 1024,
    "fs_hz": 61.44e6,
    "decimation": 4,
    "trigger": {"mode": "immediate"},
}


class TemporaryProfileTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    @property
    def io(self):
        self.assertIsNotNone(importlib.util.find_spec("ila_scope.profile_io"), "profile_io API is missing")
        return importlib.import_module("ila_scope.profile_io")


class SaveProfileTests(TemporaryProfileTestCase):
    def test_concurrent_creator_is_not_clobbered_by_default_save(self):
        target = self.root / "racing.yaml"
        real_link = os.link

        def create_then_link(source, destination):
            Path(destination).write_bytes(b"concurrent creator\n")
            real_link(source, destination)

        with mock.patch("ila_scope.profile_io.os.link", side_effect=create_then_link):
            with self.assertRaises(FileExistsError):
                self.io.save_profile_file(copy.deepcopy(LEGACY), target)
        self.assertEqual(target.read_bytes(), b"concurrent creator\n")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_overwrite_permission_must_be_an_explicit_boolean(self):
        target = self.root / "profile.yaml"
        original = b"unchanged\n"
        target.write_bytes(original)
        for permission in ("false", "true", 1, None):
            with self.subTest(permission=permission), self.assertRaises(ValueError):
                self.io.save_profile_file(copy.deepcopy(LEGACY), target, overwrite=permission)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_destination_symlinks_are_rejected_without_reading_or_replacing_them(self):
        outside = self.root / "outside.yaml"
        outside.write_bytes(b"private source bytes\n")
        link = self.root / "link.yaml"
        link.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.io.save_profile_file(copy.deepcopy(LEGACY), link, overwrite=True)
        self.assertTrue(link.is_symlink())
        self.assertEqual(outside.read_bytes(), b"private source bytes\n")
        self.assertEqual(set(self.root.iterdir()), {outside, link})
        dangling = self.root / "dangling.yaml"
        dangling.symlink_to(self.root / "missing.yaml")
        with self.assertRaises(ValueError):
            self.io.save_profile_file(copy.deepcopy(LEGACY), dangling)
        self.assertTrue(dangling.is_symlink())

    def test_user_specified_relative_yaml_and_yml_paths_are_supported(self):
        for suffix in (".yaml", ".yml"):
            target = self.root / ("relative" + suffix)
            relative = os.path.relpath(target)
            saved = self.io.save_profile_file(copy.deepcopy(LEGACY), relative)
            self.assertTrue(Path(saved).is_absolute())
            self.assertEqual(Path(saved).resolve(), target.resolve())
            self.assertEqual(validate_profile(load_profile(saved)), [])

    def test_approved_overwrites_create_unique_byte_exact_backups(self):
        target = self.root / "profile.yml"
        original = b"# original\r\nname: old\r\n"
        target.write_bytes(original)
        first = copy.deepcopy(LEGACY)
        self.io.save_profile_file(first, target, overwrite=True)
        first_bytes = target.read_bytes()
        second = copy.deepcopy(LEGACY)
        second["name"] = "second"
        self.io.save_profile_file(second, target, overwrite=True)
        backups = sorted(self.root.glob("profile.yml.bak.*"))
        self.assertEqual(len(backups), 2)
        self.assertEqual({item.read_bytes() for item in backups}, {original, first_bytes})
        self.assertEqual(load_profile(target)["name"], "second")
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_replace_failure_preserves_original_and_removes_temporary_file(self):
        target = self.root / "profile.yaml"
        original = b"original bytes\n"
        target.write_bytes(original)
        with mock.patch("ila_scope.profile_io.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                self.io.save_profile_file(copy.deepcopy(LEGACY), target, overwrite=True)
        self.assertEqual(target.read_bytes(), original)
        backups = list(self.root.glob("profile.yaml.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.tmp")))
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_backup_sync_failure_never_replaces_original(self):
        target = self.root / "profile.yaml"
        original = b"keep original bytes\n"
        target.write_bytes(original)
        with mock.patch("ila_scope.profile_io.os.fsync", side_effect=[None, OSError("backup sync failed")]):
            with self.assertRaisesRegex(OSError, "backup sync failed"):
                self.io.save_profile_file(copy.deepcopy(LEGACY), target, overwrite=True)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_new_save_is_canonical_utf8_and_excludes_all_private_warning_keys(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["_rate_migration_warning"] = "pending"
        candidate["_transient_warning"] = "not persistent"
        candidate["vendor"] = {"notes": ["保留"], "_warning": "private"}
        before = copy.deepcopy(candidate)
        target = self.root / "new" / "接收.yml"
        result = self.io.save_profile_file(candidate, target)
        self.assertEqual(result, str(target.resolve()))
        persisted_text = target.read_text(encoding="utf-8")
        self.assertIn("接收配置", persisted_text)
        persisted = yaml.safe_load(persisted_text)
        self.assertEqual(persisted["schema_version"], 2)
        self.assertEqual(persisted["ila_sample_rate_hz"], LEGACY["fs_hz"] * LEGACY["decimation"])
        self.assertNotIn("fs_hz", persisted)
        self.assertNotIn("_rate_migration_warning", persisted)
        self.assertNotIn("_transient_warning", persisted)
        self.assertEqual(persisted["vendor"], {"notes": ["保留"]})
        self.assertEqual(validate_profile(load_profile(target)), [])
        self.assertNotIn("_rate_migration_warning", load_profile(target))
        self.assertEqual(candidate, before)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_existing_destination_is_not_overwritten_without_permission(self):
        target = self.root / "profile.yaml"
        original = b"original bytes\r\n"
        target.write_bytes(original)
        with self.assertRaises(FileExistsError):
            self.io.save_profile_file(copy.deepcopy(LEGACY), target)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_invalid_profile_and_extension_do_not_create_a_directory(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["points"] = True
        target = self.root / "not-created" / "profile.yaml"
        with self.assertRaises(ValueError):
            self.io.save_profile_file(candidate, target)
        self.assertFalse(target.parent.exists())
        with self.assertRaises(ValueError):
            self.io.save_profile_file(copy.deepcopy(LEGACY), target.with_suffix(".txt"))
        self.assertFalse(target.parent.exists())


class ImportProfileTests(TemporaryProfileTestCase):
    def test_import_rejects_windows_reserved_basenames_and_filename_characters(self):
        directory = self.root / "never-created"
        text = yaml.safe_dump(LEGACY)
        for filename in ("CON.yaml", "nul.yml", "Aux.extra.yaml", "COM1.yaml", "LPT9.yml",
                         "wild*.yaml", "question?.yml", "pipe|name.yaml", "less<.yaml", "quote\".yml"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.io.import_profile_text(text, filename, directory)
        self.assertFalse(directory.exists())

    def test_import_returns_normalized_profile_and_writes_canonical_yaml(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["vendor"] = {"future_option": "preserved"}
        text = yaml.safe_dump(candidate, allow_unicode=True)
        profiles_dir = self.root / "profiles"
        imported, saved = self.io.import_profile_text(text, "接收.yaml", profiles_dir)
        self.assertEqual(saved, str((profiles_dir / "接收.yaml").resolve()))
        self.assertEqual(imported["schema_version"], 2)
        self.assertEqual(imported["ila_name"], "hw_ila_1")
        self.assertEqual(imported["ila_sample_rate_hz"], LEGACY["fs_hz"] * LEGACY["decimation"])
        self.assertTrue(imported["_rate_migration_warning"])
        persisted = load_profile(saved)
        self.assertEqual(persisted["vendor"], candidate["vendor"])
        self.assertNotIn("fs_hz", persisted)
        self.assertNotIn("_rate_migration_warning", persisted)

    def test_import_rejects_non_basename_or_non_yaml_filename(self):
        profiles_dir = self.root / "never-created"
        text = yaml.safe_dump(LEGACY)
        for filename in ("../escape.yaml", "..\\escape.yml", "/absolute.yaml", "C:\\escape.yaml",
                         "C:escape.yml", "nested/name.yaml", "nested\\name.yml", "", ".", "..",
                         "profile.json", "profile.yaml:stream", "bad\x00name.yaml"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.io.import_profile_text(text, filename, profiles_dir)
        self.assertFalse(profiles_dir.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_import_is_side_effect_free_and_has_a_utf8_byte_limit(self):
        profiles_dir = self.root / "never-created"
        invalid_profile = copy.deepcopy(LEGACY)
        invalid_profile["points"] = True
        future = copy.deepcopy(LEGACY)
        future["schema_version"] = 3
        texts = (
            "[]", "[unterminated", "---\nname: one\n---\nname: two\n",
            "!!python/object/apply:builtins.print ['unsafe']",
            yaml.safe_dump(invalid_profile), yaml.safe_dump(future),
            yaml.safe_dump(LEGACY) + "#" + "x" * (1024 * 1024),
            yaml.safe_dump(LEGACY) + "#" + "汉" * (1024 * 1024 // 2),
        )
        for index, text in enumerate(texts):
            with self.subTest(case=index), self.assertRaises(ValueError):
                self.io.import_profile_text(text, "profile.yaml", profiles_dir)
        self.assertFalse(profiles_dir.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_import_collision_requires_explicit_overwrite_and_backs_up(self):
        profiles_dir = self.root / "profiles"
        _, saved = self.io.import_profile_text(yaml.safe_dump(LEGACY), "profile.yml", profiles_dir)
        original = Path(saved).read_bytes()
        replacement = copy.deepcopy(LEGACY)
        replacement["name"] = "replacement"
        text = yaml.safe_dump(replacement)
        with self.assertRaises(FileExistsError):
            self.io.import_profile_text(text, "profile.yml", profiles_dir)
        self.assertEqual(Path(saved).read_bytes(), original)
        loaded, replaced = self.io.import_profile_text(text, "profile.yml", profiles_dir, overwrite=True)
        self.assertEqual(replaced, saved)
        self.assertEqual(loaded["name"], "replacement")
        self.assertEqual(load_profile(replaced)["name"], "replacement")
        backups = list(profiles_dir.glob("profile.yml.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)


class RememberProfileTests(TemporaryProfileTestCase):
    def test_deeply_nested_json_memory_uses_fallback_without_mutation(self):
        fallback = self.save_named("fallback.yaml")
        memory = self.root / "last-profile.json"
        payload = b"[" * 2000 + b"0" + b"]" * 2000
        memory.write_bytes(payload)
        self.assertEqual(self.io.load_remembered_profile(memory, fallback), fallback.resolve())
        self.assertEqual(memory.read_bytes(), payload)

    def test_relative_paths_in_external_memory_are_not_resolved_against_cwd(self):
        target = self.save_named("target.yaml")
        fallback = self.save_named("fallback.yaml")
        memory = self.root / "last-profile.json"
        memory.write_text(json.dumps({"profile_path": os.path.relpath(target)}), encoding="utf-8")
        self.assertEqual(self.io.load_remembered_profile(memory, fallback), fallback.resolve())

    def test_remember_file_cannot_replace_the_profile_it_remembers(self):
        target = self.save_named("profile.yaml")
        original = target.read_bytes()
        with self.assertRaises(ValueError):
            self.io.remember_profile(target, target)
        self.assertEqual(target.read_bytes(), original)

    def save_named(self, name):
        target = self.root / name
        self.io.save_profile_file(copy.deepcopy(LEGACY), target)
        return target

    def test_remember_is_utf8_json_and_round_trips_an_absolute_profile_path(self):
        target = self.save_named("接收.yaml")
        memory = self.root / "settings" / "last-profile.json"
        fallback = self.root / "fallback.yaml"
        self.io.remember_profile(target, memory)
        text = memory.read_text(encoding="utf-8")
        self.assertIn("接收.yaml", text)
        self.assertEqual(json.loads(text), {"profile_path": str(target.resolve())})
        self.assertEqual(self.io.load_remembered_profile(memory, fallback), target.resolve())
        self.assertEqual(list(memory.parent.iterdir()), [memory])

    def test_missing_corrupt_or_invalid_remembered_state_uses_fallback(self):
        fallback = self.save_named("fallback.yml")
        memory = self.root / "last-profile.json"
        self.assertEqual(self.io.load_remembered_profile(memory, fallback), fallback.resolve())
        invalid_profile = self.root / "invalid.yaml"
        invalid_profile.write_text("name: incomplete\n", encoding="utf-8")
        for payload in (
            b"not json", b"[]", b"{}", b"null", b"\xff",
            json.dumps({"profile_path": str(self.root / "missing.yaml")}).encode(),
            json.dumps({"profile_path": str(invalid_profile)}).encode(),
            json.dumps({"profile_path": True}).encode(),
            b" " * (1024 * 1024 + 1),
        ):
            memory.write_bytes(payload)
            self.assertEqual(self.io.load_remembered_profile(memory, fallback), fallback.resolve())
            self.assertEqual(memory.read_bytes(), payload)

    def test_remember_refuses_invalid_profile_without_changing_memory(self):
        original_profile = self.save_named("original.yaml")
        memory = self.root / "last-profile.json"
        self.io.remember_profile(original_profile, memory)
        original = memory.read_bytes()
        invalid = self.root / "bad.yaml"
        invalid.write_text("name: incomplete\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.io.remember_profile(invalid, memory)
        self.assertEqual(memory.read_bytes(), original)
        self.assertEqual(self.io.load_remembered_profile(memory, invalid), original_profile.resolve())

    def test_failed_memory_replace_retains_previous_selection_and_cleans_up(self):
        first = self.save_named("first.yaml")
        second = self.save_named("second.yaml")
        memory = self.root / "last-profile.json"
        self.io.remember_profile(first, memory)
        original = memory.read_bytes()
        with mock.patch("ila_scope.profile_io.os.replace", side_effect=OSError("memory replace failed")):
            with self.assertRaisesRegex(OSError, "memory replace failed"):
                self.io.remember_profile(second, memory)
        self.assertEqual(memory.read_bytes(), original)
        self.assertEqual(self.io.load_remembered_profile(memory, second), first.resolve())
        self.assertEqual(set(self.root.iterdir()), {first, second, memory})

    def test_failed_import_never_changes_remembered_selection(self):
        first = self.save_named("first.yaml")
        memory = self.root / "last-profile.json"
        self.io.remember_profile(first, memory)
        original = memory.read_bytes()
        with self.assertRaises(ValueError):
            self.io.import_profile_text("name: incomplete\n", "bad.yaml", self.root / "imports")
        self.assertEqual(memory.read_bytes(), original)
        self.assertEqual(self.io.load_remembered_profile(memory, first), first.resolve())


class YamlSafetyTests(TemporaryProfileTestCase):
    def test_cyclic_extension_is_rejected_by_validation_load_and_import(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["vendor"] = candidate
        self.assertTrue(validate_profile(candidate))
        target = self.root / "cyclic.yaml"
        target.write_text(yaml.safe_dump(candidate), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(target)
        with self.assertRaises(ValueError):
            self.io.import_profile_text(target.read_text(encoding="utf-8"), "cyclic.yaml", self.root / "imports")
        self.assertFalse((self.root / "imports").exists())

    def test_excessive_nesting_is_a_value_error_with_no_import_side_effects(self):
        text = yaml.safe_dump(LEGACY) + "vendor: " + "[" * 100 + "1" + "]" * 100 + "\n"
        target = self.root / "deep.yaml"
        target.write_text(text, encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(target)
        with self.assertRaises(ValueError):
            self.io.import_profile_text(text, "deep.yaml", self.root / "imports")
        self.assertFalse((self.root / "imports").exists())

    def test_shared_yaml_aliases_stay_compact_while_private_fields_are_removed(self):
        text = yaml.safe_dump(LEGACY) + "vendor0: &v0 {keep: [value], _warning: transient}\n"
        for index in range(1, 10):
            text += f"vendor{index}: &v{index} [*v{index - 1}, *v{index - 1}]\n"
        target = self.root / "aliases.yaml"
        target.write_text(text, encoding="utf-8")
        loaded = load_profile(target)
        serialized = self.io.profile_to_yaml(loaded)
        self.assertLess(len(serialized.encode("utf-8")), 4096)
        self.assertNotIn("_warning", serialized)
        self.assertEqual(yaml.safe_load(serialized)["vendor0"], {"keep": ["value"]})

    def test_malformed_load_raises_value_error(self):
        target = self.root / "invalid.yaml"
        target.write_text("[unterminated", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_profile(target)

    def test_unserializable_extension_is_value_error_with_no_side_effects(self):
        candidate = copy.deepcopy(LEGACY)
        candidate["vendor"] = object()
        destination = self.root / "never-created" / "profile.yaml"
        with self.assertRaises(ValueError):
            self.io.save_profile_file(candidate, destination)
        self.assertFalse(destination.parent.exists())


if __name__ == "__main__":
    unittest.main()
