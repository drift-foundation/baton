"""Bounded Linux metadata and trust-scoped ended-writer observations.

No credential contents or raw engine/process documents are durable evidence.
The administrator manifest is a trust assumption, checked on every observation.
This module never repairs permissions and never invokes an engine mutation.
"""
import errno
import json
import os
import re
import shlex
from pathlib import Path
import stat
import struct
import subprocess
import time
import uuid

from ..contracts import digest
from .answered_recovery import refuse, prospective_regions, overlaps, _mount_table, _regions

SCHEMA = 'baton.writer-trust/1'
PROFILE = 'systemd-local-host-observable/1'
LIMIT = 16384
SECONDS = 30


def unknown():
    refuse('writer proof unknown: incomplete or inconsistent Linux trust metadata')


def acl(path):
    """Linux POSIX ACL, including the effective mask; unsupported is unknown."""
    try:
        value = os.getxattr(path, 'system.posix_acl_access')
    except OSError as failure:
        if failure.errno == errno.ENODATA:
            return ()
        unknown()
    if len(value) < 4 or len(value) > 65536 or struct.unpack('<I', value[:4])[0] != 2 or (len(value) - 4) % 8:
        unknown()
    entries = tuple(struct.unpack('<HHI', value[i:i + 8]) for i in range(4, len(value), 8))
    if any(tag not in (1, 2, 4, 8, 16, 32) or mode > 7 for tag, mode, uid in entries):
        unknown()
    tags = [tag for tag, _, _ in entries]
    if any(tags.count(tag) != 1 for tag in (1, 4, 32)) or tags.count(16) != 1:
        unknown()
    if len({(tag, uid) for tag, _, uid in entries}) != len(entries):
        unknown()
    return entries


def access(info, entries, uid, groups):
    if not entries:
        return (info.st_mode >> (6 if uid == info.st_uid else 3 if info.st_gid in groups else 0)) & 7
    mask = next(mode for tag, mode, _ in entries if tag == 16)
    if uid == info.st_uid:
        return next(mode for tag, mode, _ in entries if tag == 1)
    named = [mode for tag, mode, who in entries if tag == 2 and who == uid]
    if named:
        return named[0] & mask
    matched = [mode for tag, mode, who in entries if (tag == 4 and info.st_gid in groups) or (tag == 8 and who in groups)]
    if matched:
        combined = 0
        for mode in matched:
            combined |= mode
        return combined & mask
    return next(mode for tag, mode, _ in entries if tag == 32)


def protected_ancestor(path):
    info = os.lstat(path)
    entries = acl(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        unknown()
    mask = next((mode for tag, mode, _ in entries if tag == 16), 7)
    if any(mode & (mask if tag in (2, 4, 8) else 7) & 2 for tag, mode, _ in entries if tag != 1 and tag != 16):
        unknown()
    return info


def inaccessible(path, protected):
    """Classify only a positively observed denied all-root physical branch.

    lstat of the first denied directory is required. No descendants are read.
    Symlink targets restart the ancestry check, including `/`.
    """
    if not isinstance(path, str) or not path.startswith('/'):
        unknown()
    pending = path.split('/')[1:]
    real = '/'
    root_info = protected_ancestor(real)
    depth = hops = 0
    revisions = [dict(device=root_info.st_dev, inode=root_info.st_ino, mode=root_info.st_mode, uid=root_info.st_uid, gid=root_info.st_gid, acl=digest([list(entry) for entry in acl(real)]))]
    while pending:
        depth += 1
        if depth > 256 or hops > 40:
            unknown()
        part = pending.pop(0)
        if part in ('', '.'):
            continue
        if part == '..':
            real = os.path.dirname(real)
            continue
        candidate = os.path.join(real, part)
        info = os.lstat(candidate)
        if stat.S_ISLNK(info.st_mode):
            hops += 1
            target = os.readlink(candidate)
            absolute = target if os.path.isabs(target) else os.path.join(real, target)
            pending = absolute.split('/')[1:] + pending
            real = '/'
            protected_ancestor(real)
            continue
        info = protected_ancestor(candidate)
        revisions.append(dict(device=info.st_dev, inode=info.st_ino, mode=info.st_mode, uid=info.st_uid, gid=info.st_gid, acl=digest([list(entry) for entry in acl(candidate)])))
        # Visible bind topology is evidence even when descendants are denied.
        if overlaps(_regions(candidate, _mount_table()), protected):
            unknown()
        if not os.access(candidate, os.X_OK, effective_ids=True):
            # An inaccessible terminal directory also qualifies, but missing,
            # dangling and unstatable components never do.
            return dict(kind='administrator-controlled', depth=depth, owner=info.st_uid, ancestry=digest(revisions), topology=digest([list(entry) for entry in _mount_table()]))
        real = candidate
    unknown()


def load(path):
    """Read one explicitly configured, administrator-owned manifest."""
    try:
        real = os.path.realpath(path, strict=True)
        parent = os.path.dirname(real)
        while True:
            protected_ancestor(parent)
            if parent == '/':
                break
            parent = os.path.dirname(parent)
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_size > 65536 or acl(real):
                unknown()
            config = json.loads(source.read(65537))
        if set(config) != {'schema', 'profile', 'endpoints', 'trusted_uids', 'managed_roots'} or config['schema'] != SCHEMA or config['profile'] != PROFILE:
            unknown()
        if not config['endpoints'] or len(config['endpoints']) > 16 or not config['managed_roots']:
            unknown()
        if any(type(uid) is not int or uid < 0 for uid in config['trusted_uids']) or os.geteuid() not in config['trusted_uids'] or 0 not in config['trusted_uids']:
            unknown()
        for endpoint in config['endpoints']:
            if set(endpoint) != {'socket', 'engine_id', 'pid', 'uid', 'gid', 'mode'} or not endpoint['socket'].startswith('/') or type(endpoint['pid']) is not int:
                unknown()
        if type(config['managed_roots']) is not dict or not config['managed_roots'] or any(not isinstance(key, str) or not key or type(paths) is not list or not paths for key, paths in config['managed_roots'].items()):
            unknown()
        roots = [prospective_regions(root) for paths in config['managed_roots'].values() for root in paths]
        if any(overlaps(a, b) for i, a in enumerate(roots) for b in roots[i + 1:]):
            unknown()
        return config
    except (OSError, ValueError, TypeError, KeyError):
        unknown()


def _read(path, maximum=4 * 1024 * 1024):
    with open(path, 'rb') as stream:
        value = stream.read(maximum + 1)
    if len(value) > maximum:
        unknown()
    return value.decode('utf-8')


def _command(argv):
    answer = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=False)
    if answer.returncode or len(answer.stdout) > 4 * 1024 * 1024:
        unknown()
    return answer.stdout.decode('utf-8')


def _properties(unit, names):
    rows = _command(['systemctl', 'show', unit, '--no-pager', '--property=' + ','.join(names)]).splitlines()
    projected = {}
    for row in rows:
        key, value = row.split('=', 1)
        if key not in names or (key in projected and key != 'Listen'):
            unknown()
        projected[key] = (projected[key] + ' ' + value) if key in projected else value
    if set(projected) != set(names):
        unknown()
    return projected


class LinuxMetadata:
    """Bounded public host projections; unavailable evidence always holds.

    systemd PID 1 is trusted under SEC-1. No ptrace-gated proc links, raw
    service files or environments are read. Command details are transient;
    only the closed endpoint/executable projection contributes to evidence.
    """
    def service(self, config):
        if config.get('profile') != PROFILE:
            unknown()
        init = dict(line.split(':', 1) for line in _read('/proc/1/status', 65536).splitlines() if ':' in line)
        if init['Name'].strip() != 'systemd' or set(init['Uid'].split()) != {'0'}:
            unknown()
        service = _properties('docker.service', ('MainPID', 'ExecStart', 'ActiveState', 'SubState'))
        if service['ActiveState'] != 'active' or service['SubState'] != 'running':
            unknown()
        pid = int(service['MainPID'])
        if pid <= 1 or {e['pid'] for e in config['endpoints']} != {pid}:
            unknown()
        # systemctl's structured ExecStart projection includes transient argv.
        # Accept one direct dockerd command and a closed listener-affecting grammar;
        # wrappers, alternate config locations and unknown switches are unsupported.
        command = re.fullmatch(r'\{ path=([^ ;]+) ; argv\[\]=([^;]+) ; ignore_errors=(?:yes|no) ; [^{}]*\}', service['ExecStart'])
        if command is None or command[1] not in ('/usr/bin/dockerd', '/usr/sbin/dockerd'):
            unknown()
        args = shlex.split(command[2])
        if not args or args.pop(0) != command[1]:
            unknown()
        hosts = []
        while args:
            arg = args.pop(0)
            if arg in ('-H', '--host') and args:
                hosts.append(args.pop(0))
            elif arg.startswith('--host='):
                hosts.append(arg.split('=', 1)[1])
            elif arg == '--containerd=/run/containerd/containerd.sock':
                continue
            else:
                unknown()
        try:
            daemon = json.loads(_read('/etc/docker/daemon.json', 65536))
        except FileNotFoundError:
            daemon = {}
        if not isinstance(daemon, dict):
            unknown()
        configured = daemon.get('hosts', [])
        if not isinstance(configured, list) or any(not isinstance(host, str) for host in configured) or (hosts and configured):
            unknown()
        hosts = hosts or configured or ['unix:///run/docker.sock']
        socket = _properties('docker.socket', ('Listen', 'ActiveState', 'SubState'))
        listen = socket.get('Listen', '')
        paths = re.findall(r'(/[^ ()]+) \(Stream\)', listen)
        if ' '.join(path + ' (Stream)' for path in paths) != listen:
            unknown()
        if paths and (socket['ActiveState'] != 'active' or socket['SubState'] not in ('listening', 'running')):
            unknown()
        endpoints = set(paths)
        for host in hosts:
            if host == 'fd://' and paths:
                continue
            if not host.startswith('unix:///'):
                unknown()
            endpoints.add(host[7:])
        pinned = {e['socket'] for e in config['endpoints']}
        # /var/run is Docker's conventional alias, verified physically, not guessed.
        if {os.path.realpath(path, strict=True) for path in endpoints} != pinned:
            unknown()
        return dict(pid=pid, executable=command[1], endpoints=sorted(pinned), listener_paths=sorted(endpoints))

    def path(self, path):
        # Known local filesystem semantics only, including every nested mount.
        real = os.path.realpath(path, strict=False)
        from .workspaces import _unescaped
        rows = []
        for line in _read('/proc/self/mountinfo').splitlines():
            left, right = line.split(' - ', 1)
            fields = left.split()
            point = _unescaped(fields[4])
            rows.append((point, right.split()[0]))
        parents = [(point, kind) for point, kind in rows if os.path.commonpath((real, point)) == point]
        if not parents:
            unknown()
        depth = max(len(point) for point, _ in parents)
        selected = [(point, kind) for point, kind in parents if len(point) == depth]
        selected += [(point, kind) for point, kind in rows if os.path.commonpath((real, point)) == real]
        if any(kind not in ('ext4', 'xfs', 'btrfs', 'tmpfs') for _, kind in selected):
            unknown()

    def context(self, pid):
        # Public projections corroborate the qualified host context, not general
        # namespace identity. Keep IDs/roots, not just mountpoint strings.
        mounts = [_read('/proc/' + who + '/mountinfo') for who in ('self', '1', str(pid))]
        if not mounts[0] or any(value != mounts[0] for value in mounts[1:]):
            unknown()
        roots = []
        ids = set()
        for line in mounts[0].splitlines():
            left, right = line.split(' - ', 1)
            fields = left.split()
            if len(fields) < 6 or len(right.split()) < 3 or not fields[0].isdigit() or not fields[1].isdigit() or fields[0] in ids or not (fields[3].startswith('/') or (right.split()[0] == 'nsfs' and re.fullmatch(r'[a-z_]+:\[[0-9]+\]', fields[3]))) or not fields[4].startswith('/'):
                unknown()
            ids.add(fields[0])
            if fields[4] == '/':
                roots.append(fields[3])
        if roots != ['/']:
            unknown()
        for who in ('self', '1', str(pid)):
            if _read('/proc/' + who + '/uid_map', 65536).split() != ['0', '0', '4294967295']:
                unknown()
        return digest(mounts[0])

    def observe(self, config):
        started = time.monotonic()
        try:
            if any(os.environ.get(key) for key in ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH')):
                unknown()
            service = self.service(config)
            context = self.context(service['pid'])
            # Only qualified local NSS sources; enumerate identities and resolve
            # effective memberships, then check retained process credentials too.
            nss = {line.split(':', 1)[0].strip(): line.split(':', 1)[1].split('#', 1)[0].split() for line in _read('/etc/nsswitch.conf', 65536).splitlines() if ':' in line and not line.lstrip().startswith('#')}
            if any(nss.get(key) not in (['files'], ['files', 'systemd']) for key in ('passwd', 'group')) or _read('/proc/sys/fs/protected_hardlinks', 32).strip() != '1':
                unknown()
            accounts = {}
            primary = {}
            groups = {}
            for line in _command(['getent', 'group']).splitlines():
                name, password, gid, members = line.split(':')
                groups[int(gid)] = set(members.split(',')) - {''}
            for line in _command(['getent', 'passwd']).splitlines():
                name, password, uid, gid, gecos, home, shell = line.split(':')
                accounts[name] = (int(uid), {int(gid)} | {g for g, names in groups.items() if name in names})
                primary[name] = int(gid)
            if not accounts or any(name not in accounts for members in groups.values() for name in members):
                unknown()
            for name, (uid, gids) in accounts.items():
                if time.monotonic() - started > SECONDS:
                    unknown()
                effective = _command(['getent', 'initgroups', name]).split()
                if len(effective) < 1 or effective[0] != name or any(not gid.isdigit() for gid in effective[1:]):
                    unknown()
                effective = {int(gid) for gid in effective[1:]} | {primary[name]}
                if not gids <= effective or not effective <= groups.keys():
                    unknown()
                accounts[name] = (uid, effective)
            processes = []
            pids = [name for name in os.listdir('/proc') if name.isdigit()]
            if len(pids) > LIMIT:
                unknown()
            expected = {str(e['pid']) for e in config['endpoints']}
            found = set()
            for pid in pids:
                if time.monotonic() - started > SECONDS:
                    unknown()
                # No cmdline or environment is read or retained.
                try:
                    status = dict(line.split(':', 1) for line in _read('/proc/' + pid + '/status', 65536).splitlines() if ':' in line)
                except FileNotFoundError:
                    # An unpinned process may exit between enumeration and read.
                    # Missing daemon evidence must still hold the proof.
                    if pid in expected:
                        unknown()
                    continue
                if len(status['Uid'].split()) != 4 or len(status['Gid'].split()) != 4 or 'Groups' not in status:
                    unknown()
                uids = {int(uid) for uid in status['Uid'].split()}
                gids = {int(gid) for gid in (status['Gid'] + status['Groups']).split()}
                processes.extend((uid, gids) for uid in uids)
                if status['Name'].strip() != 'dockerd' and pid not in expected:
                    continue
                if pid not in expected or status['Name'].strip() != 'dockerd' or uids != {0} or {int(gid) for gid in status['Gid'].split()} != {0}:
                    unknown()
                found.add(pid)
            if found != expected:
                unknown()
            unix = [line.split() for line in _read('/proc/net/unix').splitlines()[1:]]
            tcp = [line.split() for table in ('tcp', 'tcp6') for line in _read('/proc/net/' + table).splitlines()[1:]]
            if any(len(row) < 7 for row in unix) or any(len(row) < 10 for row in tcp):
                unknown()
            for row in tcp:
                if not re.fullmatch(r'(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{32}):[0-9A-Fa-f]{4}', row[1]) or not row[9].isdigit():
                    unknown()
                # The conventional engine TCP locations are observable extras,
                # even when absent from the trusted service configuration.
                if row[3] == '0A' and int(row[1].rsplit(':', 1)[1], 16) in (2375, 2376):
                    unknown()
            pinned = {e['socket'] for e in config['endpoints']}
            locations = {os.path.dirname(path) for path in pinned}
            listeners = [row for row in unix if row[3] == '00010000' and row[4] == '0001']
            # Resolve conventional /var/run aliases physically. Do not infer
            # that the same suffix or runtime-directory prefix is sufficient.
            for row in listeners:
                if len(row) != 8:
                    unknown()
                candidate = row[7] in service['listener_paths'] or os.path.basename(row[7]) in {os.path.basename(path) for path in pinned} or re.fullmatch(r'docker[^/]*\.sock', os.path.basename(row[7]), re.IGNORECASE)
                if row[7].startswith('/') and candidate:
                    row[7] = os.path.realpath(row[7], strict=True)
            if any(not any(row[7] == path for row in listeners) for path in pinned):
                unknown()
            # The closed service/daemon/socket projection establishes the API
            # set; every member was pinned above, even under /run/docker/.
            # Names alone do not attribute internal or unrelated sockets to an
            # API. Suspicious alternatives beside a pinned endpoint still hold.
            # This does not discover undisclosed administrator-created daemons.
            for row in listeners:
                if len(row) != 8:
                    unknown()
                path = row[7]
                if path not in pinned and os.path.dirname(path) in locations and re.fullmatch(r'docker[^/]*\.sock', os.path.basename(path), re.IGNORECASE):
                    unknown()
            sockets = []
            for endpoint in config['endpoints']:
                if os.path.realpath(endpoint['socket'], strict=True) != endpoint['socket']:
                    unknown()
                ancestor = os.path.dirname(endpoint['socket'])
                while True:
                    protected_ancestor(ancestor)
                    if ancestor == '/':
                        break
                    ancestor = os.path.dirname(ancestor)
                info = os.stat(endpoint['socket'])
                if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (endpoint['uid'], endpoint['gid'], endpoint['mode'])):
                    unknown()
                entries = acl(endpoint['socket'])
                if any((tag == 2 and who not in {uid for uid, _ in accounts.values()}) or (tag == 8 and who not in groups) for tag, _, who in entries):
                    unknown()
                if any(uid not in config['trusted_uids'] and access(info, entries, uid, gids) & 2 for uid, gids in list(accounts.values()) + processes):
                    unknown()
                # An unmapped future/local account must not inherit other-write.
                if info.st_mode & 2 or info.st_uid not in config['trusted_uids']:
                    unknown()
                sockets.append(dict(device=info.st_dev, inode=info.st_ino, uid=info.st_uid, gid=info.st_gid, mode=stat.S_IMODE(info.st_mode), acl_digest=digest([list(entry) for entry in entries])))
            if self.context(service['pid']) != context or self.service(config) != service or time.monotonic() - started > SECONDS:
                unknown()
            return dict(schema=SCHEMA, configuration=digest(config), service=digest(service), context=context, sockets=sockets)
        except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
            unknown()


def checked(path, store=None, expected=None):
    config = load(path)
    if expected is not None and digest(config) != expected:
        unknown()
    if store is not None:
        from .mount_reservations import policy
        held = policy(store)
        if held is not None and (held["path"] != path or held["digest"] != digest(config)):
            unknown()
    return config


def governed(config, instance, roots):
    if instance not in config['managed_roots']:
        unknown()
    configured = [region for path in config['managed_roots'][instance] for region in prospective_regions(path)]
    for path in roots:
        actual = prospective_regions(path)
        if any(not any(a == b and os.path.commonpath((p, q)) == q for b, q in configured) for a, p in actual if not a.startswith('inode:')):
            unknown()


def root_pins(roots):
    pins = []
    for root in roots:
        place = root
        while not os.path.lexists(place):
            parent = os.path.dirname(place)
            if parent == place:
                unknown()
            place = parent
        try:
            info = os.stat(place)
            pins.append(dict(device=info.st_dev, inode=info.st_ino, mode=info.st_mode, uid=info.st_uid, gid=info.st_gid))
        except OSError:
            unknown()
    return pins


class Proof:
    def __init__(self, adapter, config, metadata=None):
        self.adapter, self.config = adapter, config
        self.metadata = metadata or LinuxMetadata()

    def _json(self, endpoint, args, template):
        if time.monotonic() > self.deadline:
            unknown()
        result = self.adapter.run([self.adapter.engine, '--host', 'unix://' + endpoint['socket'], *args, '--format', template], seconds=5)
        if result['status'] != 0 or len(result['stdout']) > 4 * 1024 * 1024:
            unknown()
        try:
            return json.loads(result['stdout'])
        except (ValueError, TypeError):
            unknown()

    def observe(self, roots):
        try:
            return self._observe(roots)
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            unknown()

    def _observe(self, roots):
        started = time.monotonic()
        self.deadline = started + SECONDS
        governed(self.config, getattr(self.adapter, 'writer_instance', None), roots)
        for root in roots:
            self.metadata.path(root)
        protected = [region for root in roots for region in prospective_regions(root)]
        pins = root_pins(roots)
        before = self.metadata.observe(self.config)
        context = self.adapter.run([self.adapter.engine, 'context', 'inspect', '--format', '{{json .Endpoints.docker.Host}}'], seconds=5)
        try:
            if context['status']:
                unknown()
            host = json.loads(context['stdout'])
            pin = self.config['endpoints'][0]['socket']
            if host != 'unix://' + pin:
                if host != 'unix:///var/run/docker.sock' or pin != '/run/docker.sock':
                    unknown()
                if os.path.realpath('/var/run/docker.sock', strict=True) != pin:
                    unknown()
        except (ValueError, KeyError):
            unknown()
        socket_regions = [region for e in self.config['endpoints'] for region in prospective_regions(e['socket'])]
        scope = [region for paths in self.config['managed_roots'].values() for path in paths for region in prospective_regions(path)]
        classes, inventories, skipped = [], [], []
        for endpoint in self.config['endpoints']:
            identity = self._json(endpoint, ['info'], '{{json .ID}}')
            engine_root = self._json(endpoint, ['info'], '{{json .DockerRootDir}}')
            security = self._json(endpoint, ['info'], '{{json .SecurityOptions}}')
            if not isinstance(security, list) or any(not isinstance(option, str) or 'rootless' in option or 'userns' in option for option in security):
                unknown()
            if identity != endpoint['engine_id'] or not isinstance(engine_root, str) or not engine_root.startswith('/'):
                unknown()
            rows = self.adapter.run(
                [self.adapter.engine, '--host', 'unix://' + endpoint['socket'], 'ps', '--all', '--no-trunc', '--format', '{{.ID}}'], seconds=5)
            if rows['status'] or len(rows['stdout']) > LIMIT * 65 or (rows['stdout'] and not rows['stdout'].endswith('\n')):
                unknown()
            ids = rows['stdout'].splitlines()
            if len(ids) > LIMIT or len(set(ids)) != len(ids):
                unknown()
            for runtime in ids:
                if len(runtime) != 64 or any(c not in '0123456789abcdef' for c in runtime) or time.monotonic() - started > SECONDS:
                    unknown()
                mounts = self._json(endpoint, ['inspect', '--type', 'container', runtime], '{{json .Mounts}}')
                labelled = self._json(endpoint, ['inspect', '--type', 'container', runtime], '{{json .Config.Labels}}')
                if not isinstance(mounts, list) or len(mounts) > 256 or (labelled is not None and not isinstance(labelled, dict)):
                    unknown()
                if any(not isinstance(key, str) or not isinstance(value, str) for key, value in (labelled or {}).items()):
                    unknown()
                baton = any(key.startswith('baton.v12.') for key in (labelled or {}))
                inventories.append(digest(dict(runtime=runtime, mounts=mounts, labels=labelled)))
                outside = not baton
                for mount in mounts:
                    if time.monotonic() > self.deadline:
                        unknown()
                    if type(mount) is not dict or type(mount.get('RW')) is not bool:
                        unknown()
                    source = mount.get('Source')
                    owned = baton
                    if mount.get('Type') == 'tmpfs':
                        continue
                    if mount.get('Type') == 'volume':
                        name = mount.get('Name')
                        if not isinstance(name, str) or not name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for c in name):
                            unknown()
                        volume = self._json(endpoint, ['volume', 'inspect', name], '{"Driver":{{json .Driver}},"Options":{{json .Options}},"Mountpoint":{{json .Mountpoint}},"Labels":{{json .Labels}}}')
                        if type(volume) is not dict or volume.get('Driver') != 'local' or mount.get('Source') != volume.get('Mountpoint'):
                            unknown()
                        labels = volume.get('Labels')
                        if 'Labels' not in volume or (labels is not None and (type(labels) is not dict or any(not isinstance(key, str) or not isinstance(value, str) for key, value in labels.items()))):
                            unknown()
                        owned = baton or any(key.startswith('baton.v12.') for key in (labels or {}))
                        outside = outside and not owned
                        inventories.append(digest(dict(runtime=runtime, volume=name, observation=volume)))
                        options = volume.get('Options') or {}
                        if type(options) is not dict:
                            unknown()
                        if options:
                            # Reuse the closed options grammar. Resolve bind devices
                            # below so denied ancestry gets the same classification.
                            if options.get('type') == 'tmpfs':
                                try:
                                    if self.adapter._local_option_regions(name, options) != []:
                                        unknown()
                                except Exception:
                                    unknown()
                                continue
                            if (set(options) - {'type', 'device', 'o'} or options.get('type') not in (None, 'none')
                                    or options.get('o') not in ('bind', 'rbind')):
                                unknown()
                            source = options.get('device')
                        elif source != os.path.join(engine_root, 'volumes', name, '_data'):
                            unknown()
                    elif mount.get('Type') != 'bind':
                        unknown()
                    if not isinstance(source, str) or not os.path.isabs(source):
                        unknown()
                    try:
                        regions = prospective_regions(source)
                    except Exception as error:
                        from ..contracts import ContractRefusal
                        if not isinstance(error, ContractRefusal) or owned:
                            unknown()
                        # Both protected regions and socket regions participate;
                        # visible topology must not conceal either kind of overlap.
                        try:
                            classification = inaccessible(source, protected + scope + socket_regions)
                        except (OSError, ValueError):
                            unknown()
                        classes.append(dict(classification, container=runtime))
                        continue
                    if overlaps(regions, socket_regions):
                        refuse('writer proof unknown: container exposes an engine socket')
                    scoped = overlaps(regions, scope)
                    if not owned and not scoped and not overlaps(regions, protected):
                        # Outside containers need overlap evidence, not Baton filesystem
                        # qualification (e.g. Docker's unrelated database volumes).
                        continue
                    outside = False
                    self.metadata.path(source)
                    if mount['RW'] and (overlaps(regions, protected) or (not owned and scoped)):
                        refuse('writer-present: container retains a writable protected mount')
                if outside:
                    skipped.append(runtime)
        after = self.metadata.observe(self.config)
        if before != after or pins != root_pins(roots) or time.monotonic() - started > SECONDS or protected != [region for root in roots for region in prospective_regions(root)] or scope != [region for paths in self.config['managed_roots'].values() for path in paths for region in prospective_regions(path)]:
            unknown()
        return dict(schema='baton.writer-proof/1', outcome='absent', session=uuid.uuid4().hex, duration_ms=int((time.monotonic() - started) * 1000), root_identities=pins, trust=before, inventory=digest(inventories), classifications=classes, skipped_containers=skipped)
