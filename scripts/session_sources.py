"""Bounded, on-demand discovery. Project checks precede any search or indexing."""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
from hashlib import sha256
import struct
import io
import json
import os
import plistlib
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import time

import session_formats as formats
from session_access import ALL

SCOPE_CONTRACT_VERSION = 1

MIB = 1024 * 1024
MAX_VISITS = 18000
MAX_FILES = 600
MAX_BYTES = 160 * MIB
MAX_LINE = 4 * MIB
MAX_DECODED = 24 * MIB
MAX_SECONDS = 6
_CHECKPOINT = struct.Struct(">QI32s")  # complete bytes, last physical line, SHA-256
PATTERNS = {
    "codex": (".codex/sessions/*/*/*/rollout-*.jsonl",),
    "claude": (".claude/projects/*/*.jsonl",),
    "antigravity": tuple(f".gemini/{client}/brain/*/.system_generated/logs/transcript.jsonl"
                         for client in ("antigravity", "antigravity-cli", "antigravity-ide")),
    "deepseek": (".dsh/sessions/*/*/session*.jsonl*",),
}
WARNINGS = {
    "budget": "已达到本次读取上限，以下仅为部分结果，未命中不代表没有记录。",
    "pending": "部分会话尚未更新到索引。可继续更新后再查。",
    "candidates": "匹配较多，仅核对了部分候选。可添加关键词或缩小范围。",
    "invalid": "已跳过不完整或格式不受支持的记录。",
    "workspace": "部分会话无法确认唯一项目，已跳过。",
    "unavailable": "部分来源不可读取、已变化或不是普通本地文件。",
    "zstd": "部分 DSH 压缩会话无法解码。请使用桌面版或配置支持 Zstd 的本地运行时。",
}


class SkipFile(Exception):
    pass


@dataclass(frozen=True)
class File:
    source: str
    path: Path
    info: os.stat_result

    @property
    def variant(self):
        return self.path.parents[4].name if self.source == "antigravity" else self.source


def _regular(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and (os.name != "posix" or info.st_uid == os.getuid()))


def _safe_stat(path):
    info = path.lstat()
    if not _regular(info) or path.resolve(strict=True) != path:
        raise SkipFile("unavailable")
    return info


def _same(a, b):
    return (a.st_dev, a.st_ino, a.st_size, a.st_mtime_ns, a.st_ctime_ns) == (
        b.st_dev, b.st_ino, b.st_size, b.st_mtime_ns, b.st_ctime_ns)


def _open(item, home):
    """Pin each path component on POSIX, and check the opened file identity on all targets."""
    path = item.path
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if os.open in os.supports_dir_fd and hasattr(os, "O_DIRECTORY"):
        directory = os.open(home, flags | os.O_DIRECTORY)
        try:
            for part in path.relative_to(home).parts[:-1]:
                nxt = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = nxt
            fd = os.open(path.name, flags, dir_fd=directory)
        finally:
            os.close(directory)
    else:
        _safe_stat(path)
        fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not _regular(info) or not _same(info, item.info):
            raise SkipFile("unavailable")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _frames(data):
    """Check frame boundaries before decoding. Node can accept a truncated final
    block without reporting an error. Layout per RFC 8878, section 3.1.1.
    """
    pos = frames = blocks = 0
    while pos < len(data):
        frames += 1
        if (frames > 16384 or pos + 6 > len(data)
                or data[pos:pos + 4] != b"\x28\xb5\x2f\xfd"):
            raise SkipFile("zstd")
        flags = data[pos + 4]
        single = bool(flags & 32)
        if flags & 8 or (not single and data[pos + 5] >> 3 > 14):
            raise SkipFile("zstd")
        pos += 5 + int(not single) + (0, 1, 2, 4)[flags & 3]
        width = (int(single), 2, 4, 8)[flags >> 6]
        size = int.from_bytes(data[pos:pos + width], "little") + (256 if width == 2 else 0)
        if size > MAX_DECODED:
            raise SkipFile("budget")
        pos += width
        while True:
            blocks += 1
            if pos + 3 > len(data) or blocks > 65536:
                raise SkipFile("zstd")
            header = int.from_bytes(data[pos:pos + 3], "little")
            kind, length = (header >> 1) & 3, header >> 3
            if kind == 3 or length > 128 * 1024:
                raise SkipFile("zstd")
            pos += 3 + (1 if kind == 1 else length)
            if header & 1:
                break
        pos += flags & 4
        if pos > len(data):
            raise SkipFile("zstd")


def _codec_runtime():
    """Prefer an explicit absolute runtime, then this product's own macOS bundle.

    A standalone CLI may use the standard application installed on the same Mac.
    Never discover a decoder through PATH, cwd, a log path or arbitrary applications.
    """
    configured = os.environ.get("UNIFIED_MEMORY_ZSTD_NODE")
    if configured is not None:
        return configured if os.path.isabs(configured) else ""
    if sys.platform != "darwin":
        return ""
    root = Path(__file__).resolve().parents[1]
    contents = root.parents[1]
    if root.parts[-3:] != ("Contents", "Resources", "framework"):
        if (os.environ.get("UNIFIED_MEMORY_DISABLE_APP_FALLBACK") == "1"
                or not (root / ".unimem-cli.sha256").is_file()):
            return ""
        contents = Path("/Applications/Unified Memory.app/Contents")
    exe = contents / "MacOS" / "Unified Memory"
    try:
        if exe.resolve(strict=True) != exe or not os.access(exe, os.X_OK):
            return ""
        for part in (contents.parent, contents, exe.parent, exe):
            info = part.lstat()
            if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o002:
                return ""
        with (contents / "Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        if (info.get("CFBundleIdentifier") != "local.unifiedmemory.desktop"
                or info.get("CFBundleExecutable") != exe.name):
            return ""
        return str(exe)
    except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException):
        return ""


def _unpack(compressed, deadline):
    """Use a standard library when available, otherwise an explicitly trusted local Node."""
    _frames(compressed)
    try:
        from compression import zstd  # Python 3.14+
    except ImportError:
        zstd = None
    try:
        if zstd is not None:
            with zstd.open(io.BytesIO(compressed), "rb") as reader:
                result = reader.read(MAX_DECODED + 1)
        else:
            executable = _codec_runtime()
            if not os.path.isabs(executable):
                raise SkipFile("zstd")
            # Never search a workspace's PATH or inherit NODE_OPTIONS, auth or proxy settings.
            codec = Path(__file__).resolve().with_name("session_zstd.cjs")
            proc = subprocess.run([executable, str(codec)], cwd=codec.parent,
                                  input=compressed, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env={"ELECTRON_RUN_AS_NODE": "1", "NODE_NO_WARNINGS": "1"},
                                  timeout=max(.01, min(3, deadline - time.monotonic())))
            if proc.returncode:
                raise SkipFile("zstd")
            result = proc.stdout
    except (OSError, EOFError, ValueError, subprocess.SubprocessError):
        raise SkipFile("zstd") from None
    except Exception as exc:
        if zstd is not None and isinstance(exc, zstd.ZstdError):
            raise SkipFile("zstd") from None
        raise
    if not result or len(result) > MAX_DECODED:
        raise SkipFile("budget")
    return io.BytesIO(result)


def companion(item):
    folder = item.path.parents[2]
    return item.path.parents[4] / "conversations" / (folder.name + ".db")


class Scan:
    def __init__(self, grant, home=None, *, matches=None, limit=None, within=None, focus=None):
        self.selection = dict(matches=matches, limit=limit, within=within, focus=focus)
        self.home = (Path(home) if home else Path.home()).resolve()
        self.config_home = home
        self.grant = grant
        self.project = ""
        self.last_item = None
        self.positions = None  # populated only while indexing an entire file
        self.slices = None     # verified lookup hints for a stable, previously checked file
        self.segments = None
        self.resume = self.checkpoint = b""
        self.extended = False
        self.warnings = set()
        self.remaining = MAX_BYTES
        self.deadline = time.monotonic() + MAX_SECONDS
        self.visits = 0

    def _walk(self, root, parts):
        if self.visits >= MAX_VISITS or time.monotonic() > self.deadline:
            self.warnings.add("budget")
            return
        try:
            if not parts:
                info = root.lstat()
                if _regular(info):
                    yield root, info
                else:
                    self.warnings.add("unavailable")
                return
            if root.is_symlink():
                self.warnings.add("unavailable")
                return
            if not root.is_dir():
                return
            name, rest = parts[0], parts[1:]
            if "*" not in name:
                yield from self._walk(root / name, rest)
                return
            with os.scandir(root) as it:
                for entry in it:
                    self.visits += 1
                    if self.visits >= MAX_VISITS or time.monotonic() > self.deadline:
                        self.warnings.add("budget")
                        break
                    if fnmatch.fnmatchcase(entry.name, name):
                        yield from self._walk(Path(entry.path), rest)
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError):
            self.warnings.add("unavailable")

    def files(self, sources):
        items = []
        for source in sources:
            for pattern in PATTERNS[source]:
                for path, info in self._walk(self.home, pattern.split("/")):
                    if source == "deepseek" and not path.name.endswith((".jsonl", ".jsonl.zstd")):
                        continue
                    items.append(File(source, path, info))
        return sorted(items, key=lambda f: (-f.info.st_mtime_ns, f.source, f.path))

    def _check_time(self):
        if time.monotonic() >= self.deadline:
            raise SkipFile("budget")

    def _lines(self, stream, start=1):
        for number in range(start, 50001):
            self._check_time()
            if self.remaining <= 0:
                raise SkipFile("budget")
            raw = stream.readline(min(self.remaining, MAX_LINE) + 1)
            self.remaining -= len(raw)
            if not raw:
                return
            if len(raw) > MAX_LINE or self.remaining < 0:
                raise SkipFile("budget")
            if self.positions is not None:
                self.positions[number] = stream.tell() - len(raw)
            yield number, raw
        raise SkipFile("budget")

    def _indexed_codex(self, stream, item):
        """Append fast path. Verify the entire old prefix, never only size or mtime.

        Each new line still goes through the normal parser, including cwd checks.
        Early termination (e.g. a conflicting turn_context) invalidates the prefix.
        """
        digest = sha256()
        number = 0
        complete = False
        if self.resume and len(self.resume) == _CHECKPOINT.size:
            end, previous, expected = _CHECKPOINT.unpack(self.resume)
            if 0 < end < item.info.st_size and end < self.remaining and previous < 50000:
                header = stream.readline(min(end, MAX_LINE))
                digest.update(header)
                todo = end - len(header)
                while todo:
                    self._check_time()
                    chunk = stream.read(min(MIB, todo))
                    if not chunk:
                        raise SkipFile("unavailable")
                    digest.update(chunk)
                    todo -= len(chunk)
                self.remaining -= end
                if (digest.digest() == expected and header.endswith(b"\n") and header.strip()
                        and json.loads(header).get("type") == "session_meta"):
                    number = previous
                    yield 1, header
                else:
                    digest = sha256()
                    stream.seek(0)
        resumed = bool(number)
        for number, raw in self._lines(stream, number+1):
            digest.update(raw)
            complete = raw.endswith(b"\n")
            yield number, raw
        self.extended = resumed
        if complete and number and item.info.st_size >= 256 * 1024:
            self.checkpoint = _CHECKPOINT.pack(item.info.st_size, number, digest.digest())

    def _selected_lines(self, stream, item):
        # The native header identifies the workspace. For Claude it is on
        # each chosen row, for Antigravity it is a separate checked database.
        if item.source in ("codex", "deepseek"):
            for number, raw in self._lines(stream):
                if raw.strip():
                    yield number, raw
                    break
        for line, offset in self.slices:
            self._check_time()
            if not 0 <= offset < item.info.st_size or not 1 <= line <= 50000:
                raise SkipFile("unavailable")
            stream.seek(offset)
            raw = stream.readline(min(MAX_LINE, self.remaining) + 1)
            self.remaining -= len(raw)
            if not raw or len(raw) > MAX_LINE or self.remaining < 0:
                raise SkipFile("budget")
            yield line, raw

    def groups(self, rows):
        if self.segments is not None:
            yield from self.segments.groups(rows)
        elif rows or self.extended:
            yield self.project, rows

    def _read(self, item):
        self.project = ""
        self.last_item = None
        self.checkpoint = b""
        self.extended = False
        if self.positions is not None:
            self.positions.clear()
        wide = self.grant.project == ALL
        self.segments = (formats.ClaudeSegments(self.grant.includes)
                         if wide and item.source == "claude" else None)

        def bind(path):
            if not wide:
                return path == self.grant.project
            if not self.grant.includes(path):
                return False
            if self.project and self.project != path:
                raise SkipFile("workspace")
            self.project = path
            return True

        if item.source == "antigravity":
            meta = companion(item)
            try:
                prior = _safe_stat(meta)
                workspace = formats.agy_workspace(meta)
            except (OSError, ValueError, sqlite3.Error):
                raise SkipFile("workspace") from None
            if not bind(workspace):
                self.last_item = item
                return []
        with _open(item, self.home) as f:
            stream = f
            if item.path.suffix == ".zstd":
                if item.info.st_size > min(16 * MIB, self.remaining):
                    raise SkipFile("budget")
                raw = f.read(item.info.st_size)
                self.remaining -= len(raw)
                stream = _unpack(raw, self.deadline)
            if self.slices:
                lines = self._selected_lines(stream, item)
            elif self.positions is not None and item.source == "codex":
                lines = self._indexed_codex(stream, item)
            else:
                lines = self._lines(stream)
            rows = formats.parse(item.source, lines, bind if wide else self.grant.project,
                                 self.warnings.add, check_time=self._check_time,
                                 segments=self.segments, **self.selection)
            if self.segments is not None and rows:
                # A focused read only ever returns messages from one segment.
                self.project = self.segments.by_line[rows[0].line][1]
            if not _same(item.info, os.fstat(f.fileno())) or not _same(item.info, _safe_stat(item.path)):
                raise SkipFile("unavailable")
            if item.source == "antigravity" and not _same(prior, _safe_stat(meta)):
                raise SkipFile("unavailable")
            if wide and rows and not self.project:
                raise SkipFile("workspace")
            self.last_item = item
            return rows

    def messages(self, item):
        """Only an append to the same plain log warrants one full, budgeted retry."""
        try:
            try:
                return self._read(item)
            except SkipFile as exc:
                if str(exc) != "unavailable" or item.path.suffix != ".jsonl":
                    raise
                info = _safe_stat(item.path)
                if not os.path.samestat(item.info, info) or info.st_size <= item.info.st_size:
                    raise
                self._check_time()
                self.slices = None  # headers and project binding must be re-checked from scratch
                return self._read(File(item.source, item.path, info))
        except SkipFile as exc:
            self.warnings.add(str(exc))
        except (OSError, RuntimeError, ValueError):
            self.warnings.add("unavailable")
        return []
