"""Private, disposable candidate index. Evidence always comes from the original log.

No paths, query strings or message text go into SQLite. Terms are keyed fingerprints.
Use a contentless FTS5 table with no positions. The compact fingerprint list is needed
for FTS5's delete command on builds without contentless_delete (SQLite < 3.43).
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import blake2b, sha256
import os
import hmac
import re
import sqlite3
import stat
import time
import unicodedata

from library_paths import mounts_config_lock, state_base_dir
from session_access import ALL, SessionError, STALE, authorize
from session_sources import MAX_BYTES, MAX_FILES, Scan, SkipFile, companion, _safe_stat

SCOPE_CONTRACT_VERSION = 1
SCHEMA = 1
INDEX_ERROR = "会话索引暂不可用。请检查本机索引目录权限、磁盘空间和 SQLite FTS5 支持。"
BUSY = "另一项会话索引任务正在更新，请稍后再试。"
MAX_CANDIDATES = 48
MAX_MATCH_ROWS = 50000
MAX_INDEX_BYTES = 512 * 1024 * 1024
_MAX_BATCH_SECONDS = 4.0
_WORD = re.compile(r"[a-z0-9_]+")
_ALNUM = re.compile(r"[\W_]+", re.UNICODE)
_SCHEMA = """
CREATE TABLE logs(fid BLOB PRIMARY KEY, source TEXT, stamp BLOB, project BLOB, warnings TEXT, seal BLOB, checkpoint BLOB) WITHOUT ROWID;
CREATE TABLE turns(id INTEGER PRIMARY KEY, fid BLOB NOT NULL, line INTEGER, anchor BLOB,
                  role TEXT, stamp TEXT, size INTEGER, pos INTEGER, tokens BLOB, UNIQUE(fid,line));
CREATE VIRTUAL TABLE terms USING fts5(words, content='', detail=none, columnsize=0, tokenize='ascii');
"""


def _path(grant, home):
    folder = state_base_dir(home) / "session-search"
    suffix = sha256(bytes.fromhex(grant.key)).hexdigest()[:24]
    return folder / ("search-" + suffix + ".sqlite3")


def _private(path, directory=False):
    info = path.lstat()
    if (not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            or (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
        raise SessionError(INDEX_ERROR)


def discard(grant, home=None):
    """Retire one key generation, never a directory supplied by a caller."""
    path = _path(grant, home)
    try:
        if not path.parent.exists():
            return True
        _private(path.parent, directory=True)
        for suffix in ("", "-journal", "-shm", "-wal"):
            path.with_name(path.name + suffix).unlink(missing_ok=True)
        return True
    except (OSError, SessionError):
        return False


def summary(grant, home=None):
    """Local dashboard counts only. Never start discovery or create an index here."""
    path = _path(grant, home)
    db = None
    try:
        if not path.exists():
            return {}
        _private(path.parent, directory=True)
        _private(path)
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
            return {}
        filt = "source IN (" + ",".join("?" for _ in grant.sources) + ")"
        keys = [r[0] for r in db.execute("SELECT project FROM logs WHERE project IS NOT NULL AND " + filt, grant.sources)]
        projects, files = len({part for key in keys for part in _project_ids(key)}), len(keys)
        messages = db.execute("SELECT count(*) FROM turns JOIN logs USING(fid) WHERE " + filt, grant.sources).fetchone()[0]
        return dict(projects=projects, files=files, messages=messages)
    except (OSError, sqlite3.Error, SessionError):
        return {}
    finally:
        if db is not None:
            db.close()


def _open(grant, home):
    path = _path(grant, home)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _private(path.parent, directory=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    except FileExistsError:
        pass
    _private(path)
    for suffix in ("-journal", "-shm", "-wal"):
        file = path.with_name(path.name + suffix)
        if file.is_symlink() or file.exists():
            _private(file)
    return sqlite3.connect(str(path), timeout=.4)


@contextmanager
def connection(grant, home, *, mcp=False):
    db = None
    try:
        # Do not hold the settings lock during discovery, parsing or SQL updates.
        with mounts_config_lock(home=home):
            if grant != authorize(ALL, home=home, mcp=mcp):
                raise SessionError(STALE)
            db = _open(grant, home)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA journal_mode=DELETE")
        page = db.execute("PRAGMA page_size").fetchone()[0]
        db.execute(f"PRAGMA max_page_count={MAX_INDEX_BYTES // page}")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute(f"PRAGMA user_version={SCHEMA}")
        elif version != SCHEMA:
            raise SessionError(INDEX_ERROR)
        yield db
        if grant != authorize(ALL, home=home, mcp=mcp):
            raise SessionError(STALE)
        db.commit()
    except (sqlite3.Error, OSError, TimeoutError) as exc:
        if "locked" in str(exc).lower():
            raise SessionError(BUSY) from None
        raise SessionError(INDEX_ERROR) from None
    finally:
        if db is not None:
            db.close()
            # A revoke on platforms which cannot unlink an open database may
            # leave files until the writer closes. Keys never get reused.
            try:
                if grant != authorize(ALL, home=home):
                    discard(grant, home)
            except SessionError:
                discard(grant, home)


def project_key(grant, project):
    return blake2b(project.encode(), key=bytes.fromhex(grant.key), digest_size=8, person=b"project").digest()


def _project_ids(blob):
    return (blob[i:i+8] for i in range(0, len(blob), 8))


def _tokens(value, query=False):
    """An over-approximation of the literal matcher, verified again on read.

    All ASCII words (including identifiers) and adjacent alphanumerics after
    punctuation folding. The latter also cover two-character Chinese terms,
    mixed scripts, one-letter components and version strings.
    """
    value = unicodedata.normalize("NFKC", value).casefold()
    if query and _WORD.fullmatch(value) and value[0].isalnum() and value[-1].isalnum():
        return {"w" + value}
    chars = _ALNUM.sub("", value)
    pairs = {"b" + chars[i:i+2] for i in range(len(chars)-1)}
    if not query:
        pairs.update("w" + w for w in _WORD.findall(value) if len(w) >= 2)
    return pairs


def _fingerprints(key, tokens):
    return b"".join(blake2b(t.encode(), key=key, digest_size=8, person=b"term").digest() for t in tokens)


def _words(raw):
    return " ".join(raw[i:i+8].hex() for i in range(0, len(raw), 8))


def _delete(db, fid, keep=()):
    stale = [(row, _words(raw)) for row, line, raw in db.execute(
        "SELECT id,line,tokens FROM turns WHERE fid=?", (fid,)) if line not in keep]
    if stale:
        db.executemany("INSERT INTO terms(terms,rowid,words) VALUES ('delete',?,?)", stale)
        db.executemany("DELETE FROM turns WHERE id=?", ((row,) for row, _ in stale))
    db.execute("DELETE FROM logs WHERE fid=?", (fid,))


def _stamp(item):
    def parts(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns, s.st_mtime_ns)
    fields = parts(item.info)
    if item.source == "antigravity":
        path = companion(item)
        try:
            fields += parts(_safe_stat(path))
            for ext in ("-wal", "-journal"):
                side = path.with_name(path.name + ext)
                if side.is_symlink() or (side.exists() and side.stat().st_size):
                    return None
        except (OSError, RuntimeError, SkipFile):
            return None
    return blake2b(repr(fields).encode(), digest_size=16).digest()


def _seal(grant, fid, stamp, project, checkpoint):
    # Offsets may only be used against the exact file revision whose full
    # project metadata was validated during indexing.
    return blake2b(fid + stamp + (project or b"") + checkpoint, key=bytes.fromhex(grant.key),
                   digest_size=16, person=b"bound").digest()


def _replace(db, scan, item, fid, stamp, rows):
    grant, positions = scan.grant, scan.positions
    check_time = scan._check_time
    from session_recall import _anchor
    key = bytes.fromhex(grant.key)
    old = {} if scan.extended else {line: (digest, pos) for line, digest, pos in db.execute(
        "SELECT line,anchor,pos FROM turns WHERE fid=?", (fid,))}
    keep, inserts = set(), []
    for msg in rows:
        check_time()
        anchor = _anchor(grant, msg)
        if old.get(msg.line) == (anchor, positions[msg.line]):
            keep.add(msg.line)
        else:
            tokens = _fingerprints(key, _tokens(msg.text))
            inserts.append((fid, msg.line, anchor, msg.role, msg.timestamp, len(msg.text), positions[msg.line], tokens))
    if len(old) != len(keep):
        _delete(db, fid, keep)
    project_id = b"".join(sorted({project_key(grant, p) for p, _ in scan.groups(rows)})) or None
    checkpoint = scan.checkpoint if project_id and not scan.warnings else b""
    db.execute("INSERT OR REPLACE INTO logs VALUES(?,?,?,?,?,?,?)",
               (fid, item.source, stamp, project_id, ",".join(sorted(scan.warnings)),
                _seal(grant, fid, stamp, project_id, checkpoint), checkpoint))
    for data in inserts:
        check_time()
        cursor = db.execute("INSERT INTO turns(fid,line,anchor,role,stamp,size,pos,tokens) VALUES(?,?,?,?,?,?,?,?)", data)
        db.execute("INSERT INTO terms(rowid,words) VALUES(?,?)", (cursor.lastrowid, _words(data[-1])))
    return project_id


def _refresh(db, scan, sources, *, explicit=False):
    from session_recall import _identity
    grant = scan.grant
    if explicit:
        scan.deadline = time.monotonic() + 25
    else:
        scan.deadline = min(scan.deadline, time.monotonic() + _MAX_BATCH_SECONDS)
    files = {_identity(grant, f): f for f in scan.files(sources)}
    # Client enrollment can narrow without a policy write. Retire those rows,
    # but never evict an authorized source merely filtered out by this query.
    cached, retired = {}, []
    for fid, source, stamp, project, warning, seal, checkpoint in db.execute(
            "SELECT fid,source,stamp,project,warnings,seal,checkpoint FROM logs"):
        if source not in grant.sources:
            retired.append(fid)
        elif source in sources:
            cached[fid] = (stamp, project, warning, checkpoint, seal)
    for fid in retired:
        _delete(db, fid)
    # An incomplete directory walk is not evidence of deletion.
    if not scan.warnings:
        for fid in cached.keys() - files.keys():
            _delete(db, fid)
    active, changed, resume = {}, [], {}
    checked = skipped = updated = 0
    for fid, item in files.items():
        stamp = _stamp(item)
        if stamp is None:
            scan.warnings.add("workspace")
            skipped += 1
            if fid in cached:
                _delete(db, fid)
        elif fid not in cached:
            changed.append((fid, item, stamp))
        elif not hmac.compare_digest(cached[fid][4],
                                     _seal(grant, fid, cached[fid][0], cached[fid][1], cached[fid][3])):
            _delete(db, fid)
            changed.append((fid, item, stamp))
        elif cached[fid][0] != stamp:
            resume[fid] = cached[fid][3]
            changed.append((fid, item, stamp))
        else:
            checked += 1
            if cached[fid][1]:
                active[fid] = (item, cached[fid][1])
            if cached[fid][2]:
                scan.warnings.update(cached[fid][2].split(","))

    warnings = scan.warnings
    scan.positions = {}
    for fid, item, stamp in changed:
        if updated >= MAX_FILES or time.monotonic() >= scan.deadline or scan.remaining <= 0:
            break
        if item.info.st_size >= scan.remaining:
            if item.info.st_size >= MAX_BYTES:
                warnings.add("budget")
                skipped += 1
            continue
        scan.warnings = set()
        scan.resume = resume.get(fid, b"")
        rows = scan.messages(item)
        warnings.update(scan.warnings)
        if "budget" in scan.warnings and (scan.remaining <= 0 or time.monotonic() >= scan.deadline):
            break
        if scan.last_item and scan.last_item != item:
            # Scan accepted a complete, stable second read after a same-inode append.
            item = scan.last_item
            stamp = _stamp(item)
        if (not stamp or scan.last_item != item or _stamp(item) != stamp or
                scan.warnings.intersection({"budget", "unavailable", "workspace", "zstd"})):
            if fid in cached:
                _delete(db, fid)
            if not scan.warnings:
                warnings.add("unavailable")
            skipped += 1
            continue
        db.execute("SAVEPOINT log")
        try:
            project_id = _replace(db, scan, item, fid, stamp, rows)
        except SkipFile:
            db.execute("ROLLBACK TO log")
            break
        finally:
            db.execute("RELEASE log")
        updated += 1
        checked += 1
        if project_id:
            active[fid] = (item, project_id)
    scan.warnings = warnings
    pending = len(files) - checked - skipped
    if pending:
        warnings.add("pending")
    return active, dict(discovered=len(files), checked=checked, updated=updated, pending=pending,
                        skipped=skipped, projects=len({k for _, p in active.values() for k in _project_ids(p)}))


def _candidates(db, grant, query, active, role, within, project_id, warnings):
    # Never interpolate query syntax. Only lowercase hexadecimal digests reach MATCH.
    terms = unicodedata.normalize("NFKC", query).casefold().split()
    fingerprints = set().union(*(_tokens(t, query=True) for t in terms))
    raw = _fingerprints(bytes.fromhex(grant.key), sorted(fingerprints)[:32])
    match = " AND ".join(_words(raw).split())
    sql = ("SELECT t.fid,t.role,t.stamp,t.size,t.line,t.pos,t.anchor FROM terms JOIN turns t ON t.id=terms.rowid "
           "WHERE terms MATCH ?")
    args = [match]
    if role != "all":
        sql += " AND t.role=?"
        args.append(role)
    counts = {}
    hints = {}
    for i, (fid, speaker, stamp, size, line, pos, anchor) in enumerate(db.execute(sql, args)):
        if i >= MAX_MATCH_ROWS:
            warnings.add("candidates")
            break
        if fid not in active or (project_id and bytes.fromhex(project_id) not in _project_ids(active[fid][1])):
            continue
        if within and not within(stamp):
            continue
        hints.setdefault(fid, []).append((stamp, line, pos, anchor))
        row = counts.setdefault(fid, [0, set(), size, stamp])
        row[0] += 1
        row[1].add(speaker)
        row[2] = min(row[2], size)
        row[3] = max(row[3], stamp)

    def priority(fid):
        n, speakers, shortest, stamp = counts[fid]
        return (len(speakers) > 1, min(n, 4), shortest < 700, stamp, fid)

    result = sorted(counts, key=priority, reverse=True)
    if len(result) > MAX_CANDIDATES:
        warnings.add("candidates")
    candidates = []
    for fid in result[:MAX_CANDIDATES]:
        item, project = active[fid]
        recent = sorted(hints[fid], reverse=True)[:33]
        sample = {line: (pos, anchor) for _, line, pos, anchor in recent}
        for line, pos, anchor, stamp in db.execute(
                "SELECT line,pos,anchor,stamp FROM turns WHERE fid=? AND role='user' ORDER BY line DESC", (fid,)):
            if not within or within(stamp):
                sample[line] = (pos, anchor)
                break
        candidates.append((item, project, sample, len(hints[fid]) > len(recent)))
    return candidates


def verify(scan, candidate):
    """Offsets only save parsing. Never use cached text or trust a row number."""
    from session_recall import _anchor
    item, project, sample, truncated = candidate
    # A Claude context boundary can occur on a non-matching turn. Recheck
    # the complete run structure, even for an unchanged multi-directory log.
    if item.path.suffix != ".jsonl" or item.source == "claude":
        return scan.messages(item)
    scan.slices = sorted((line, loc[0]) for line, loc in sample.items())
    try:
        rows = scan.messages(item)
        if not scan.slices:  # file grew, Scan has already retried in full
            return rows
        if (rows and project_key(scan.grant, scan.project) == project
                and all(m.line in sample and _anchor(scan.grant, m) == sample[m.line][1] for m in rows)
                and (not truncated or sum(scan.selection["matches"](m.role, m.timestamp, m.text)
                                          for m in rows) >= 33)):
            return rows
    finally:
        scan.slices = None
    # Punctuation or token overlap may have produced only false candidates.
    # A limited sample cannot rule out an earlier literal match.
    return scan.messages(item)


def lookup(grant, home, *, query="", source="", role="all", within=None, project_id="", mcp=False):
    """Refresh a bounded batch. Only unchanged or freshly validated files can compete."""
    scan = Scan(grant, home)
    with connection(grant, home, mcp=mcp) as db:
        active, coverage = _refresh(db, scan, (source,) if source else grant.sources, explicit=not query)
        items = _candidates(db, grant, query, active, role, within, project_id, scan.warnings) if query else []
    return items, coverage, scan.warnings


def refresh(home=None):
    from session_sources import WARNINGS
    grant = authorize(ALL, home=home)
    _, coverage, warnings = lookup(grant, home)
    return {"coverage": coverage, "partial": bool(warnings), "warnings": [WARNINGS[k] for k in sorted(warnings)]}
