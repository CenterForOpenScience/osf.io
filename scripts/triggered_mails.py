import logging
import uuid

from django.db import transaction
from django.db.models import Q, F
from django.utils import timezone

from framework.celery_tasks import app as celery_app
from osf.models import OSFUser, NotificationTypeEnum
from website.app import init_app
from website import settings
from osf import features
from waffle import switch_is_active

from osf.models import EmailTask

from scripts.utils import add_file_logger

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

NO_LOGIN_PREFIX = 'no_login:'  # used to namespace this email type in task_id


def main(dry_run: bool = True):
    if not switch_is_active(features.ENABLE_NO_LOGIN_EMAILS):
        logger.warning('No-login emails are DISABLED via Waffle switch')
        return

    users = find_inactive_users_without_enqueued_or_sent_no_login()
    if not users.exists():
        logger.info('No users matched inactivity criteria.')
        return

    if settings.MAX_DAILY_NO_LOGIN_EMAILS:
        users = users[:settings.MAX_DAILY_NO_LOGIN_EMAILS]

    for user in users:
        if dry_run:
            logger.warning('Dry run mode')
            logger.warning(f'[DRY RUN] Would enqueue no_login email for {user.username}')
            continue

        with transaction.atomic():
            # Create the EmailTask row first (status=PENDING)
            task_id = f'{NO_LOGIN_PREFIX}{uuid.uuid4()}'
            email_task = EmailTask.objects.create(
                task_id=task_id,
                user=user,
                status='PENDING',
            )
            logger.info(f'Queued EmailTask {email_task.task_id} for user {user.username}')

            # Kick off the Celery task with the EmailTask PK
            send_no_login_email.delay(email_task_id=email_task.id)


def find_inactive_users_without_enqueued_or_sent_no_login():
    """
    Match your original inactivity rules, but exclude users who already have a no_login EmailTask
    either pending, started, retrying, or already sent successfully.
    """
    now = timezone.now()

    cutoff_query = Q(date_last_login__gte=settings.NO_LOGIN_EMAIL_CUTOFF - settings.NO_LOGIN_WAIT_TIME) if settings.NO_LOGIN_EMAIL_CUTOFF else Q()
    base_q = OSFUser.objects.filter(
        cutoff_query,
        is_active=True,
    ).filter(
        Q(
            date_last_login__lt=now - settings.NO_LOGIN_WAIT_TIME,
            # NOT tagged osf4m
        ) & ~Q(tags__name='osf4m')
        |
        Q(
            date_last_login__lt=now - settings.NO_LOGIN_OSF4M_WAIT_TIME,
            tags__name='osf4m'
        )
    ).distinct()

    # Exclude users who have already received a no-login email recently
    base_q = base_q.filter(
        Q(no_login_email_last_sent__isnull=True) |
        (
            Q(no_login_email_last_sent__lt=now - settings.NO_LOGIN_WAIT_TIME) &
            Q(no_login_email_last_sent__lt=F('date_last_login'))
        )
    )
    # Exlude users who already have a pending/started/retrying EmailTask for no-login
    base_q = base_q.exclude(
        emailtask__task_id__startswith=NO_LOGIN_PREFIX,
        emailtask__status__in=['PENDING', 'STARTED', 'RETRY']
    )
    return base_q


@celery_app.task(name='scripts.triggered_no_login_email')
def send_no_login_email(email_task_id: int):
    """
    Worker that sends the no-login email and updates EmailTask.status accordingly.
    """

    # Late import to avoid app registry issues in Celery
    from osf.models import EmailTask

    try:
        email_task = EmailTask.objects.select_related('user').get(id=email_task_id)
    except EmailTask.DoesNotExist:
        logger.error(f'EmailTask {email_task_id} not found')
        return

    # If this task already reached a terminal state, don't send again (idempotent)
    if email_task.status in ['SUCCESS']:
        logger.info(f'EmailTask {email_task.id} already SUCCESS; skipping')
        return

    # Update to STARTED
    email_task.status = 'STARTED'
    email_task.save()

    try:
        user = email_task.user
        if user is None:
            email_task.status = 'NO_USER_FOUND'
            email_task.save()
            logger.warning(f'EmailTask {email_task.id}: no associated user')
            return

        if not user.is_active:
            email_task.status = 'USER_DISABLED'
            email_task.save()
            logger.warning(f'EmailTask {email_task.id}: user {user.id} is not active')
            return
        NotificationTypeEnum.USER_NO_LOGIN.instance.emit(
            user=user,
            event_context={
                'user_fullname': user.fullname,
                'domain': settings.DOMAIN,
            }
        )
        email_task.status = 'SUCCESS'
        email_task.save()
        user.no_login_email_last_sent = timezone.now()
        user.save()

    except Exception as exc:  # noqa: BLE001
        logger.exception(f'EmailTask {email_task.id}: error while sending')
        email_task.status = 'FAILURE'
        email_task.error_message = str(exc)
        email_task.save()


@celery_app.task(name='scripts.triggered_mails', ignore_result=False)  # keep the original entry point for compatibility
def run_main(dry_run=True):
    init_app(routes=False)
    if not dry_run:
        add_file_logger(logger, __file__)
    main(dry_run=dry_run)
