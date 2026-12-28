"""End-to-end tests using synthetic Steam files and no running client."""

import hashlib
import json
import struct
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from steam_zh import (
    appinfo, appinfo_shards, apply, backup_bundle, cache, guard, metadata,
    originals, providers, service, state, steamenv, translate, undo,
)


KEYS = ["appinfo", "common", "name", "type", "name_localized", "schinese"]
TABLE = b"".join(key.encode() + b"\0" for key in KEYS)


def record(title):
    node = appinfo.Node
    root = node(0, 0, [node(0, 1, [
        node(1, 2, title.encode()), node(1, 3, b"Game"),
        node(0, 4, [node(1, 5, "本地化".encode())]),
    ])])
    return appinfo.serialize_node(root) + b"\x08"


def monolithic(titles):
    entries = b""
    for appid, title in titles.items():
        vdf = record(title)
        entries += (struct.pack("<II", appid, len(vdf) + 60) + bytes(40)
                    + hashlib.sha1(vdf).digest() + vdf)
    return (struct.pack("<IIQ", appinfo.MAGIC_V29, 1, 16 + len(entries))
            + entries + struct.pack("<I", len(KEYS)) + TABLE)


def shard(appid, title, prefix=b"", suffix=b""):
    vdf = record(title)
    data = hashlib.sha1(vdf).digest() + vdf
    index = prefix + struct.pack("<III", appid, 0, len(data)) + bytes(68) + suffix
    header = struct.pack("<9I", appinfo_shards.MAGIC_V30, 1, 0, 256, 1,
                         len(index), len(KEYS), len(TABLE), len(data))
    header += struct.pack("<I", zlib.crc32(index + TABLE))
    return header + struct.pack("<I", zlib.crc32(header)) + index + TABLE + data


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.env = steamenv.SteamEnv(self.base / "Steam", "123")
        self.env.appinfo.parent.mkdir(parents=True)
        self.env.appinfo.write_bytes(monolithic({1: "One", 2: "Two"}))
        self.env.cloudstorage.mkdir(parents=True)
        self.env.namespace_file.write_text("[]")
        self.env.namespaces_file.write_text("[]")
        self.env.localconfig.write_text("private")
        self.acf = self.env.root / "steamapps" / "appmanifest_1.acf"
        self.acf.parent.mkdir()
        self.acf.write_bytes(b'\xef\xbb\xbf"AppState"\r\n{\r\n// "name" "comment"\r\n'
                             b'"nested" { "name" "do not touch" }\r\n"Name" "ACF One"\r\n}')
        self.games = [metadata.GameInfo(i, title, "Game") for i, title in [(1, "One"), (2, "Two")]]
        self.state = state.State()
        self.state.set_app(1, zh_name='中文 "甲" \\1', source="manual", categories=["动作"])
        self.state.set_app(2, zh_name="中文乙", source="dictionary", categories=["策略"])
        self.patch(state, "STATE_PATH", self.base / "state.json")
        self.patch(apply, "BACKUP_ROOT", self.base / "backups")
        self.running = self.patch(steamenv, "steam_running", mock.Mock(return_value=False))
        self.close = self.patch(steamenv, "close_steam", mock.Mock())
        self.start = self.patch(steamenv, "start_steam", mock.Mock())

    def patch(self, module, key, value):
        patch = mock.patch.object(module, key, value)
        self.addCleanup(patch.stop)
        return patch.start()

    def names(self):
        return cache.AppInfoCache.detect(self.env).load_names()

    def apply(self, **kwargs):
        return apply.apply_changes(self.env, self.state, self.games, restart=False, **kwargs)

    def test_apply_and_undo_offline(self):
        original = self.acf.read_bytes()
        with mock.patch.object(steamenv, "installed_apps", wraps=steamenv.installed_apps) as scan:
            result = self.apply(mode="names", selected={1}, lock_appinfo=True)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(result.names_applied, 1)
        self.assertEqual(guard.lock_state(self.env), (1, 1))
        self.assertEqual(self.names().get(1), '中文 "甲" \\1')
        self.assertEqual(self.names().get(2), "Two")
        self.assertEqual(self.names().localized(2), {"schinese": "本地化"})
        self.assertEqual(self.acf.read_bytes(), original.replace(b'ACF One', '中文 \\"甲\\" \\\\1'.encode()))
        self.assertEqual(self.env.namespace_file.read_text(), "[]")
        self.assertEqual(self.state.get_app(1)["pre_apply_name"], "One")
        state.stage_name(self.state.get_app(1), "再次修改")
        self.apply(mode="names", selected={1})
        undo.undo_all(self.env, self.state, self.games, mode="names", restart=False)
        self.assertEqual(self.names().get(1), "One")
        self.assertEqual(self.names().localized(1), {"schinese": "本地化"})
        self.assertEqual(self.acf.read_bytes(), original)
        self.assertEqual(self.state.get_app(2)["zh_name"], "中文乙")
        self.assertFalse(self.state.get_app(1)["applied"])

    def test_store_names_are_never_undo_targets(self):
        self.state.set_app(1, orig_verified=True, orig_name="商店名", applied=True)
        self.state.set_app(2, orig_verified=True, orig_name="商店名", cache_entry=True)
        with mock.patch.object(apply, "backup") as backup:
            result = undo.undo_all(self.env, self.state, self.games, mode="names")
            backup.assert_not_called()
        self.assertEqual(result.names_skipped, 1)
        self.assertEqual(self.names().get(1), "One")
        self.start.assert_not_called()

    def test_undo_restores_local_title_after_restart(self):
        self.env.appinfo.write_bytes(monolithic({1: "我的旧名字", 2: "Two"}))
        self.state.set_app(1, orig_name="商店名", orig_verified=True)
        self.apply(mode="names", selected={1})
        restored = state.State.load()
        undo.undo_all(self.env, restored, self.games, mode="names", restart=False)
        self.assertEqual(self.names().get(1), "我的旧名字")
        self.assertEqual(self.names().localized(1), {"schinese": "本地化"})

    def test_failed_acf_restore_can_be_retried(self):
        self.apply(mode="names", selected={1})
        title = self.names().get(1)
        with mock.patch.object(undo.vdftext, "update_appmanifest", side_effect=OSError("busy")):
            with self.assertRaises(apply.ApplyError):
                undo.undo_all(self.env, self.state, self.games, mode="names", restart=False)
        self.assertEqual(self.names().get(1), title)
        self.assertEqual(self.state.get_app(1)["pre_apply_name"], "One")
        undo.undo_all(self.env, self.state, self.games, mode="names", restart=False)
        self.assertEqual(self.names().get(1), "One")

    def test_draft_and_original_not_written(self):
        rec = self.state.get_app(1)
        rec["applied"] = True
        state.stage_name(rec, "待确认")
        self.state.get_app(2)["source"] = "original"
        self.assertFalse(apply.names_from_state(self.state))
        self.running.return_value = True
        result = apply.autofix(self.env, self.state, self.games)
        self.assertFalse(result.backup)
        self.close.assert_not_called()
        self.assertEqual(self.names().get(1), "One")

    def test_autofix_scope(self):
        self.state.get_app(1)["applied"] = True
        result = apply.autofix(self.env, self.state, self.games, restart=False)
        self.assertEqual(result.names_applied, 1)
        self.assertEqual(self.names().get(2), "Two")
        self.assertEqual(self.env.namespace_file.read_text(), "[]")

    def test_guard_refuses_live_writes_and_failed_shutdown(self):
        self.running.return_value = True
        self.close.side_effect = OSError("busy")
        self.state.get_app(1)["applied"] = True
        for allow in [False, True]:
            res = guard.repair_drift(self.env, self.state, allow_close=allow)
            self.assertTrue(res.need_close)
            self.assertEqual(self.names().get(1), "One")
        self.close.assert_called_once()

    def test_guard_backup_cannot_replace_full_backup(self):
        self.state.get_app(1)["applied"] = True
        res = guard.repair_drift(self.env, self.state)
        self.assertEqual(res.repaired, 1)
        self.assertEqual(service.latest_backups(), [])
        with self.assertRaises(apply.ApplyError):
            apply.restore_backup(self.env, self.state, res.backup)
        self.assertTrue((res.backup / "appcache" / "appinfo.vdf").is_file())

    def test_categories_only_do_not_unlock_or_replace_other_members(self):
        self.env.namespace_file.write_text(json.dumps([["user-collections.uc-1", {
            "value": json.dumps({"id": "uc-1", "added": [2, 93], "removed": [4], "name": "动作"})
        }]]))
        apply._set_readonly(self.env.appinfo, True)
        self.apply(mode="categories", selected={1})
        self.assertTrue(apply.is_readonly(self.env.appinfo))
        data = json.loads(self.env.namespace_file.read_text(encoding="utf8"))
        self.assertEqual(len(data), 1)
        value = json.loads(data[0][1]["value"])
        self.assertEqual(value["added"], [1, 2, 93])
        self.assertEqual(value["removed"], [4])

    def test_rollback_including_memory(self):
        original = self.acf.read_bytes()
        with mock.patch.object(self.state, "save", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.apply(mode="names", lock_appinfo=True)
        self.assertFalse(self.state.get_app(1).get("applied"))
        self.assertEqual(self.names().get(1), "One")
        self.assertEqual(self.acf.read_bytes(), original)

    def test_reload_after_shutdown(self):
        self.running.return_value = True
        self.close.side_effect = lambda *a, **kw: self.env.appinfo.write_bytes(monolithic({1: "One", 2: "New"}))
        with mock.patch.object(apply.time, "sleep"):
            self.apply(mode="names", selected={1})
        self.assertEqual(self.names().get(2), "New")

    def test_skipped_and_unverified_acfs_untouched(self):
        original = self.acf.read_bytes()
        self.state.set_app(1, orig_name="wrong", applied=True)
        for skipped in [True, False]:
            self.state.set_app(1, skipped=skipped, orig_verified=skipped)
            undo.undo_all(self.env, self.state, self.games, mode="names", restart=False)
            self.assertEqual(self.acf.read_bytes(), original)

    def test_prepare_preserves_draft_and_skip(self):
        self.env.appinfo.write_bytes(monolithic({1: "中文一", 2: "中文二"}))
        self.state.set_app(2, skipped=True)
        draft = self.state.get_app(1)["zh_name"]
        with mock.patch.object(originals, "_backup_state"), mock.patch.object(
            originals, "fetch_store_originals", return_value={1: originals.OriginalNameResult(1, "官方", "ok")}
        ) as fetch:
            originals.prepare_undo(self.env, self.state)
        self.assertEqual(fetch.call_args.args[0], {1})
        self.assertEqual(self.state.get_app(1)["zh_name"], draft)

    def test_missing_is_not_a_success(self):
        result = apply.ApplyResult(names_expected=1)
        with mock.patch.object(apply.time, "sleep"):
            apply._reconcile_after_restart(self.env, self.state, {9: "缺失"}, result, None, restart=True)
        self.assertFalse(result.cache_ready)
        self.assertEqual(result.verify_failed, [9])
        self.assertNotIn("全部生效", apply.describe_result(result, "names"))
        self.close.assert_not_called()

    def test_backup_roundtrip_and_undeclared_members(self):
        path = self.base / "backup.zip"
        backup_bundle.export_backup(self.env, self.state, path)
        self.state.get_app(1)["zh_name"] = "修改"
        self.env.appinfo.write_bytes(monolithic({1: "New"}))
        backup_bundle.import_backup(self.env, self.state, path, restart=False)
        self.assertEqual(self.names().get(1), "One")
        self.assertEqual(self.state.get_app(1)["zh_name"], '中文 "甲" \\1')
        with zipfile.ZipFile(path, "a") as archive:
            self.assertFalse(any(n.endswith("localconfig.vdf") for n in archive.namelist()))
            archive.writestr("backup/appinfo/appinfo_00.vdf", b"extra")
        with self.assertRaises(backup_bundle.BackupError):
            backup_bundle.import_backup(self.env, self.state, path)

    def test_shard_crc_includes_prefix_and_suffix(self):
        path = self.base / "appinfo_00.vdf"
        for pre, post in [(b"abcd", b""), (b"", b"abcd")]:
            path.write_bytes(shard(1, "One", pre, post))
            sh = appinfo_shards.ShardFile.load(path)
            sh.set_name(1, "中文")
            data = sh.build()
            self.assertEqual(struct.unpack_from("<I", data, 36)[0], zlib.crc32(data[44:128 + len(TABLE)]))

    def test_shard_lock_list_cannot_target_unrelated_files(self):
        self.env.appinfo.unlink()
        self.env.shard_dir.mkdir()
        for appid in [1, 2]:
            (self.env.shard_dir / f"appinfo_0{appid}.vdf").write_bytes(shard(appid, "Game"))
        self.state.data["locked_shards"] = [str(self.acf)]
        self.apply(mode="names", selected={1}, lock_appinfo=True)
        self.assertFalse(apply.is_readonly(self.acf))
        self.assertEqual(guard.lock_state(self.env), (1, 2))
        self.assertEqual(self.names().get(2), "Game")

    def test_read_only_scan_never_saves(self):
        with mock.patch.object(service, "make_env", return_value=self.env):
            ctx = service.load_context({"all_known": True}, read_only=True)
        self.assertEqual(len(ctx.games), 2)
        self.assertFalse(state.STATE_PATH.exists())

    def test_malformed_state_is_preserved(self):
        state.STATE_PATH.write_bytes(b'{"apps":')
        with self.assertRaises(ValueError):
            state.State.load()
        self.assertEqual(state.STATE_PATH.read_bytes(), b'{"apps":')

    def test_dictionary_offline(self):
        game = metadata.GameInfo(282800, "100% Orange Juice", "Game")
        with mock.patch.object(providers, "_text", side_effect=AssertionError("network")):
            providers.translate_games_v2([game], self.state, use_network=False)
        self.assertEqual(self.state.get_app(game.appid)["zh_name"], "100%橙汁")

    def test_full_restore_recovers_saved_state_without_proxy(self):
        self.state.settings["proxy"] = "private-proxy"
        backup = self.apply(mode="names", selected={1}).backup
        self.assertNotIn("private-proxy", (backup / "state.json").read_text(encoding="utf-8"))
        apply.restore_backup(self.env, self.state, backup)
        self.assertEqual(self.names().get(1), "One")
        self.assertFalse(self.state.get_app(1).get("applied"))
        self.assertEqual(self.state.settings["proxy"], "private-proxy")

    def test_cross_account_restore_fails_before_close(self):
        backup = apply.backup(self.env, self.state, {})
        other = steamenv.SteamEnv(self.env.root, "234")
        self.running.return_value = True
        with self.assertRaises(apply.ApplyError):
            apply.restore_backup(other, self.state, backup)
        self.close.assert_not_called()

    def test_localized_edition_suffix_is_kept(self):
        self.assertEqual(translate.clean_text("《游戏（特别版）》"), "游戏（特别版）")
        self.assertEqual(translate.clean_text("游戏 [DLC]"), "游戏 [DLC]")

    def test_missing_cloud_directory_does_not_block_names(self):
        self.env.namespace_file.unlink()
        self.env.namespaces_file.unlink()
        self.env.cloudstorage.rmdir()
        self.env.exe.touch()
        self.env.check()
        self.apply(mode="names")
        self.assertFalse(self.env.cloudstorage.exists())
        self.assertEqual(self.names().get(2), "中文乙")

    def test_guard_recovers_disappearing_cache(self):
        self.running.return_value = True
        self.state.get_app(1)["applied"] = True
        self.close.side_effect = lambda *a, **kw: self.env.appinfo.unlink()
        result = guard.repair_drift(self.env, self.state, restart=True)
        self.assertEqual(result.repaired, 1)
        self.start.assert_called_once()
        self.assertEqual(self.names().get(2), "Two")
