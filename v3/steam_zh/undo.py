"""Restore exact local pre-apply names independently of store metadata."""

from __future__ import annotations

from copy import deepcopy
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import apply, cache, category_state, collections, steamenv, vdftext
from .state import State


@dataclass
class UndoResult:
    backup: Path | None = None
    names_restored: int = 0
    names_skipped: int = 0
    categories_cleared: int = 0
    collections_deleted: int = 0
    warning: list[str] = field(default_factory=list)
    steam_restarted: bool = False


def is_restored(rec: dict) -> bool:
    return rec.get("source") == "original" and (
        rec.get("restored") or not rec.get("zh_name") or rec.get("zh_name") == rec.get("orig_name")
    )


def restore_target(rec: dict) -> str:
    """Prefer the on-disk name recorded just before the first explicit apply."""
    if rec.get("skipped") or is_restored(rec):
        return ""
    return str(rec.get("pre_apply_name") or "")


def missing_snapshot(rec: dict) -> bool:
    return bool(
        (rec.get("applied") or rec.get("applied_at"))
        and not rec.get("skipped")
        and not is_restored(rec)
        and not rec.get("pre_apply_name")
    )


def undo_all(
    env: steamenv.SteamEnv,
    state: State,
    games: list,
    *,
    mode: str = "both",
    restart: bool = True,
    progress: Callable[[str], None] | None = None,
    log: Callable[[str], None] | None = None,
) -> UndoResult:
    if mode not in ("names", "categories", "both"):
        raise ValueError(f"unknown undo mode: {mode}")
    result = UndoResult()
    if mode == "names" and not any(restore_target(r) for r in state.apps.values()):
        result.names_skipped = sum(missing_snapshot(r) for r in state.apps.values())
        return result
    need_appinfo = mode != "categories"
    cache_info = cache.AppInfoCache.detect(env)
    if need_appinfo:
        cache_info.require(env.root)
    snapshot = cache.CacheSnapshot.capture(cache_info) if need_appinfo else None
    previous = deepcopy(state.data)
    installed = steamenv.installed_apps(env.root)
    apply.preflight_writable(
        env, include_appinfo=need_appinfo, include_collections=mode != "names", installed=installed
    )
    was_running = steamenv.steam_running()
    result.backup = apply.backup(env, state, installed)
    if log:
        log(f"复原前已备份到 {result.backup}")
    if was_running:
        if log:
            log("Steam 正在运行，正在自动关闭 ...")
        try:
            steamenv.close_steam(env, log=log)
            time.sleep(2.0)
            if snapshot is not None:
                snapshot = snapshot.after_shutdown(env, result.backup)
        except Exception:
            if not steamenv.steam_running():
                try:
                    steamenv.start_steam(env)
                except Exception:
                    pass
            raise

    try:
        if snapshot:
            apply.unlock_cache(snapshot.info)
            state.data["locked_shards"] = []
        restore_acfs: dict[int, str] = {}
        restored_names: dict[int, str] = {}
        appids = sorted(int(a) for a in state.apps.keys())
        total = max(1, len(appids))
        ss = snapshot.shards if snapshot else None
        ai = snapshot.app_info if snapshot else None
        changed_appinfo = False

        for index, appid in enumerate(appids, 1):
            rec = state.get_app(appid)
            if rec.get("skipped"):
                continue
            orig = restore_target(rec)
            if mode != "names" and category_state.get_categories(rec):
                result.categories_cleared += 1

            if mode != "categories" and orig:
                view = ss if ss is not None else ai
                current = view.get_name(appid)
                if current is None:
                    result.names_skipped += 1
                else:
                    restored_names[appid] = orig
                    if rec.get("pre_apply_acf"):
                        restore_acfs[appid] = rec["pre_apply_acf"]
                    if current != orig:
                        view.set_name(appid, orig)
                        changed_appinfo = True
                    if "pre_apply_localized" in rec:
                        mapping = rec["pre_apply_localized"] or {}
                        if (view.get_localized(appid) or {}) != mapping:
                            view.remove_localized(appid)
                            if mapping:
                                view.restore_localized(appid, mapping)
                            if (view.get_localized(appid) or {}) != mapping:
                                raise apply.ApplyError(f"{appid} 的改名前语言映射无法完整恢复")
                            changed_appinfo = True
                    result.names_restored += 1
                    rec.update(
                        zh_name=orig,
                        source="original",
                        detail="已一键复原",
                        locked=True,
                        applied=False,
                        restored=True,
                    )
                    for key in (
                        "translated_at",
                        "applied_at",
                        "pre_apply_name",
                        "pre_apply_acf",
                        "pre_apply_localized",
                    ):
                        rec.pop(key, None)
            elif mode != "categories" and missing_snapshot(rec):
                result.names_skipped += 1

            if mode != "names":
                category_state.set_categories(rec, [], source="undo", locked=True)
            if progress:
                progress(f"恢复 {index}/{total}")
            if log and index % 40 == 0:
                log(f"恢复进度 {index}/{total}")

        if changed_appinfo:
            apply.save_names(snapshot)
            apply._verify_cache_written(snapshot, list(restored_names), restored_names)

        for appid, orig in restore_acfs.items():
            acf = installed.get(appid, {}).get("acf")
            if isinstance(acf, Path) and acf.is_file():
                try:
                    vdftext.update_appmanifest(acf, orig)
                except (OSError, UnicodeError, vdftext.VDFTextError) as exc:
                    raise apply.ApplyError(f"无法恢复安装清单 {acf.name}：{exc}") from exc

        # Undo removes all static non-system user collections.  Steam uses
        # collection membership for categories, so leaving same-name/adopted
        # collections behind would leave games categorized.
        if mode != "names":
            ns = collections.load_json_array(env.namespace_file)
            deleted, version = collections.tombstone_category_collections(ns)
            if deleted:

                def write_collections() -> None:
                    collections.write_json_array(env.namespace_file, ns)
                    collections.update_namespaces_version(env.namespaces_file, 1, version)

                apply._retry_write(write_collections)
                result.collections_deleted = len(deleted)
            state.collections.clear()
            state.collection_ids.clear()
            state.collection_owned.clear()

        state.save()
        if log:
            log(
                f"复原完成：名称 {result.names_restored}，"
                f"分类 {result.categories_cleared}，收藏集 {result.collections_deleted}"
            )
    except Exception:
        if result.backup:
            try:
                apply._restore_files(env, state, result.backup, restore_state=False, mode=mode)
                if log:
                    log("复原失败，已自动回滚到复原前备份")
            except Exception as exc:
                if log:
                    log(f"复原失败且回滚失败：{exc}")
        state.data = previous
        if (was_running or restart) and not steamenv.steam_running():
            try:
                steamenv.start_steam(env)
            except Exception:
                pass
        raise

    if restart:
        steamenv.start_steam(env)
        result.steam_restarted = True
        if log:
            log("已重新启动 Steam")
    return result
