from django.db.models import (
    BooleanField,
    Case,
    Exists,
    OuterRef,
    When,
    Value,
)
from osf.models import SchemaResponse


IS_ORIGINAL_RESPONSE = Case(
    When(previous_response__isnull=True, then=Value(True)),
    default=Value(False),
    output_field=BooleanField(),
)


def is_pending_current_user_approval(user):
    '''Construct a subquery to see if a given user is a pending_approver for a SchemaResponse.'''
    return Exists(
        SchemaResponse.pending_approvers.through.objects.filter(
            schemaresponse_id=OuterRef('id'), osfuser_id=user.id,
        ),
    )
