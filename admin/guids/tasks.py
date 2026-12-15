import logging
from framework.celery_tasks import app as celery_app
from osf.models import OSFUser
from osf.utils.guid_redirect import (
    GuidRedirectBatchReport,
    GuidRedirectRow,
    send_guid_redirect_report,
    update_guid_redirects,
)

logger = logging.getLogger(__name__)


@celery_app.task
def bulk_update_guid_redirect_link(row_payloads, requesting_user_id):
    """Apply a bulk redirect link update in the background, then email the outcome to the admin who uploaded it.

    :param row_payloads: list of dicts, one per ``GuidRedirectRow``
    :param requesting_user_id: id of the admin who uploaded the file
    """
    user = OSFUser.objects.filter(pk=requesting_user_id).first()
    if user is None:
        logger.error('Bulk guid redirect update skipped: user %s does not exist', requesting_user_id)
        return

    rows = [GuidRedirectRow(**payload) for payload in row_payloads]
    try:
        report = update_guid_redirects(rows, user)
    except Exception as error:
        # Rows applied before the failure are already saved and logged. The user still gets an email.
        logger.exception('Bulk guid redirect update failed for user %s', user.id)
        report = GuidRedirectBatchReport(batch_error=(
            f'The update stopped unexpectedly ({type(error).__name__}). Rows applied before the failure are in '
            'the admin log; check it before uploading the file again.'
        ))
    send_guid_redirect_report(user, report)
