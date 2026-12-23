"""Closed, provider-independent verifier selection. No engine or store effects."""

from ..records import read_rows
from ..contracts import digest, own
from ..worker_manager import boundaries
from ..worker_manager.private_verifier import refuse

REQUEST_SCHEMA = 'baton.v12.job-template-request/2'
RESOLUTION_SCHEMA = 'baton.v12.job-template-resolution/2'
REGISTRY_SCHEMA = 'baton.verification-profiles/1'
PROFILE_MEMBERS = ('name', 'revision', 'image', 'platform', 'entrypoint_digest', 'adapter_digest',
                   'provenance_digest', 'wheels_digest', 'just_version', 'uid', 'gid',
                   'mount_policy_digest', 'limits_digest', 'context_policy_digest', 'preflight_revision')


ENVIRONMENT = {'HOME': '/home/verifier', 'TMPDIR': '/scratch/tmp', 'JUST_TEMPDIR': '/scratch/tmp',
    'XDG_CACHE_HOME': '/scratch/cache', 'XDG_STATE_HOME': '/scratch/state', 'PYTHONPYCACHEPREFIX': '/scratch/pycache',
    'PYTHONNOUSERSITE': '1', 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
    'BATON_V12_DISK_ROOT': '/scratch/tmp', 'BATON_V12_STACK_TEST_ROOT': '/scratch/tmp',
    'BATON_V12_VENV': '/scratch/venv', 'PIP_NO_INDEX': '1', 'PIP_FIND_LINKS': '/opt/baton/wheels',
    'BATON_V12_TEST_SUMMARY': '/evidence/accounting.json'}
MOUNT_POLICY = {'read_only': ['/input'], 'writable': ['/work', '/scratch', '/home/verifier', '/evidence'],
                'network': 'none', 'rootfs': 'read-only', 'capabilities': [], 'privilege_escalation': False}
CONTEXT_POLICY = {'metadata': 'v12/python/pyproject.toml', 'lock': 'v12/python/requirements.lock',
                  'resolver': ['python3', '-s', '-m', 'tools.environment', 'interpreter'], 'python_floor': '3.13'}


def selection(value):
    held = boundaries.document(value, 'verification profile selection', required=('name',), optional=('revision',))
    if held['name'] != 'baton-python' or ('revision' in held and (type(held['revision']) is not int or held['revision'] != 1)):
        refuse('Verifier setup error: profile-unavailable; select installed baton-python revision 1', 'precondition')
    return held


def registry(value):
    held = boundaries.document(value, 'verification profile registry', required=('schema', 'revision', 'project', 'profiles', 'template_defaults', 'project_default'))
    if held['schema'] != REGISTRY_SCHEMA:
        refuse('unsupported verification registry', 'schema')
    for key in ('revision', 'project'):
        boundaries.text(held[key], key)
    if type(held['profiles']) is not list or type(held['template_defaults']) is not dict:
        refuse('invalid verification registry', 'schema')
    seen = set()
    for entry in held['profiles']:
        boundaries.document(entry, 'installed verification profile', required=PROFILE_MEMBERS)
        selection({k: entry[k] for k in ('name', 'revision')})
        if entry['preflight_revision'] != 1 or type(entry['preflight_revision']) is not int:
            refuse('unsupported preflight revision', 'schema')
        for key in ('uid', 'gid'):
            if type(entry[key]) is not int or entry[key] <= 0:
                refuse('verifier user must be non-root', 'schema')
        for key in set(PROFILE_MEMBERS) - {'revision', 'uid', 'gid', 'preflight_revision'}:
            boundaries.text(entry[key], key)
        if not entry['image'].startswith('sha256:') or len(entry['image']) != 71 or any(c not in '0123456789abcdef' for c in entry['image'][7:]):
            refuse('verifier image must be immutable', 'schema')
        if entry['mount_policy_digest'] != digest(MOUNT_POLICY) or entry['context_policy_digest'] != digest(CONTEXT_POLICY):
            refuse('unsupported verifier sandbox/context policy', 'schema')
        pair = (entry['name'], entry['revision'])
        if pair in seen:
            refuse('duplicate verifier revision', 'schema')
        seen.add(pair)
    for value in held['template_defaults'].values():
        selection(value)
    if held['project_default'] is not None:
        selection(held['project_default'])
    return held


def resolve(selected, configured, template):
    held = registry(configured)
    origin = 'job'
    if selected is None:
        selected = held['template_defaults'].get(template)
        origin = 'template-default'
    if selected is None:
        selected = held['project_default']
        origin = 'project-default'
    if selected is None:
        refuse('Verifier setup error: profile-missing; select an installed profile or configure a project/template default', 'precondition')
    chosen = selection(selected)
    entries = [p for p in held['profiles'] if p['name'] == chosen['name'] and ('revision' not in chosen or p['revision'] == chosen['revision'])]
    if not entries:
        refuse('Verifier setup error: profile-unavailable; provision the selected immutable verifier revision', 'precondition')
    profile = max(entries, key=lambda p: p['revision'])
    return dict(name=profile['name'], revision=profile['revision'], digest=digest(profile), origin=origin,
                configuration_digest=digest(held), configuration_revision=held['revision'], project=held['project'], profile=profile)


def resolve_template(request, configuration, installed=None):
    """084B2c (review r1 1): INSTALLED, a team template's checked file (`templates.run_template`), is resolved from too."""
    from . import templates
    taken = boundaries.document(request, 'profile-aware template request', required=templates.REQUEST_MEMBERS, optional=templates.REQUEST_OPTIONAL + ('verification_profile',))
    config = boundaries.document(configuration, 'profile-aware template configuration', required=templates.CONFIGURATION_MEMBERS + ('verification_profiles',), optional=templates.CONFIGURATION_OPTIONAL)
    legacy_request = dict(taken, schema=templates.REQUEST_SCHEMA)
    selected = selection(legacy_request.pop('verification_profile')) if 'verification_profile' in legacy_request else None
    legacy_config = dict(config)
    configured = legacy_config.pop('verification_profiles')
    answer = templates.resolve(legacy_request, configuration=legacy_config, installed=installed)
    answer.update(schema=RESOLUTION_SCHEMA, verification_profile=resolve(selected, configured, answer['template']['version']),
                  verification_operands={'selection': selected, 'configuration': registry(configured)})
    return own(answer)


def owned_resolution(value):
    from . import templates
    held = boundaries.document(value, 'profile-aware resolution', required=templates.RESOLUTION_MEMBERS + ('verification_profile', 'verification_operands'), optional=templates.RESOLUTION_OPTIONAL)
    legacy = dict(held, schema=templates.RESOLUTION_SCHEMA)
    actual = legacy.pop('verification_profile')
    operands = legacy.pop('verification_operands')
    boundaries.document(operands, 'verification operands', required=('selection', 'configuration'))
    templates.owned_resolution(legacy)
    if resolve(operands['selection'], operands['configuration'], held['template']['version']) != actual:
        refuse('verification profile resolution changed', 'digest')
    return held


def legacy_resolution(value):
    from . import templates
    held = dict(owned_resolution(value), schema=templates.RESOLUTION_SCHEMA)
    del held['verification_profile'], held['verification_operands']
    return held


def for_job(store, job_id):
    from . import creation, schema
    import json
    # Projection consumes the admitted verifier selection, not task delivery.
    # Leave a corrupt task to the per-Job admission reader rather than making
    # that unrelated field abort projection of every Job in the serving sweep.
    row = read_rows(store._connection, 'template_jobs', columns=('request', 'resolution'), equal=(('job_id', job_id),)).fetchone()
    if row is None:
        return None
    row = boundaries.row(row, 'a persisted template Job',
                         {key: schema.TEMPLATE_JOB_COLUMNS[key]
                          for key in ('request', 'resolution')})
    value = json.loads(row['resolution'])
    original = json.loads(row['request'])
    if type(value) is not dict or type(original) is not dict:
        refuse('invalid retained verification selection', 'schema')
    modern = original.get('schema') in (REQUEST_SCHEMA, 'baton.v12.project-job-request/2', 'baton.v12.start-work-request/2')
    if modern and (value.get('schema') != RESOLUTION_SCHEMA or 'verification_profile' not in value):
        refuse('profile-aware Job lost its frozen verification selection', 'digest')
    # Legacy status never consumed the full resolution. Do not introduce a
    # new validation gate for old Jobs just to display their unselected state.
    if value.get('schema') in (None, 'baton.v12.job-template-resolution/1') and 'verification_profile' not in value:
        return None
    if value.get('schema') != RESOLUTION_SCHEMA:
        refuse('unsupported verification profile resolution', 'schema')
    return creation.resolution_of(store, job_id)['verification_profile']
