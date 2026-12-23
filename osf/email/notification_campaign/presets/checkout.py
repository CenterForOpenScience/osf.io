from django.db.models import Exists, OuterRef

from osf.models import AbstractNode, BaseFileNode, Preprint


CHECKOUT_OWNERS_PRESET = 'Users with checked-out files'


def build_checkout_owner_filter():
    deleted_node = AbstractNode.objects.filter(pk=OuterRef('target_object_id')).exclude(
        is_deleted=False,
        deleted__isnull=True,
    )
    deleted_preprint = Preprint.objects.filter(
        pk=OuterRef('target_object_id'),
        deleted__isnull=False,
    )
    checkout_owner_ids = BaseFileNode.active.filter(checkout__isnull=False).exclude(
        Exists(deleted_node),
        target_content_type__app_label='osf',
        target_content_type__model='abstractnode',
    ).exclude(
        Exists(deleted_preprint),
        target_content_type__app_label='osf',
        target_content_type__model='preprint',
    ).values('checkout_id')
    return {
        'is_active': True,
        'deleted__isnull': True,
        'pk__in': checkout_owner_ids,
    }
