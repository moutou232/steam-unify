"""Portable backup bundle: export/import a Steam library snapshot as a zip."""

from __future__ import annotations

import json
import os
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import apply, cache, steamenv
from .state import APP_VERSION, State

FORMAT = "steam-unify-backup"
FORMAT_VERSION = 1
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_FILES = 5000


class BackupError(Exception):
    pass


@dataclass
class ExportResult:
    path: Path
    files: int
    size: int
    cache_kind: str
    account: str


@dataclass
class ImportResult:
    path: Path
    files: int
    state_restored: bool
    cache_kind: str
    account: str


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _zip_add_tree(zf: zipfile.ZipFile, root: Path, arc_root: str) -> int:
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_file():
            arc = f"{arc_root}/{path.relative_to(root).as_posix()}"
            zf.write(path, arc)
            count += 1
    return count


def export_backup(
    env: steamenv.SteamEnv,
    state: State,
    path: Path,
    log: Callable[[str], None] | None = None,
) -> ExportResult:
    cache_info = cache.AppInfoCache.detect(env).require()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="steam-unify-backup-") as td:
        temp = Path(td)
        auto_dir = apply.backup(
            env, state, steamenv.installed_apps(env.root), base=temp
        )
        manifest_path = auto_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
        files = []
        for file in sorted(auto_dir.rglob("*")):
            if file.is_file() and file.name != "manifest.json":
                files.append({
                    "path": file.relative_to(auto_dir).as_posix(),
                    "size": file.stat().st_size,
                    "sha256": _sha256(file),
                })
        manifest.update({
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "app_version": APP_VERSION,
            "created": int(time.time()),
            "account": env.account,
            "cache_kind": cache_info.kind.value,
            "state_version": int(state.data.get("version", 0)),
            "files": files,
        })
        (auto_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (auto_dir / "README.txt").write_text(
            "Steam 统译备份文件。包含 Steam 本地缓存和个人游戏状态，"
            "请勿上传到公共网络。\n",
            encoding="utf-8",
        )
        tmp_zip = path.with_name(path.name + ".tmp")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            count = _zip_add_tree(zf, auto_dir, "backup")
        try:
            peek_backup(tmp_zip)
            tmp_zip.replace(path)
        finally:
            tmp_zip.unlink(missing_ok=True)
        size = path.stat().st_size
    if log:
        log(f"备份已导出：{path}（{size / 1024 / 1024:.1f} MB）")
    return ExportResult(path, count, size, cache_info.kind.value, env.account)


def _reserved(part: str) -> bool:
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return Path(part).is_reserved()


def _validate_member(name: str) -> None:
    if (not isinstance(name, str) or "\\" in name or ":" in name
            or any(part in {"", ".", ".."} or part.endswith((" ", "."))
                   or _reserved(part) for part in name.split("/"))):
        raise BackupError(f"备份包包含不安全路径：{name}")
    if len(name) > 300:
        raise BackupError(f"备份包路径过长：{name[:80]}")


def peek_backup(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise BackupError("备份文件不存在")
    if path.stat().st_size > MAX_ZIP_BYTES:
        raise BackupError("备份文件过大")
    try:
        zf = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise BackupError(f"不是有效的 zip 备份：{exc}") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise BackupError("备份文件数量过多")
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES * 3:
            raise BackupError("备份解压后过大")
        for info in infos:
            _validate_member(info.filename)
        names = {i.filename for i in infos}
        if len({n.casefold() for n in names}) != len(infos):
            raise BackupError("备份包包含重复文件")
        if "backup/manifest.json" not in names:
            raise BackupError("备份包缺少 manifest.json")
        try:
            manifest = json.loads(zf.read("backup/manifest.json").decode("utf-8"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BackupError("manifest.json 损坏") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise BackupError("不是 Steam 统译备份文件")
        if manifest.get("format_version") != FORMAT_VERSION:
            raise BackupError("不支持的备份格式版本")
        return manifest


def import_backup(
    env: steamenv.SteamEnv,
    state: State,
    path: Path,
    restart: bool = True,
    log: Callable[[str], None] | None = None,
) -> ImportResult:
    path = Path(path)
    manifest = peek_backup(path)
    current = cache.AppInfoCache.detect(env).require()
    backup_kind = str(manifest.get("cache_kind") or "")
    if backup_kind != current.kind.value:
        raise BackupError(
            f"备份使用 {backup_kind} 缓存，当前 Steam 使用 {current.kind.value}；"
            "为避免损坏，跨缓存格式的备份不能直接导入。"
        )
    backup_account = str(manifest.get("account") or "")
    if backup_account != env.account:
        raise BackupError(
            f"备份账号为 {backup_account}，当前 Steam 账号为 {env.account}；"
            "为避免收藏集错乱，请切换到对应账号后再导入。"
        )
    items = manifest.get("files")
    if not isinstance(items, list) or not items:
        raise BackupError("备份缺少文件清单")
    with tempfile.TemporaryDirectory(prefix="steam-unify-import-") as td:
        backup_dir = Path(td) / "backup"
        with zipfile.ZipFile(path) as zf:
            files = {}
            for item in items:
                if not isinstance(item, dict):
                    raise BackupError("备份文件清单损坏")
                rel = item.get("path")
                _validate_member(rel)
                member = "backup/" + rel
                if member in files or member in {"backup/manifest.json", "backup/README.txt"}:
                    raise BackupError("备份文件清单重复或包含保留文件")
                files[member] = item
            actual = set(zf.namelist()) - {"backup/manifest.json", "backup/README.txt"}
            if actual != set(files):
                raise BackupError("备份内容与清单不一致")
            for member, item in files.items():
                if zf.getinfo(member).file_size != item.get("size"):
                    raise BackupError(f"备份文件大小不匹配：{member}")
                file = Path(zf.extract(member, td))
                if _sha256(file) != item.get("sha256"):
                    raise BackupError(f"备份文件校验失败：{member}")

        try:
            data = json.loads((backup_dir / "state.json").read_text(encoding="utf-8"))
            imported = State.from_saved_data(data)
            imported.data["settings"] = state.settings
            if str(data.get("account", env.account)) != env.account:
                raise BackupError("state.json 的 Steam 账号与当前账号不一致")
            mono = apply._find_backup_file(backup_dir, env, "appinfo.vdf", ["appcache", "steamapps"])
            if current.kind == cache.CacheKind.MONOLITHIC:
                if not mono:
                    raise BackupError("缺少单文件缓存")
                cache.AppInfoCache(current.kind, appinfo_path=mono).load_appinfo()
            else:
                if mono:
                    raise BackupError("分片备份中包含冲突的单文件缓存")
                shards = cache.AppInfoCache(current.kind, shard_dir=backup_dir / "appinfo").load_shards()
                if shards.warnings:
                    raise BackupError("备份中存在无法读取的分片")
        except BackupError:
            raise
        except Exception as exc:
            raise BackupError(f"备份数据不完整或无法读取：{exc}") from exc

        installed = steamenv.installed_apps(env.root)
        apply.preflight_writable(env, installed=installed)
        was_running = steamenv.steam_running()
        safety = apply.backup(env, state, installed)
        previous = state.data
        try:
            if was_running:
                steamenv.close_steam(env, log=log)
            try:
                count = apply._restore_files(env, state, backup_dir, restore_state=False)
                state.data = imported.data
                state.data["locked_shards"] = [p.name for p in cache.readonly_shards(env.shard_dir)]
                state.save()
            except Exception as exc:
                state.data = previous
                try:
                    apply._restore_files(env, state, safety, restore_state=False)
                except Exception as rollback:
                    raise BackupError(f"导入和回滚均失败：{rollback}。安全备份位于 {safety}") from exc
                raise
        except Exception:
            if was_running and not steamenv.steam_running():
                steamenv.start_steam(env)
            raise
        if log:
            log(f"已导入 {count} 个文件（安全备份：{safety}）")
        if restart:
            steamenv.start_steam(env)
    return ImportResult(path, count, True, backup_kind, backup_account)
