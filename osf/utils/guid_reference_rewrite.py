"""Rewrite stored guid references, other than log params, when a guid is reassigned.

See ``osf.models.base.reassign_guid``, and ``osf.utils.guid_log_rewrite`` for logs. As there, only known keys are
rewritten, never free text. Rows are written with ``update()`` so that no save side effects fire.

======================================  ==================================================================
reassigned object                       rewritten
======================================  ==================================================================
user                                    sanction ``approval_state`` / ``stashed_urls`` keys,
                                        ``unclaimed_records[*].referrer_id``
node                                    sanction ``stashed_urls`` links, file responses of drafts and
                                        registrations
node, file, collection                  ``comments_viewed_timestamp`` keys
======================================  ==================================================================
"""
from django.apps import apps
from django.db.models import Q, TextField
from django.db.models.functions import Cast

from osf.utils.guid_log_rewrite import REWRITE_BATCH_SIZE, _apply, _Kind

SANCTION_MODEL_NAMES = ('RegistrationApproval', 'Embargo', 'Retraction', 'EmbargoTerminationApproval')
REGISTRATION_SANCTION_FIELDS = ('registration_approval', 'embargo', 'retraction', 'embargo_termination_approval')


def _rekey(mapping, old, new):
    return {(new if key == old else key): value for key, value in mapping.items()}


def _update_if_changed(instance, **values):
    changed = {field: value for field, value in values.items() if value != getattr(instance, field)}
    if changed:
        type(instance)._default_manager.filter(pk=instance.pk).update(**changed)


def rewrite_file_references(value, old, new):
    """Rewrite the guid in file responses, both the flat format and the legacy nested one."""
    if isinstance(value, list):
        return [rewrite_file_references(item, old, new) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == 'file_urls':
            result[key] = _apply(_Kind.URLS, item, old, new)
        elif key == 'viewUrl':
            result[key] = _apply(_Kind.URL, item, old, new)
        elif key == 'nodeId':
            result[key] = _apply(_Kind.GUID, item, old, new)
        elif key == 'data' and isinstance(item, dict):
            data = rewrite_file_references(item, old, new)
            if 'resource' in data:
                data['resource'] = _apply(_Kind.GUID, data['resource'], old, new)
            result[key] = data
        else:
            result[key] = rewrite_file_references(item, old, new)
    return result


def _rekey_sanctions(old, new):
    for name in SANCTION_MODEL_NAMES:
        model = apps.get_model('osf', name)
        for sanction in model.objects.filter(Q(approval_state__has_key=old) | Q(stashed_urls__has_key=old)):
            _update_if_changed(
                sanction,
                approval_state=_rekey(sanction.approval_state, old, new),
                stashed_urls=_rekey(sanction.stashed_urls, old, new),
            )


def _rewrite_referrer_ids(old, new):
    OSFUser = apps.get_model('osf', 'OSFUser')
    users = (
        OSFUser.objects.exclude(unclaimed_records={})
        .annotate(_records_text=Cast('unclaimed_records', TextField()))
        .filter(_records_text__contains=old)
    )
    for user in users.iterator(chunk_size=REWRITE_BATCH_SIZE):
        records = {
            key: {**record, 'referrer_id': new} if record.get('referrer_id') == old else record
            for key, record in user.unclaimed_records.items()
        }
        _update_if_changed(user, unclaimed_records=records)


def _rewrite_url_path(url, old, new):
    path, separator, query = url.partition('?')  # the query holds the approval token, leave it as is
    return _apply(_Kind.URL, path, old, new) + separator + query


def _rewrite_sanction_links(registrations, old, new):
    for registration in registrations:
        for field in REGISTRATION_SANCTION_FIELDS:
            sanction = getattr(registration, field)
            if sanction is None:
                continue
            _update_if_changed(
                sanction,
                stashed_urls={
                    user_id: {action: _rewrite_url_path(url, old, new) for action, url in urls.items()}
                    for user_id, urls in sanction.stashed_urls.items()
                },
            )


def _rewrite_draft_responses(node, old, new):
    DraftRegistration = apps.get_model('osf', 'DraftRegistration')
    # A draft of a parent project can pick files from its components
    node_pks = []
    while node is not None:
        node_pks.append(node.pk)
        node = node.parent_node
    for draft in DraftRegistration.objects.filter(branched_from_id__in=node_pks):
        _update_if_changed(
            draft,
            registration_responses=rewrite_file_references(draft.registration_responses, old, new),
            registration_metadata=rewrite_file_references(draft.registration_metadata, old, new),
        )


def _rewrite_registration_responses(registrations, old, new):
    # Until archiving has copied the files, these point at the files on the source project
    for registration in registrations:
        _update_if_changed(
            registration,
            registration_responses=rewrite_file_references(registration.registration_responses, old, new),
            registered_meta=rewrite_file_references(registration.registered_meta, old, new),
        )
        for schema_response in registration.schema_responses.all():
            for block in schema_response.response_blocks.all():
                _update_if_changed(block, response=rewrite_file_references(block.response, old, new))


def _rekey_comments_viewed(old, new):
    OSFUser = apps.get_model('osf', 'OSFUser')
    for user in OSFUser.objects.filter(comments_viewed_timestamp__has_key=old).iterator(chunk_size=REWRITE_BATCH_SIZE):
        _update_if_changed(user, comments_viewed_timestamp=_rekey(user.comments_viewed_timestamp, old, new))


def rewrite_stored_references(referent, old, new):
    from osf.models import AbstractNode, OSFUser, Registration

    if isinstance(referent, OSFUser):
        _rekey_sanctions(old, new)
        _rewrite_referrer_ids(old, new)
        return
    if isinstance(referent, AbstractNode):
        root_pks = referent.registrations.values_list('root_id', flat=True)
        roots = list(Registration.objects.filter(pk__in=root_pks))
        _rewrite_sanction_links(roots, old, new)
        _rewrite_draft_responses(referent, old, new)
        _rewrite_registration_responses(roots, old, new)
    _rekey_comments_viewed(old, new)
