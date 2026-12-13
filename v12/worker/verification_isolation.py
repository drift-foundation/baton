"""Credential-unreadable task verification; Linux Landlock, fail closed.

Prepare in the parent, enforce in the forked child before exec. No candidate
code runs before enforcement. No capabilities, mount changes or second uid.
Read/execute rights are confined; REFER permits moves within admitted roots.
Ordinary write policy remains the worker's.
"""
import ctypes
import errno
import os
import platform
import re
import stat
import sys


MOUNTINFO_VARIABLE = "BATON_VERIFICATION_MOUNTINFO"
_DISK_SCRATCH = "/scratch"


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
        try:
            if platform.system() != 'Linux' or platform.machine() not in ('x86_64', 'aarch64'):
                raise IsolationError('verification isolation requires Linux Landlock')
            self.libc = ctypes.CDLL(None, use_errno=True)
            if self._call(444, 0, 0, 1) < 3:
                raise IsolationError('verification isolation requires Landlock ABI >= 3')
            # Deny reads/exec everywhere unless a specific inode is allowed.
            # /proc is not allowed: no parent memory, environment, fd aliases
            # or root aliases. Landlock also denies ptrace across this domain.
            # REFER is denied by Landlock even when omitted from handled
            # rights. Allow cross-directory rename/link within admitted roots;
            # otherwise ordinary fixture moves fail with EXDEV.
            rights = 1 | 4 | 8 | (1 << 13)
            rule = Ruleset(rights)
            self.fd = self._call(444, ctypes.byref(rule), ctypes.sizeof(rule), 0)
            denied = [os.path.realpath(p) for p in forbidden]
            denied += ['/proc', '/sys', '/run/baton/credentials']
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
            roots += environment.get('PYTHONPATH', '').split(os.pathsep) if environment.get('PYTHONPATH') else []
            # A passed descriptor is allowed only for a verification directory.
            # This also supports the legacy /proc/self/fd/N environment spelling:
            # Landlock checks the resolved target, not the symlink's spelling.
            roots += [f'/proc/self/fd/{fd}' for fd in pass_fds]
            for path in sorted(set(os.path.realpath(p) for p in roots)):
                if not os.path.exists(path) and path in ('/lib64',):
                    continue
                if any(os.path.commonpath((path, blocked)) in (path, blocked) for blocked in denied):
                    raise IsolationError('verification read root overlaps protected credentials or process state')
                self._allow(path, rights, directory=True)
            for path in ('/dev/null', '/dev/urandom', '/dev/random', '/dev/ptmx'):
                self._allow(os.path.realpath(path), 4, directory=False)
            self._allow('/dev/pts', 4 | 8, directory=True)
            # Grant exactly the supervising process's live mount table, not
            # /proc/self (which resolves to a different inode after fork/exec).
            # The supervisor stays alive while the verifier and its children
            # run in the same mount namespace. Nested verification reuses the
            # already granted table rather than widening the outer boundary.
            self.mountinfo = os.environ.get(MOUNTINFO_VARIABLE, f'/proc/{os.getpid()}/mountinfo')
            if not re.fullmatch(r'/proc/[1-9][0-9]*/mountinfo', self.mountinfo):
                raise IsolationError('invalid verification mount information path')
            self._allow(self.mountinfo, 4, directory=False)
        except BaseException as failure:
            self.close()
            if isinstance(failure, (OSError, ValueError)) and not isinstance(failure, IsolationError):
                raise IsolationError('verification credential isolation could not be prepared') from failure
            raise

    def _call(self, number, *args):
        result = self.libc.syscall(number, *args)
        if result < 0:
            raise OSError(ctypes.get_errno(), 'Landlock refused')
        return result

    def _allow(self, path, rights, *, directory):
        fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
        try:
            if directory and not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise IsolationError('verification read root is not a directory')
            rule = Beneath(rights, fd)
            self._call(445, self.fd, 1, ctypes.byref(rule), 0)
        finally:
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
