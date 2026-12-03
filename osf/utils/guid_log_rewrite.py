"""Rewrite guid references stored in log params when a guid is reassigned (see ``osf.models.base.reassign_guid``).

Only the keys listed in ``GUID_PARAMS_SPEC`` are rewritten, never free text, so a title or tag that happens to equal a
guid is left alone. Log params that hold a guid, and the log actions that write them:

=================================  ===========================  ================================================
``params`` key                     holds                        written by (NodeLog unless noted)
=================================  ===========================  ================================================
``node``                           node / registration guid     every log (``add_log`` fills it in); PreprintLog
                                                                ``supplemental_node_added/removed``
``project``                        parent (own, for a           nearly every node log built from ``log_params``:
                                   registration) guid           addon and file logs, comments, ``project_registered``,
                                                                embargo / retraction / approval logs
``parent_node``, ``parent``        parent node guid             title, description, category, license, tag,
                                                                contributor and permission logs, ``node_forked``,
                                                                ``project_registered``, ``external_ids_added``,
                                                                ``made_contributor_visible/invisible`` (``parent``)
``registration``, ``fork``         registration / fork guid     ``project_registered``, ``registration_*``,
                                                                ``embargo_*``, ``retraction_*``, ``node_forked``
``pointer`` (``id``, ``url``)      linked node                  ``node_link_created/removed/forked``
``template_node`` (``id``,         template source              ``created_from``
``url``)
``contributors``                   user guids: a string, a      ``contributor_added/removed``,
                                   list, or a dict keyed by     ``contributors_reordered``, ``permissions_updated``,
                                   guid                         ``made_contributor_visible/invisible``; PreprintLog
                                                                ``contributor_removed``
``user``                           user guid                    ``comment_*``, ``node_access_requests_*``,
                                                                ``view_only_link_*``, preprint conflict-of-interest /
                                                                data-links / prereg-links logs
``guid``                           node / file guid             ``guid_metadata_updated``, ``file_metadata_updated``
``urls`` (nested)                  node / file guid in a path   every file, folder, file-tag and check-in/out log,
                                                                every ``<addon>_file_*`` log, ``guid_metadata_updated``
``source``, ``destination``,       node guid (``nid``,          ``addon_file_moved``, ``addon_file_copied``,
``target``                         ``resource``, ``url``,       ``addon_file_renamed``
                                   ``node``); user guid in
                                   ``extra.checkout``
``auth`` (``id``, ``email``,       user guid; ``<guid>@osf.io``; the same move / copy / rename logs, which store the
``callback_url``)                  node's WaterButler callback  whole WaterButler callback payload
                                   url
``request_meta`` (``url``,         node guid in a url           same move / copy / rename logs
``referrer``)
``file``, ``wiki`` (``url``)       node guid in a url           logs written in older formats
=================================  ===========================  ================================================

Deliberately not rewritten, because it is not the reassigned guid (only nodes, users, collections and files can be
reassigned) or is not a guid reference: ``comment``, ``page_id``, ``preprint``, ``draft_registration``,
``institution.id``, ``embargo_id`` / ``retraction_id`` / ``registration_approval_id``, ``identifiers`` (the DOI / ARK
stay valid for the old id), file ``path`` / ``file`` ids, ``forward_url``, ``auth.name`` and free text.
"""
import functools
import logging
import re

from django.apps import apps
from django.db.models import Max, Q, TextField
from django.db.models.functions import Cast

from framework.celery_tasks import app as celery_app

logger = logging.getLogger(__name__)

LOG_MODEL_NAMES = ('NodeLog', 'PreprintLog', 'DraftRegistrationLog')
SWEEP_CHUNK_SIZE = 100_000  # log ids covered by one task run
SWEEP_CHUNK_DELAY = 1  # seconds between runs
REWRITE_BATCH_SIZE = 500


class _Kind:
    GUID = 'guid'  # a string that is exactly a guid
    URL = 'url'  # a string with a guid as one of its path segments
    URLS = 'urls'  # a dict whose (nested) string values are urls
    OSF_EMAIL = 'osf_email'  # exactly ``<guid>@osf.io``, the address WaterButler is given for a user
    CONTRIBUTORS = 'contributors'  # str | list[str | dict] | dict keyed by guid


_FILE_REFERENCE_SPEC = {
    'nid': _Kind.GUID,
    'resource': _Kind.GUID,
    'url': _Kind.URL,
    'node': {'_id': _Kind.GUID, 'url': _Kind.URL},
    'extra': {'checkout': _Kind.GUID},  # OSF Storage: the user who has the file checked out
}

GUID_PARAMS_SPEC = {
    'node': _Kind.GUID,
    'project': _Kind.GUID,
    'parent_node': _Kind.GUID,
    'parent': _Kind.GUID,
    'registration': _Kind.GUID,
    'fork': _Kind.GUID,
    'guid': _Kind.GUID,
    'user': _Kind.GUID,
    'contributors': _Kind.CONTRIBUTORS,
    'pointer': {'id': _Kind.GUID, 'url': _Kind.URL},
    'template_node': {'id': _Kind.GUID, 'url': _Kind.URL},
    'source': _FILE_REFERENCE_SPEC,
    'destination': _FILE_REFERENCE_SPEC,
    'target': _FILE_REFERENCE_SPEC,
    'urls': _Kind.URLS,
    'file': {'url': _Kind.URL},
    'wiki': {'url': _Kind.URL},
    # The next two are part of the WaterButler callback payload that is stored verbatim for moves/copies/renames:
    # ``auth`` is ``make_auth(user)`` plus OSF's own ``.../project/<guid>/waterbutler/logs/`` callback url, and
    # ``request_meta`` is the WaterButler request url and the OSF page the request came from.
    'auth': {'id': _Kind.GUID, 'email': _Kind.OSF_EMAIL, 'callback_url': _Kind.URL},
    'request_meta': {'url': _Kind.URL, 'referrer': _Kind.URL},
}


@functools.lru_cache(maxsize=64)
def _segment_pattern(guid):
    return re.compile(rf'(?<![A-Za-z0-9]){re.escape(guid)}(?![A-Za-z0-9])')


def _apply(spec, value, old, new):
    if spec == _Kind.GUID:
        return new if isinstance(value, str) and value == old else value
    if spec == _Kind.URL:
        if isinstance(value, str) and old in value:
            return _segment_pattern(old).sub(new, value)
        return value
    if spec == _Kind.OSF_EMAIL:
        # Exact match only: a real contact address that merely starts with the same characters is not ours to touch.
        return f'{new}@osf.io' if isinstance(value, str) and value == f'{old}@osf.io' else value
    if spec == _Kind.URLS:
        if isinstance(value, dict):
            return {key: _apply(_Kind.URLS, item, old, new) for key, item in value.items()}
        return _apply(_Kind.URL, value, old, new)
    if spec == _Kind.CONTRIBUTORS:
        if isinstance(value, str):
            return new if value == old else value
        if isinstance(value, list):
            return [new if isinstance(item, str) and item == old else item for item in value]
        if isinstance(value, dict):
            return {(new if key == old else key): item for key, item in value.items()}
        return value
    if not isinstance(value, dict):
        return value
    result = dict(value)
    for key, sub_spec in spec.items():
        if key in value:
            result[key] = _apply(sub_spec, value[key], old, new)
    return result


def rewrite_params(params, old, new):
    if isinstance(params, list):
        rewritten = [rewrite_params(item, old, new)[0] for item in params]
    else:
        rewritten = _apply(GUID_PARAMS_SPEC, params, old, new)
    changed = rewritten != params
    return (rewritten if changed else params), changed


def _flush(model, logs):
    model.objects.bulk_update(logs, ['params'], batch_size=REWRITE_BATCH_SIZE)


def rewrite_logs(queryset, old, new):
    model = queryset.model
    candidates = (
        queryset.order_by()
        .annotate(_params_text=Cast('params', TextField()))
        .filter(_params_text__contains=old)
    )
    pending = []
    updated = 0
    for log in candidates.iterator(chunk_size=REWRITE_BATCH_SIZE):
        new_params, changed = rewrite_params(log.params, old, new)
        if not changed:
            continue
        log.params = new_params
        pending.append(log)
        if len(pending) >= REWRITE_BATCH_SIZE:
            _flush(model, pending)
            updated += len(pending)
            pending = []
    if pending:
        _flush(model, pending)
        updated += len(pending)
    return updated


def _related_node_pks(node):
    children = node.get_nodes(is_node_link=False)
    parent = node.parent_node
    pks = {node.pk, *(child.pk for child in children)}
    if parent is not None:
        pks.add(parent.pk)
    for member in (node, *children):
        pks.update(member.registrations.values_list('pk', flat=True))
        pks.update(member.forks.values_list('pk', flat=True))
    pks.update(node.linked_from.values_list('pk', flat=True))
    pks.update(node.templated_from.values_list('pk', flat=True))
    return pks


def rewrite_node_logs(node, old, new):
    NodeLog = apps.get_model('osf', 'NodeLog')
    PreprintLog = apps.get_model('osf', 'PreprintLog')
    node_logs = NodeLog.objects.filter(Q(node_id__in=_related_node_pks(node)) | Q(original_node_id=node.pk))
    preprint_logs = PreprintLog.objects.filter(preprint__node_id=node.pk)
    return rewrite_logs(node_logs, old, new) + rewrite_logs(preprint_logs, old, new)


def rekey_unclaimed_records(node, old, new):
    OSFUser = apps.get_model('osf', 'OSFUser')
    for user in node.contributors.filter(unclaimed_records__has_key=old):
        records = dict(user.unclaimed_records)
        records[new] = records.pop(old)
        OSFUser.objects.filter(pk=user.pk).update(unclaimed_records=records)


def snapshot_log_ids():
    return {
        name: apps.get_model('osf', name).objects.aggregate(max_id=Max('id'))['max_id'] or 0
        for name in LOG_MODEL_NAMES
    }


def sweep_chunk(old, new, snapshot, table_index=0, start_id=0, chunk_size=SWEEP_CHUNK_SIZE):
    while table_index < len(LOG_MODEL_NAMES):
        name = LOG_MODEL_NAMES[table_index]
        upper = snapshot.get(name, 0)
        if start_id > upper:
            table_index, start_id = table_index + 1, 0
            continue
        end_id = min(start_id + chunk_size - 1, upper)
        model = apps.get_model('osf', name)
        rewrite_logs(model.objects.filter(id__gte=start_id, id__lte=end_id), old, new)
        return (table_index, end_id + 1) if end_id < upper else (table_index + 1, 0)
    return None


@celery_app.task(bind=True, acks_late=True)
def task__rewrite_log_guid_references(self, old, new, snapshot, table_index=0, start_id=0, chunk_size=SWEEP_CHUNK_SIZE):

    try:
        cursor = sweep_chunk(old, new, snapshot, table_index, start_id, chunk_size)
    except Exception:
        logger.exception(
            f'guid log rewrite failed: old={old} new={new} table_index={table_index} start_id={start_id}',
        )
        raise
    if cursor is not None:
        self.apply_async(
            kwargs={
                'old': old,
                'new': new,
                'snapshot': snapshot,
                'table_index': cursor[0],
                'start_id': cursor[1],
                'chunk_size': chunk_size,
            },
            countdown=SWEEP_CHUNK_DELAY,
        )


def rewrite_log_references_in_transaction(referent, old, new):
    from django.db import transaction
    from osf.models import AbstractNode

    if isinstance(referent, AbstractNode):
        rewrite_node_logs(referent, old, new)
        rekey_unclaimed_records(referent, old, new)
    snapshot = snapshot_log_ids()
    transaction.on_commit(
        lambda: task__rewrite_log_guid_references.apply_async(
            kwargs={'old': old, 'new': new, 'snapshot': snapshot},
        ),
    )
