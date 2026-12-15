"""Credential-unreadable task verification; Linux Landlock, fail closed.

Prepare in the parent, enforce in the forked child before exec. No candidate
code runs before enforcement. No capabilities, mount changes or second uid.

THE SHAPE IS "DENY CREDENTIALS ONLY" (owner ruling 2026-12-15, 03Q round 3):
a worker is in Docker precisely so it may read broadly and download its
prerequisites. Landlock is an allowlist, so "everything except X" is built by
STRUCTURE: every entry of `/` is granted except the ones on the path to a
credential root; inside each such ancestor every entry is granted except the
next one on that path; the credential roots themselves and their ancestors
get no rule. Another process's environment, memory and descriptors stay
unreadable because Landlock refuses ptrace-mode access from inside the domain
to any process outside it. See LANDLOCK-VERIFICATION.md for the exact rules.
Read/execute/list rights are what is handled; REFER permits moves within
granted trees. Ordinary write policy remains the worker's; the network is not
restricted.
"""
import ctypes
import errno
import os
import platform
import re
import stat
import sys


MOUNTINFO_VARIABLE = "BATON_VERIFICATION_MOUNTINFO"
ACCOUNTING_VARIABLE = "BATON_PROCESS_ACCOUNTING"
_DISK_SCRATCH = "/scratch"
# The disk root a verification run was given, by the two names the suites and
# gates already read (tests/manager/disk_roots.py, tools/environment.py and
# tests/tools/test_stack.py). The adapter declares both names; the root is
# readable like everything else, and one overlapping a credential root
# refuses verification outright (the overlap refusal below).
DISK_ROOT_VARIABLES = ("BATON_V12_DISK_ROOT", "BATON_V12_STACK_TEST_ROOT")
# Always a credential root, whatever the caller names.
CREDENTIAL_ROOTS = ("/run/baton/credentials",)
# Public worker-image topology declaration; no credential and no process state.
# claude_agent.LAYOUT_MARKER names the same file. Tests running the adapter's
# own code inside the confined verifier read it; see LANDLOCK-VERIFICATION.md.
_PUBLIC_RUNTIME_FILES = ("/opt/baton/verifier-layout-marker.json",)


class IsolationError(OSError):
    """Verification did not start because credential isolation was unavailable."""


class Ruleset(ctypes.Structure):
    _fields_ = [('fs', ctypes.c_uint64)]


class Beneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [('access', ctypes.c_uint64), ('fd', ctypes.c_int32)]


class Boundary:
    def __init__(self, *, cwd, environment, pass_fds, forbidden):
        self.fd = None
        self.pinned = None
        try:
            if platform.system() != 'Linux' or platform.machine() not in ('x86_64', 'aarch64'):
                raise IsolationError('verification isolation requires Linux Landlock')
            self.libc = ctypes.CDLL(None, use_errno=True)
            if self._call(444, 0, 0, 1) < 3:
                raise IsolationError('verification isolation requires Landlock ABI >= 3')
            # Handled: execute, read file, list directory and REFER. REFER is
            # denied by Landlock even when omitted from handled rights; allow
            # cross-directory rename/link within granted trees, otherwise
            # ordinary fixture moves fail with EXDEV.
            rights = 1 | 4 | 8 | (1 << 13)
            rule = Ruleset(rights)
            self.fd = self._call(444, ctypes.byref(rule), ctypes.sizeof(rule), 0)
            denied = sorted(set(os.path.realpath(p) for p in (*forbidden, *CREDENTIAL_ROOTS)))
            if '/' in denied:
                raise IsolationError('a credential root cannot be the filesystem root')
            # The explicitly named roots below are already inside a granted
            # tree in the ordinary case; they stay so that a named root which
            # OVERLAPS a credential root still refuses verification outright,
            # and so that nested verification (whose ancestors may be
            # unlistable) still reaches them.
            roots = ['/usr', '/bin', '/lib', '/lib64', '/etc', sys.prefix]
            # Field workers expose task-private executable disk scratch here;
            # the fixed verifier TMPDIR is a noexec tmpfs. Ordinary suites need
            # this fallback, but never grant it over a selected credential or
            # provider-home subtree (including nested test/verifier fixtures).
            for optional in (_DISK_SCRATCH, "/dev/shm"):
                scratch = os.path.realpath(optional)
                if os.path.isdir(scratch) and not any(os.path.commonpath((scratch, blocked)) in (scratch, blocked) for blocked in denied):
                    roots.append(scratch)
            # A missing cwd grants nothing. Let the process launcher report its
            # ordinary FileNotFoundError (and preserve injected runner semantics).
            # If created later, it still has no grant from this ruleset.
            if os.path.exists(cwd):
                roots.append(cwd)
            roots += [environment[key] for key in ('HOME', 'TMPDIR', 'XDG_CACHE_HOME', 'PYTHONPYCACHEPREFIX') if key in environment]
            for name in DISK_ROOT_VARIABLES:
                given = environment.get(name)
                if not given:
                    continue
                roots.append(given)
            roots += environment.get('PYTHONPATH', '').split(os.pathsep) if environment.get('PYTHONPATH') else []
            # A passed descriptor is allowed only for a verification directory.
            # This also supports the legacy /proc/self/fd/N environment spelling:
            # Landlock checks the resolved target, not the symlink's spelling.
            roots += [f'/proc/self/fd/{fd}' for fd in pass_fds]
            # EVERYTHING EXCEPT THE CREDENTIAL ROOTS, by structure.
            self.granted = self._grant_all_but(denied, rights, [os.path.realpath(p) for p in roots])
            for path in sorted(set(os.path.realpath(p) for p in roots)):
                if not os.path.exists(path) and path in ('/lib64',):
                    continue
                if any(os.path.commonpath((path, blocked)) in (path, blocked) for blocked in denied):
                    raise IsolationError('verification read root overlaps protected credentials')
                self._allow(path, rights, directory=True)
            for path in ('/dev/null', '/dev/urandom', '/dev/random', '/dev/ptmx'):
                self._allow(os.path.realpath(path), 4, directory=False)
            for path in _PUBLIC_RUNTIME_FILES:
                # A symlinked marker grants nothing rather than widening the
                # boundary to its target or refusing verification outright.
                if os.path.isfile(path) and not os.path.islink(path):
                    self._allow(path, 4, directory=False)
            self._allow('/dev/pts', 4 | 8, directory=True)
            # Grant exactly the supervising process's live mount table, not
            # /proc/self (which resolves to a different inode after fork/exec).
            # The supervisor stays alive while the verifier and its children
            # run in the same mount namespace. Nested verification reuses the
            # already granted table rather than widening the outer boundary.
            self.mountinfo = os.environ.get(MOUNTINFO_VARIABLE, f'/proc/{os.getpid()}/mountinfo')
            if not re.fullmatch(r'/proc/[1-9][0-9]*/mountinfo', self.mountinfo):
                raise IsolationError('invalid verification mount information path')
            # PIN THE GRANTED MOUNT TABLE'S DENTRY for the boundary's life.
            # OBSERVED: an earlier boundary that granted only this file lost
            # the grant intermittently under load in the 03Q host sweep
            # ("Permission denied: '/proc/<pid>/mountinfo'"). HYPOTHESIS, not
            # proven: a Landlock rule names an inode, and a procfs lookup
            # after its unreferenced dentry was reclaimed instantiates a new,
            # ungranted one. /proc is now granted as a tree, but the explicit
            # rule is kept and pinned: the supervisor holds one O_PATH
            # descriptor so later lookups resolve to the very inode the rule
            # names. The verifier never inherits it.
            self._allow(self.mountinfo, 4, directory=False, pin=True)
        except BaseException as failure:
            self.close()
            if isinstance(failure, (OSError, ValueError)) and not isinstance(failure, IsolationError):
                raise IsolationError('verification credential isolation could not be prepared') from failure
            raise

    # Entries tried in `/` when `/` cannot be listed: a NESTED verification
    # (an adapter verified inside an outer boundary, as Baton's own suites
    # are) runs where the outer boundary left `/` unlistable. Names only;
    # each is judged by lstat/open like a listed entry, and the outer
    # domain's rules still apply on top.
    _TOP_LEVEL = ("bin", "boot", "dev", "etc", "home", "lib", "lib32", "lib64", "libx32", "media", "mnt",
                  "opt", "proc", "root", "run", "sbin", "scratch", "snap", "srv", "sys", "tmp", "usr", "var",
                  "workspace")
    # Likewise inside unlistable deeper ancestors (`/run` always is one): the
    # targets of these system links and these runtime directories.
    _SYSTEM_LINKS = ("/etc/resolv.conf", "/etc/localtime", "/etc/mtab")
    _RUNTIME = ("/run/systemd", "/run/user", "/run/lock", "/run/shm", "/run/resolvconf", "/run/NetworkManager")

    def _grant_all_but(self, denied, rights, named=()):
        """Grant every filesystem entry except the credential roots.

        For each credential root, every proper ancestor is listed (here, in
        the unconfined supervisor) and each entry in it is granted unless it
        is that credential root or another ancestor of one. Ancestors and
        credential roots receive no rule, so nothing beneath a credential
        root is reachable and the ancestors themselves cannot be listed.
        Symlinks get no rule: access resolves to the target and is judged
        there. Entries that cannot be opened (another user's private file,
        a vanished entry) are skipped; they were unreadable anyway. An
        ancestor this process cannot LIST (nested verification) contributes
        the entries on the path to each explicitly named root, plus the
        usual top-level names for `/`. Returns the granted paths.
        """
        ancestors = {'/'}
        for blocked in denied:
            place = os.path.dirname(blocked)
            while place not in ancestors:
                ancestors.add(place)
                place = os.path.dirname(place)
        granted = []
        for parent in sorted(ancestors):
            try:
                names = os.listdir(parent)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except PermissionError:
                names = set(self._TOP_LEVEL) if parent == '/' else set()
                prefix = parent.rstrip('/') + '/'
                hints = (*named, *self._RUNTIME, *(os.path.realpath(link) for link in self._SYSTEM_LINKS))
                names.update(path[len(prefix):].split('/')[0] for path in hints if path.startswith(prefix) and len(path) > len(prefix))
            for name in sorted(names):
                child = os.path.join(parent, name)
                if child in ancestors or child in denied:
                    continue
                try:
                    found = os.lstat(child)
                except FileNotFoundError:
                    continue
                if stat.S_ISLNK(found.st_mode):
                    continue
                directory = stat.S_ISDIR(found.st_mode)
                try:
                    self._allow(child, rights if directory else rights & (1 | 4), directory=directory)
                except PermissionError:
                    continue
                except OSError as failure:
                    if failure.errno in (errno.ENOENT, errno.EACCES, errno.ENXIO):
                        continue
                    raise
                granted.append(child)
        return granted

    def _call(self, number, *args):
        result = self.libc.syscall(number, *args)
        if result < 0:
            raise OSError(ctypes.get_errno(), 'Landlock refused')
        return result

    def _allow(self, path, rights, *, directory, pin=False):
        fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if directory and not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise IsolationError('verification read root is not a directory')
            rule = Beneath(rights, fd)
            self._call(445, self.fd, 1, ctypes.byref(rule), 0)
            if pin:
                self.pinned, fd = fd, None
        finally:
            if fd is not None:
                os.close(fd)

    def enter(self):
        # preexec_fn does only these already-loaded libc calls and close; all
        # path traversal, imports and ruleset construction happened pre-fork.
        if self.libc.prctl(38, 1, 0, 0, 0) != 0:
            raise OSError(errno.EPERM, 'verification no_new_privs refused')
        self._call(446, self.fd, 0)
        os.close(self.fd)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.pinned is not None:
            os.close(self.pinned)
            self.pinned = None


# The whole reader program, exec'd with `-I` so neither the checkout nor the
# candidate's PYTHONPATH supplies an import. It answers exactly two queries
# over one line each: `domain` (the PID namespace identity and boot id that
# scope recorded process numbers), `started <pid>` (the state and start
# ticks from `/proc/<pid>/stat`, or a positive absence) and `descendants`
# (the pids descending from the connecting process itself). Never a command line,
# an environment, a descriptor listing or any credential byte.
_READER_PROGRAM = r'''
import json, os, re, select, socket, struct, sys

address = sys.argv[1]
server = socket.socket(socket.AF_UNIX)
server.bind(address)
os.chmod(address, 0o600)
server.listen(16)
sys.stdout.write("ready\n")
sys.stdout.flush()


def domain():
    namespace = os.stat("/proc/self/ns/pid")
    with open("/proc/sys/kernel/random/boot_id") as reading:
        boot = reading.read().strip()
    if not boot:
        return {"error": "empty boot identity"}
    return {"pid_namespace": "%d:%d" % (namespace.st_dev, namespace.st_ino),
            "boot": boot}


def started(pid):
    try:
        with open("/proc/%d/stat" % pid, "rb") as reading:
            raw = reading.read()
    except (FileNotFoundError, ProcessLookupError):
        return {"absent": True}
    tail = raw[raw.rfind(b")") + 2:].split()
    if len(tail) < 20:
        return {"error": "malformed process record"}
    return {"state": tail[0].decode("ascii", "replace"), "started": int(tail[19])}


def descendants(root):
    # The live, non-zombie processes whose parent chain reaches `root`. Only
    # ever asked for the CALLER'S OWN pid (SO_PEERCRED below): its own
    # process subtree, which it could already enumerate itself without the
    # boundary. Never another process's tree, never more than pid numbers.
    parents = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % name, "rb") as reading:
                raw = reading.read()
        except OSError:
            continue
        rest = raw[raw.rfind(b")") + 2:].split()
        if len(rest) < 2 or rest[0] == b"Z":
            continue
        parents[int(name)] = int(rest[1])
    found = []
    for pid in parents:
        seen, at = set(), pid
        while at in parents and at not in seen:
            seen.add(at)
            at = parents[at]
            if at == root:
                found.append(pid)
                break
    return {"descendants": sorted(found)}


while True:
    ready = select.select([server, sys.stdin], [], [])[0]
    if sys.stdin in ready and not os.read(0, 4096):
        break
    if server not in ready:
        continue
    connection = server.accept()[0]
    connection.settimeout(5)
    try:
        request = b""
        while b"\n" not in request and len(request) < 128:
            piece = connection.recv(128)
            if not piece:
                break
            request += piece
        text = request.decode("ascii", "replace").strip()
        if text == "domain":
            answer = domain()
        elif text == "descendants":
            peer = struct.unpack("3i", connection.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[0]
            answer = descendants(peer) if peer > 0 else {"error": "no peer process"}
        else:
            match = re.fullmatch(r"started ([1-9][0-9]{0,18})", text)
            answer = started(int(match.group(1))) if match else {
                "error": "unsupported process accounting query"}
    except Exception as failure:                           # noqa: BLE001
        answer = {"error": type(failure).__name__}
    try:
        connection.sendall(json.dumps(answer).encode())
    except OSError:
        pass
    finally:
        connection.close()
'''


class ProcessAccountingReader:
    """The narrow mediated `/proc` reader confined verification is allowed.

    Work 028/03Q. `tools.stage_execution._issuing_domain()` and
    `_process_started(pid)` (and `tools.stack._proc`) scope recorded process
    numbers by reading `/proc`. The round-3 boundary grants those reads (and
    Landlock's ptrace scoping keeps other processes' environments, memory and
    descriptors unreadable), so this reader is the FALLBACK for a runtime where
    `/proc` is denied -- a stricter confinement or a hidepid mount. It runs
    OUTSIDE the boundary, prepared by the
    same supervisor that prepares the ruleset, and serves only process
    accounting: namespace/boot identity, one process's state and start
    instant, and the pid numbers of the CALLER'S OWN live descendants (the
    caller is identified by SO_PEERCRED, never by an operand), which a
    subreaping command supervisor needs to end what its command left. Confined readers prefer their own `/proc` and fall back to the
    delivered `ACCOUNTING_VARIABLE` address only on PermissionError, so hosts
    without isolation never consult it.

    Nested verification adopts the already delivered address instead of
    spawning a reader that would itself be confined. The server exits when the
    supervisor closes its stdin pipe or terminates.
    """

    def __init__(self, *, directory=None):
        self.child = None
        self.room = None
        self.address = os.environ.get(ACCOUNTING_VARIABLE, "")
        if self.address:
            return
        import subprocess
        import tempfile
        room = tempfile.mkdtemp(prefix="process-accounting-", dir=directory)
        self.address = os.path.join(room, "reader.sock")
        if len(self.address) > 100:
            # AF_UNIX binds are bounded, and a dispatched run's TMPDIR (a
            # run-storage path) overflows them; mkdtemp's default directory
            # honors that same TMPDIR, so retry under the literal short
            # system tmp, which the reader reaches because it serves from
            # OUTSIDE the boundary.
            os.rmdir(room)
            room = tempfile.mkdtemp(prefix="process-accounting-", dir="/tmp")
            self.address = os.path.join(room, "reader.sock")
        self.room = room
        self.child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _READER_PROGRAM, self.address],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        line = self.child.stdout.readline()
        if line.strip() != b"ready":
            self.close()
            raise IsolationError("the process accounting reader did not start")

    def close(self):
        if self.child is None:
            return
        import subprocess
        try:
            try:
                self.child.stdin.close()
            except OSError:
                pass
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=5)
        finally:
            try:
                self.child.stdout.close()
            except OSError:
                pass
            self.child = None
            for remove, target in ((os.unlink, self.address), (os.rmdir, self.room)):
                try:
                    remove(target)
                except OSError:
                    pass
            self.room = None
