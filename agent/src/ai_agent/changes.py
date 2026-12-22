"""Changes to configuration files, shared by the root helper (changesd.py),
the MCP server (mcp_changes.py) and the command `ai-changes`.

Which files the agent may change is decided by the polkit rule
system/polkit/50-ai-changes.rules: AI_WRITABLE_FILES, minus
AI_PROTECTED_FILES. The lists are read from the rule file itself, so polkit,
the helper and the server cannot disagree. A few files are protected here as
well (HARD_PROTECTED), whatever the rule says.

Every change is recorded in /var/lib/ai-changes/<id>/:

    info.json   id, time, path, reason, the snapshot taken first, checksums
    before      the file as it was (absent if the change created it), 0600
    diff        unified diff of the change: 0644 if every user may read the
                file itself, otherwise 0600

so that it can be undone (undo), as long as nobody has changed the file
since.

    ai-changes                  list the changes, newest last
    ai-changes show <id>        the diff (needs root if the file is not for all to read)
    ai-changes undo <id>        put the file back (needs root)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

RULES = Path(os.environ.get("AI_CHANGES_RULES", "/etc/polkit-1/rules.d/50-ai-changes.rules"))
# World-readable copy for the MCP server, which runs as "ai".
RULES_COPY = Path(os.environ.get("AI_CHANGES_RULES_COPY", "/usr/share/ai/50-ai-changes.rules"))
STORE = Path(os.environ.get("AI_CHANGES_DIR", "/var/lib/ai-changes"))
# The file system root the paths are under (tests use a directory).
ROOT = Path(os.environ.get("AI_CHANGES_ROOT", "/"))

MAX_FILE = 256 * 1024
MAX_REASON = 300
KEEP = 200
ID_RE = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?$")
PATH_RE = re.compile(r"^/etc/[A-Za-z0-9._+@:=/-]+$")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+._-]{0,63}$")
REDACTED = "[REDACTED]"

# Never writable, whatever the rule says.
HARD_PROTECTED = (
    "/etc/ai/**", "/etc/polkit-1/**", "/etc/sudoers", "/etc/sudoers.d/**",
    "/etc/pam.d/**", "/etc/passwd*", "/etc/group*", "/etc/shadow*", "/etc/gshadow*",
    "/etc/systemd/system/**", "/etc/udev/**", "/etc/profile.d/**", "/etc/ld.so.*",
)


class ChangeError(Exception):
    pass


# -- policy -----------------------------------------------------------------

def _rule_list(text: str, name: str) -> list[str]:
    m = re.search(rf"var {name} = (\[.*?\]);", text, re.S)
    if not m:
        raise ChangeError(f"{name} not found in the polkit rule")
    return json.loads(m.group(1))


class Policy:
    def __init__(self, writable: list[str], protected: list[str], denied_packages: list[str]):
        self.writable = writable
        self.protected = list(protected) + [p for p in HARD_PROTECTED if p not in protected]
        self.denied_packages = denied_packages

    @classmethod
    def load(cls, path: Path) -> "Policy":
        try:
            text = path.read_text()
        except OSError as exc:
            raise ChangeError(f"cannot read {path}: {exc.strerror}") from None
        return cls(_rule_list(text, "AI_WRITABLE_FILES"), _rule_list(text, "AI_PROTECTED_FILES"),
                   _rule_list(text, "AI_DENIED_PACKAGES"))

    def may_write(self, path: str) -> bool:
        """The same decision as aiMayWrite() in the polkit rule."""
        if not valid_path(path):
            return False
        if any(path_matches(p, path) for p in self.protected):
            return False
        return any(path_matches(p, path) for p in self.writable)

    def may_install(self, name: str) -> bool:
        """The same decision as aiMayInstall() in the polkit rule."""
        return bool(PACKAGE_RE.match(name)) and name not in self.denied_packages


def path_matches(pattern: str, path: str) -> bool:
    """'*' is any characters except '/', '**' any characters."""
    parts = []
    for i, chunk in enumerate(pattern.split("**")):
        if i:
            parts.append(".*")
        parts.append("[^/]*".join(re.escape(s) for s in chunk.split("*")))
    return re.fullmatch("".join(parts), path) is not None


def valid_path(path: str) -> bool:
    return (isinstance(path, str) and bool(PATH_RE.match(path))
            and not re.search(r"/\.\.?(/|$)|//", path) and not path.endswith("/"))


# -- files ------------------------------------------------------------------

def _inside(root: Path, path: str) -> Path:
    return root / path.lstrip("/")


def check_target(path: str, root: Path = Path("/"), must_exist: bool | None = None) -> os.stat_result | None:
    """No symbolic link anywhere on the way, and a regular file (or nothing).
    Returns the file's stat, or None if it does not exist."""
    if not valid_path(path):
        raise ChangeError(f"not a path under /etc: {path!r}")
    cur = root
    parts = path.strip("/").split("/")
    for i, part in enumerate(parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            if must_exist:
                raise ChangeError(f"{path} does not exist") from None
            return None
        if stat.S_ISLNK(st.st_mode):
            raise ChangeError(f"{'/' + '/'.join(parts[:i + 1])} is a symbolic link: not followed")
        last = i == len(parts) - 1
        if not last and not stat.S_ISDIR(st.st_mode):
            raise ChangeError(f"{'/' + '/'.join(parts[:i + 1])} is not a directory")
        if last:
            if not stat.S_ISREG(st.st_mode):
                raise ChangeError(f"{path} is not a regular file")
            if must_exist is False:
                raise ChangeError(f"{path} exists already: change it with edit_config")
            if st.st_size > MAX_FILE:
                raise ChangeError(f"{path} is larger than {MAX_FILE // 1024} KiB")
            return st
    return None


def read_text(path: str, root: Path = Path("/")) -> str:
    data = _inside(root, path).read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ChangeError(f"{path} is not UTF-8 text") from None


def check_text(text: str, what: str) -> None:
    if REDACTED in text:
        raise ChangeError(f"{what} contains {REDACTED}: that is a hidden secret, not the "
                          "real text. Change only lines without secrets, or ask the user")
    if "\x00" in text:
        raise ChangeError(f"{what} contains a NUL character")
    if len(text.encode()) > MAX_FILE:
        raise ChangeError(f"{what} is larger than {MAX_FILE // 1024} KiB")


def apply_edit(text: str, old: str, new: str) -> str:
    """Replace `old`, which must occur exactly once, with `new`."""
    if not old:
        raise ChangeError("old_text is empty: quote the exact lines to replace")
    check_text(old, "old_text")
    check_text(new, "new_text")
    count = text.count(old)
    if count == 0:
        raise ChangeError("old_text does not occur in the file: read it again with "
                          "read_config and quote the lines exactly")
    if count > 1:
        raise ChangeError(f"old_text occurs {count} times: quote more of the surrounding "
                          "lines so that it is unique")
    return text.replace(old, new, 1)


def make_diff(path: str, before: str | None, after: str | None) -> str:
    a = (before or "").splitlines(keepends=True)
    b = (after or "").splitlines(keepends=True)
    lines = difflib.unified_diff(a, b, "/dev/null" if before is None else f"a{path}",
                                 "/dev/null" if after is None else f"b{path}")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in lines)


def owner_of(st: os.stat_result | None) -> tuple[int, int, int] | None:
    """(mode, uid, gid) of a file, for write_file."""
    return (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid) if st else None


def write_file(path: str, text: str, root: Path = Path("/"),
               owner: tuple[int, int, int] | None = None) -> None:
    """Replace the file atomically, keeping owner and mode (new files: root, 0644).
    Missing directories under /etc are created (root, 0755)."""
    target = _inside(root, path)
    target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.ai-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        mode, uid, gid = owner or (0o644, 0, 0)
        os.chmod(tmp, mode)
        if os.geteuid() == 0:
            os.chown(tmp, uid, gid)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def sha256(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode()).hexdigest()


# -- the record of changes ----------------------------------------------------

def _now() -> _dt.datetime:
    return _dt.datetime.now().astimezone()


def clean_reason(reason: str) -> str:
    reason = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", reason or "").split())[:MAX_REASON]
    if not reason:
        raise ChangeError("give a reason: it is recorded with the change")
    return reason


def anyone_may_read(path: str, mode: int | None, root: Path) -> bool:
    """Whether every user may read the file: then its diff is no secret
    either. Without a mode it is a new file, written 0644 (write_file)."""
    if mode is not None and not mode & 0o004:
        return False
    for d in Path(path).parents:
        try:
            if not _inside(root, str(d)).stat().st_mode & 0o001:
                return False
        except OSError:
            return False
    return True


def record(path: str, before: str | None, after: str | None, reason: str,
           before_stat: os.stat_result | None, by: str, snapshot: str | None,
           undoes: str | None = None, store: Path | None = None,
           root: Path | None = None, mode_after: int | None = None) -> dict:
    """`mode_after` is for a file that did not exist and got another mode
    than 0644 (undoing a removal)."""
    store = store or STORE
    store.mkdir(mode=0o755, parents=True, exist_ok=True)
    base = _now().strftime("%Y%m%d-%H%M%S")
    change_id, n = base, 1
    while True:
        try:
            (store / change_id).mkdir(mode=0o755)
            break
        except FileExistsError:
            n += 1
            change_id = f"{base}-{n}"
    d = store / change_id
    info = {
        "id": change_id, "time": _now().isoformat(timespec="seconds"), "path": path,
        "reason": reason, "by": by, "snapshot": snapshot, "undoes": undoes,
        "created": before is None, "removed": after is None,
        "mode": stat.S_IMODE(before_stat.st_mode) if before_stat else None,
        "uid": before_stat.st_uid if before_stat else None,
        "gid": before_stat.st_gid if before_stat else None,
        "sha256_before": sha256(before), "sha256_after": sha256(after),
    }
    # The diff can be read by all if the file could (the log program shows it
    # without asking for a password); what undo needs is root's alone.
    seen = stat.S_IMODE(before_stat.st_mode) if before_stat else mode_after
    diff_mode = 0o644 if anyone_may_read(path, seen, root or ROOT) else 0o600
    for name, text, mode in (("before", before, 0o600),
                             ("diff", make_diff(path, before, after), diff_mode)):
        if text is not None:
            fd = os.open(d / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                os.fchmod(f.fileno(), mode)
    tmp = d / "info.json.tmp"
    tmp.write_text(json.dumps(info, indent=2) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, d / "info.json")
    prune(store)
    return info


def list_changes(store: Path | None = None) -> list[dict]:
    store = store or STORE
    if not store.is_dir():
        return []
    out = []
    for d in store.iterdir():
        if ID_RE.match(d.name):
            try:
                out.append(json.loads((d / "info.json").read_text()))
            except (OSError, ValueError):
                continue
    return sorted(out, key=lambda i: (i["time"], i["id"]))


def get(change_id: str, store: Path | None = None) -> dict:
    store = store or STORE
    if not ID_RE.match(change_id or ""):
        raise ChangeError(f"invalid change id: {change_id!r}")
    try:
        return json.loads((store / change_id / "info.json").read_text())
    except (OSError, ValueError):
        raise ChangeError(f"no change {change_id} (see list_changes)") from None


def prune(store: Path, keep: int = KEEP) -> None:
    changes = list_changes(store)
    for info in changes[:max(0, len(changes) - keep)]:
        shutil.rmtree(store / info["id"], ignore_errors=True)


def undo_plan(change_id: str, root: Path = Path("/"), store: Path | None = None) -> tuple[dict, str | None]:
    """The change and the text to put back (None: remove the file). Refuses if
    the file has changed since."""
    store = store or STORE
    info = get(change_id, store)
    st = check_target(info["path"], root)
    current = read_text(info["path"], root) if st else None
    if sha256(current) != info["sha256_after"]:
        raise ChangeError(f"{info['path']} has changed since {change_id}: not undone. "
                          f"Compare by hand: sudo ai-changes show {change_id}")
    if info["created"]:
        return info, None
    try:
        return info, (store / change_id / "before").read_text(encoding="utf-8")
    except OSError as exc:
        raise ChangeError(f"the saved copy of {info['path']} cannot be read: {exc.strerror}") from None


def apply_undo(info: dict, text: str | None, root: Path = Path("/")) -> None:
    if text is None:
        _inside(root, info["path"]).unlink()
        return
    owner = (info["mode"], info["uid"] or 0, info["gid"] or 0) if info["mode"] is not None else None
    write_file(info["path"], text, root, owner)


def undo(change_id: str, user: str, root: Path | None = None,
         store: Path | None = None) -> tuple[dict, dict]:
    """A person undoes a change: (the change, the new one that undid it)."""
    root = root or ROOT
    info, text = undo_plan(change_id, root, store)
    st = check_target(info["path"], root)       # None if the change removed it
    before = read_text(info["path"], root) if st else None
    apply_undo(info, text, root)
    return info, record(info["path"], before, text, f"undo of {change_id}", st, user, None,
                        undoes=change_id, store=store, root=root, mode_after=info["mode"])


def public(info: dict) -> dict:
    keys = ("id", "time", "path", "reason", "by", "snapshot", "undoes", "created", "removed")
    return {k: info.get(k) for k in keys}


# -- ai-changes ----------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-changes",
                                description="Changes the AI agent made to files in /etc.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list", help="all recorded changes (default)")
    s = sub.add_parser("show", help="the diff of a change (root, if the file is secret)")
    s.add_argument("id")
    s = sub.add_parser("undo", help="put the file back as it was before a change (root)")
    s.add_argument("id")
    args = p.parse_args(argv)
    try:
        if args.cmd in (None, "list"):
            rows = list_changes()
            if not rows:
                print("no changes recorded")
            for i in rows:
                what = "created" if i["created"] else "removed" if i["removed"] else "changed"
                extra = f" (undoes {i['undoes']})" if i.get("undoes") else ""
                print(f"{i['id']:20} {i['by']:7} {what:8} {i['path']}{extra}\n"
                      f"{'':20} {i['reason']}"
                      + (f"\n{'':20} snapshot {i['snapshot']}" if i.get("snapshot") else ""))
            return 0
        if args.cmd == "show":
            get(args.id)
            sys.stdout.write((STORE / args.id / "diff").read_text())
            return 0
        if os.geteuid() != 0:
            raise ChangeError("undo needs root: sudo ai-changes undo " + args.id)
        info, rec = undo(args.id, os.environ.get("SUDO_USER") or "root")
        print(f"{info['path']} is back as before {args.id} (recorded as {rec['id']})")
        return 0
    except PermissionError as exc:
        print(f"ai-changes: {exc.filename}: permission denied (use sudo)", file=sys.stderr)
        return 1
    except ChangeError as exc:
        print(f"ai-changes: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
