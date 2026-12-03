import re
import logging
import requests
from framework import sentry
from framework.celery_tasks import app as celery_app
from framework.postcommit_tasks.handlers import run_postcommit
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from osf.external.askismet.client import AkismetClient
from osf.external.askismet.exceptions import AkismetClientError
from osf.external.oopspam.client import OOPSpamClient
from osf.external.oopspam.exceptions import OOPSpamClientError
from osf.utils.fields import ensure_str
from website import settings

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)


DOMAIN_REGEX = re.compile(r'\W*(?P<protocol>\w+://)?(?P<www>www\.)?(?P<domain>([\w-]+\.)+[a-zA-Z]+)(?P<path>[/\-\.\w]*)?\W*')
REDIRECT_CODES = {301, 302, 303, 307, 308}
NOTABLE_POST_NOMINALS = ['m.sc', 'm.sc.', 'msc.', 'b.sc.', 'bsc.', 'd.sc.', 'dsc.', 'phd.', 'ph.d.', 'msc.pt', 'pt.', 'prof.', 'dr.', 'md.', 'jd.', 'esq.']

@celery_app.task()
def reclassify_domain_references(notable_domain_id, current_note, previous_note):
    from osf.models.notable_domain import DomainReference, NotableDomain
    domain = NotableDomain.load(notable_domain_id)
    references = DomainReference.objects.filter(domain=domain)
    referrers = []
    with transaction.atomic():
        for item in references:
            item.is_triaged = current_note != NotableDomain.Note.UNKNOWN
            if current_note == NotableDomain.Note.EXCLUDE_FROM_ACCOUNT_CREATION_AND_CONTENT:
                # Retroactive/bulk reclassification of a domain already flagged in the past --
                # don't send a fresh "flagged as spam" email long after the fact.
                item.referrer.confirm_spam(save=False, domains=[domain.domain], notify=False)
            elif previous_note == NotableDomain.Note.EXCLUDE_FROM_ACCOUNT_CREATION_AND_CONTENT:
                try:
                    item.referrer.spam_data['domains'].remove(domain.domain)
                except (KeyError, AttributeError, ValueError) as error:
                    logger.info(error)
                if not item.referrer.spam_data.get('domains') and not item.referrer.spam_data.get('who_flagged'):
                    item.referrer.unspam(save=False)
            item.save()
            referrers.append(item.referrer)
    # Reindexing triggers SHARE/search HTTP calls; run it after the transaction
    # commits so those requests never hold row locks.
    for referrer in referrers:
        referrer.save()


def _check_resource_for_domains(resource, content):
    from osf.models import NotableDomain, DomainReference

    spammy_domains = []
    referrer_content_type = ContentType.objects.get_for_model(resource)
    for domain, note in _extract_domains(content):
        notable_domain, _ = NotableDomain.objects.get_or_create(
            domain=domain,
            defaults={'note': note}
        )
        if notable_domain.note == NotableDomain.Note.EXCLUDE_FROM_ACCOUNT_CREATION_AND_CONTENT.value:
            spammy_domains.append(notable_domain.domain)
        DomainReference.objects.get_or_create(
            domain=notable_domain,
            referrer_object_id=resource.id,
            referrer_content_type=referrer_content_type,
            defaults={
                'is_triaged': notable_domain.note not in (NotableDomain.Note.UNKNOWN, NotableDomain.Note.UNVERIFIED)
            }
        )

    return spammy_domains


def _extract_domains(content):
    from osf.models import NotableDomain

    extracted_domains = set()
    for match in DOMAIN_REGEX.finditer(content):
        note = NotableDomain.Note.UNKNOWN
        domain = match.group('domain')
        if not domain or domain in extracted_domains:
            continue

        protocol = match.group('protocol') or 'https://'
        www = match.group('www') or ''
        path = match.group('path') or ''
        constructed_url = f'{protocol}{www}{domain}{path}'

        try:
            response = requests.head(constructed_url, timeout=settings.DOMAIN_EXTRACTION_TIMEOUT)
        except requests.exceptions.InvalidURL:
            # Likely false-positive from a filename.ext
            continue
        except requests.exceptions.RequestException:
            note = NotableDomain.Note.UNVERIFIED
        else:
            # Store the redirect location (to help catch link shorteners)
            if response.status_code in REDIRECT_CODES and 'location' in response.headers:
                redirect_match = DOMAIN_REGEX.match(response.headers['location'])
                if redirect_match:
                    domain = redirect_match.group('domain') or domain

        # Avoid returning a duplicate domain discovered via redirect
        if domain not in extracted_domains:
            extracted_domains.add(domain)
            yield domain, note


def check_resource_with_spam_services(resource, content, author, author_email, request_kwargs):
    """
    Return statements used only for debugging and recording keeping
    """
    from osf.models import OSFUser, AbstractNode, Preprint

    def set_found_spam_info(resource, client, details):
        if not resource.spam_data.get('who_flagged'):
            resource.spam_data['who_flagged'] = client.NAME
        elif resource.spam_data['who_flagged'] != client.NAME:
            resource.spam_data['who_flagged'] = 'both'

        if client.NAME == 'akismet':
            resource.spam_pro_tip = details
        if client.NAME == 'oopspam':
            resource.spam_data['oopspam_data'] = details

    def set_collected_info(resource):
        resource.spam_data['headers'] = {
            'Remote-Addr': request_kwargs.get('remote_addr'),
            'User-Agent': request_kwargs.get('user_agent'),
            'Referer': request_kwargs.get('referer'),
        }
        resource.spam_data['content'] = content
        resource.spam_data['author'] = author
        resource.spam_data['author_email'] = author_email

    any_is_spam = False

    kwargs = dict(
        user_ip=request_kwargs.get('remote_addr'),
        user_agent=request_kwargs.get('user_agent'),
        referrer=request_kwargs.get('referer'),
        comment_content=content,
        comment_author=author,
        comment_author_email=author_email,
        content=content,
    )

    spam_clients = []
    if settings.AKISMET_ENABLED:
        spam_clients.append(AkismetClient())
    if settings.OOPSPAM_ENABLED:
        spam_clients.append(OOPSpamClient())

    if isinstance(resource, OSFUser):
        creator = resource
    else:
        creator = OSFUser.objects.get(username=author_email)

    creator_protected = creator.is_protected_from_auto_spam
    if creator_protected:
        # never flag the other content of a HAM / assumed-HAM / HAM-content author
        nodes_to_flag = creator.nodes.none()
        preprints_to_flag = creator.preprints.none()
    else:
        nodes_to_flag = creator.nodes.filter(is_public=True, is_deleted=False)
        preprints_to_flag = creator.preprints.filter(is_public=True, deleted__isnull=True)

    for client in spam_clients:
        try:
            is_spam, details = client.check_content(**kwargs)
        except (requests.RequestException, AkismetClientError, OOPSpamClientError) as e:
            # A spam service that can't be reached or answers with an error shouldn't fail the task or skip the other service
            sentry.log_exception(e)
            continue
        if not is_spam:
            continue

        any_is_spam = True

        set_found_spam_info(resource, client, details)
        if not isinstance(resource, OSFUser) and not creator_protected:
            set_found_spam_info(creator, client, details)

        for node in nodes_to_flag:
            set_found_spam_info(node, client, details)

        for preprint in preprints_to_flag:
            set_found_spam_info(preprint, client, details)

    if not any_is_spam:
        return any_is_spam

    sentry.log_message(
        f"Spam data detected by akismet/oops for {resource._id}:"
        f"{resource.spam_pro_tip or resource.spam_data.get('oopspam_data')}"
    )

    set_collected_info(resource)
    resource.flag_spam(skip_user_suspension=True)

    # set spam_data but don't flag the creator because it'll happen at the end of check_resource_for_spam_postcommit
    if not isinstance(resource, OSFUser) and not creator_protected:
        set_collected_info(creator)
        creator.save()

    for node in nodes_to_flag:
        set_collected_info(node)
        node.flag_spam(skip_user_suspension=True)

    for preprint in preprints_to_flag:
        set_collected_info(preprint)
        preprint.flag_spam(skip_user_suspension=True)

    AbstractNode.objects.bulk_update(nodes_to_flag, ['spam_status', 'spam_data', 'spam_pro_tip'], batch_size=100)
    Preprint.objects.bulk_update(preprints_to_flag, ['spam_status', 'spam_data', 'spam_pro_tip'], batch_size=100)

    return any_is_spam


@run_postcommit(once_per_request=False, celery=True)
@celery_app.task(ignore_results=False)
def check_resource_for_spam_postcommit(guid, content, author, author_email, request_headers):
    from osf.models import Guid, OSFUser, Registration

    resource, _ = Guid.load_referent(guid)
    if not resource:
        return f'{guid} not found'

    if isinstance(resource, OSFUser) and resource.is_protected_from_auto_spam:
        logger.info(f'User {guid} is not checked for spam because of ham status')
        return

    spammy_domains = _check_resource_for_domains(resource, content)
    if spammy_domains:
        sentry.log_message(f"Spammy domains detected for {guid}: {spammy_domains}")
        resource.confirm_spam(save=False, domains=list(spammy_domains))
    elif settings.SPAM_SERVICES_ENABLED:
        request_kwargs = {
            'remote_addr': request_headers.get('Remote-Addr') or request_headers.get('Host'),  # for local testing
            'user_agent': request_headers.get('User-Agent'),
            'referer': request_headers.get('Referer'),
        }
        for key, value in request_kwargs.items():
            request_kwargs[key] = ensure_str(value)

        check_resource_with_spam_services(
            resource,
            content,
            author,
            author_email,
            request_kwargs,
        )

    if isinstance(resource, Registration):
        updated_fields = resource.get_dirty_fields().keys()
        updated_fields_without_moderation_state = [field for field in updated_fields if field != 'moderation_state']
        resource.save(update_fields=updated_fields_without_moderation_state)
    else:
        resource.save()

    user = OSFUser.objects.get(username=author_email)
    if hasattr(resource, 'check_spam_user') and not user.is_protected_from_auto_spam:
        resource.check_spam_user(user, domains=list(spammy_domains))


@celery_app.task(ignore_results=False)
def check_resource_for_domains_async(guid, content):
    from osf.models import Guid

    resource, _ = Guid.load_referent(guid)
    if not resource:
        return f'{guid} not found'

    spammy_domains = _check_resource_for_domains(resource, content)
    if spammy_domains:
        resource.confirm_spam(save=True, domains=list(spammy_domains))
