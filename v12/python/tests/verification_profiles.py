"""Deterministic deployment pins; no actual image qualification is asserted."""
from baton_v12.job_manager import verification_profiles as profiles
from baton_v12.contracts import digest


def registry():
    entry = {k: 'fixture-' + k for k in profiles.PROFILE_MEMBERS}
    entry.update(name='baton-python', revision=1, image='sha256:' + 'a' * 64,
                 uid=65532, gid=65532, just_version='1.40.0', preflight_revision=1)
    entry.update(mount_policy_digest=digest(profiles.MOUNT_POLICY), context_policy_digest=digest(profiles.CONTEXT_POLICY))
    return dict(schema=profiles.REGISTRY_SCHEMA, revision='fixture-1', project='fixture-project',
                profiles=[entry], template_defaults={}, project_default={'name': 'baton-python'})


def selected():
    return profiles.resolve(None, registry(), 'fixture-template')


def modern(wanted, *, preflight=False):
    from baton_v12.worker_manager import private_verifier as verifier
    wanted['schema'] = verifier.PREFLIGHT_SCHEMA if preflight else verifier.PROFILE_REQUEST_SCHEMA
    wanted['profile'] = selected()
    wanted['toolchain'].update({k: wanted['profile']['profile'][k] for k in ('image', 'platform', 'entrypoint_digest', 'adapter_digest', 'provenance_digest')})
    wanted['toolchain'].update(profile_digest=wanted['profile']['digest'], metadata_digest=digest('fixture metadata'))
    wanted['toolchain']['environment_digest'] = digest(profiles.ENVIRONMENT)
    wanted['limits']['decision_digest'] = wanted['profile']['profile']['limits_digest']
    if preflight:
        wanted['identity']['purpose'] = 'base-preflight'
    return wanted
