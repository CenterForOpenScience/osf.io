import pytest
import uuid
from datetime import timedelta
from unittest import mock

from django.utils import timezone
from django.db.models import Q

from osf.email import _build_sendgrid_personalizations, _sendgrid_client, get_sendgrid_client
from osf.email.notification_campaign import (
    CHECKOUT_OWNERS_PRESET,
    NotificationCampaignTask,
    assign_batch_id_to_recipients,
    build_campaign_filter_query,
    create_campaign_recipients,
    dispatch_campaign,
    get_campaign_recipient_stats,
    process_campaign_retry,
    process_sendgrid_campaign_events,
    send_campaign_batch,
    start_notification_campaign,
    build_query,
)
from osf.models import AbstractNode, BaseFileNode, UserActivityCounter, OSFUser, Contributor, Preprint
from osf.models.notification_campaign import (
    NotificationCampaign,
    NotificationCampaignRecipient,
    NotificationCampaignRecipientStatus,
    NotificationCampaignStatus,
)
from osf.models.notification_type import NotificationType
from osf.models.spam import SpamStatus
from osf_tests.factories import (
    DraftRegistrationFactory,
    NodeFactory,
    PreprintFactory,
    ProjectFactory,
    RegistrationFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db


class TestNotificationCampaignTask:

    @pytest.fixture
    def task(self):
        return NotificationCampaignTask()

    def test_get_campaign_returns_campaign(self, task, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        loaded = task.get_campaign(campaign.id, campaign.run_id)
        assert loaded.pk == campaign.pk

    def test_get_campaign_skips_stale_run_id(self, task, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        assert task.get_campaign(campaign.id, uuid.uuid4()) is None

    def test_get_campaign_skips_cancelled_by_default(self, task, campaign):
        campaign.status = NotificationCampaignStatus.CANCELLED
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['status', 'run_id'])
        assert task.get_campaign(campaign.id, campaign.run_id) is None

    def test_get_campaign_can_include_cancelled(self, task, campaign):
        campaign.status = NotificationCampaignStatus.CANCELLED
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['status', 'run_id'])
        loaded = task.get_campaign(campaign.id, campaign.run_id, abort_if_cancelled=False)
        assert loaded.pk == campaign.pk

    def test_sync_campaign_stats(self, task, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign).update(
            status=NotificationCampaignRecipientStatus.QUEUED
        )
        stats = task.sync_campaign_stats(campaign, save=True)
        assert stats['queued_count'] == 1
        assert stats['awaiting_count'] == 0
        campaign.refresh_from_db()
        assert campaign.recipient_count == 1
        assert campaign.sent_count == 0
        assert campaign.failed_count == 0
        assert campaign.skipped_count == 0


@pytest.fixture
def notification_type():
    notification_type, _ = NotificationType.objects.get_or_create(name='blank')
    return notification_type


@pytest.fixture
def campaign(notification_type):
    return NotificationCampaign.objects.create(
        name='Test campaign',
        notification_type=notification_type,
        metadata={
            'filters': {'manual': {'operator': 'AND', 'children': []}},
            'context': {},
            'execution': {
                'activity_threshold': 100,
                'batch_size': 2,
                'max_retries': 2,
            },
        },
    )


def _set_activity(user, total):
    UserActivityCounter.objects.update_or_create(
        _id=user._id,
        defaults={'total': total, 'action': {}, 'date': {}},
    )

def reset_batch_ids(campaign_id):
    NotificationCampaignRecipient.objects.filter(campaign_id=campaign_id).update(batch_id=None)

def _recipient_user_ids(campaign_id, **batch_kwargs):
    """Flatten all batches into an list of user ids and preserve order"""

    batch_id = assign_batch_id_to_recipients(campaign_id=campaign_id, batch_size=1000, **batch_kwargs)
    recipients = NotificationCampaignRecipient.objects.filter(batch_id=batch_id)
    user_ids = [r.user_id for r in recipients]
    return user_ids


def _recipient_scores(campaign_id, **batch_kwargs):
    """Flatten all batches into an list of activity scores and preserve order"""
    batch_id = assign_batch_id_to_recipients(campaign_id=campaign_id, batch_size=1000, **batch_kwargs)
    recipients = NotificationCampaignRecipient.objects.filter(batch_id=batch_id)
    scores = [r.activity_score for r in recipients]
    return scores


class TestBuildQuery:

    def test_not_contains_excludes_matching_usernames(self):
        email_user = UserFactory(username='user@example.com')
        plain_user = UserFactory()
        plain_user.username = 'deleted user'
        plain_user.save(update_fields=['username'])

        query = build_query({
            'field': 'username',
            'lookup': 'not_contains',
            'value': '@',
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert plain_user.id in user_ids
        assert email_user.id not in user_ids

    def test_regex_matches_usernames_without_at(self):
        email_user = UserFactory(username='user@example.com')
        plain_user = UserFactory()
        plain_user.username = 'gdpr-deleted-id'
        plain_user.save(update_fields=['username'])

        query = build_query({
            'field': 'username',
            'lookup': 'regex',
            'value': r'^[^@]+$',
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert plain_user.id in user_ids
        assert email_user.id not in user_ids

    def test_or_combines_usernames(self):
        staging_user = UserFactory(username='tester@staging.example')
        plain_user = UserFactory()
        plain_user.username = 'uuid-style-name'
        plain_user.save(update_fields=['username'])
        other_email = UserFactory(username='other@elsewhere.example')

        query = build_query({
            'operator': 'OR',
            'children': [
                {'field': 'username', 'lookup': 'endswith', 'value': '@staging.example'},
                {'field': 'username', 'lookup': 'not_contains', 'value': '@'},
            ],
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert staging_user.id in user_ids
        assert plain_user.id in user_ids
        assert other_email.id not in user_ids

    def test_isnull_false_excludes_unconfirmed_accounts(self):
        confirmed = UserFactory()
        unconfirmed = UserFactory(date_confirmed=None, is_registered=False)

        query = build_query({
            'operator': 'AND',
            'children': [
                {
                    'field': 'id',
                    'lookup': 'in',
                    'value': f'{confirmed.id},{unconfirmed.id}',
                },
                {
                    'field': 'date_confirmed',
                    'lookup': 'isnull',
                    'value': False,
                },
            ],
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert user_ids == {confirmed.id}

    def test_exclude_requested_deactivation(self):
        confirmed = UserFactory()
        disabled = UserFactory()
        disabled.is_disabled = True
        disabled.save()
        unconfirmed = UserFactory(date_confirmed=None, is_registered=False)
        requested_deactivation = UserFactory(requested_deactivation=True)

        query = build_query({
            'operator': 'AND',
            'children': [
                {
                    'field': 'id',
                    'lookup': 'in',
                    'value': f'{confirmed.id},{disabled.id},{requested_deactivation.id},{unconfirmed.id}',
                },
                {
                    'field': 'date_confirmed',
                    'lookup': 'isnull',
                    'value': False,
                },
                {
                    'field': 'requested_deactivation',
                    'lookup': 'exact',
                    'value': False,
                },
                {
                    'field': 'date_disabled',
                    'lookup': 'isnull',
                    'value': True,
                },
            ],
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert user_ids == {confirmed.id}

    def test_build_campaign_filter_query_ands_predefined_and_manual(self):
        confirmed = UserFactory()
        unconfirmed = UserFactory(date_confirmed=None, is_registered=False)
        inactive = UserFactory()
        inactive.is_disabled = True
        inactive.save()
        assert inactive.is_active is False

        query = build_campaign_filter_query({
            'predefined': 'active',
            'manual': {
                'operator': 'AND',
                'children': [
                    {
                        'field': 'id',
                        'lookup': 'in',
                        'value': f'{confirmed.id},{unconfirmed.id},{inactive.id}',
                    },
                    {
                        'field': 'date_confirmed',
                        'lookup': 'isnull',
                        'value': False,
                    },
                ],
            },
        })
        user_ids = set(OSFUser.objects.filter(query).values_list('id', flat=True))

        assert user_ids == {confirmed.id}


class TestExcludeNonContributors:

    def _filtered_ids(self, users, exclude_non_contributors):
        filters = {
            'manual': {
                'operator': 'AND',
                'children': [
                    {
                        'field': 'id',
                        'lookup': 'in',
                        'value': ','.join(str(user.id) for user in users),
                    },
                ],
            },
        }
        if exclude_non_contributors:
            filters['exclude_non_contributors'] = True
        query = build_campaign_filter_query(filters)
        return list(OSFUser.objects.filter(query).values_list('id', flat=True))

    def test_contributor_on_a_project_is_included(self):
        contributor = UserFactory()
        non_contributor = UserFactory()
        project = ProjectFactory()
        project.add_contributor(contributor, save=True)
        assert set(self._filtered_ids([contributor, non_contributor], True)) == {contributor.id}

    def test_contributor_on_a_nested_component_is_included(self):
        contributor = UserFactory()
        project = ProjectFactory()
        component = NodeFactory(parent=project)
        grandchild = NodeFactory(parent=component)
        grandchild.add_contributor(contributor, save=True)
        assert component.parent_node == project
        assert grandchild.parent_node == component
        assert contributor not in project.contributors
        assert contributor not in component.contributors
        assert self._filtered_ids([contributor], True) == [contributor.id]

    def test_contributor_on_only_a_registration_is_excluded(self):
        contributor = UserFactory()
        registration = RegistrationFactory()
        registration.add_contributor(contributor, save=True)
        assert registration.type == 'osf.registration'
        assert Contributor.objects.filter(user=contributor, node=registration).exists()
        assert self._filtered_ids([contributor], True) == []

    def test_contributor_on_only_a_preprint_is_excluded(self):
        contributor = UserFactory()
        preprint = PreprintFactory(creator=contributor)
        assert preprint.node is None
        assert contributor in preprint.contributors
        assert self._filtered_ids([contributor], True) == []

    def test_contributor_on_only_a_draft_registration_is_excluded(self):
        contributor = UserFactory()
        draft = DraftRegistrationFactory(initiator=contributor)
        assert draft.branched_from.type == 'osf.draftnode'
        assert Contributor.objects.filter(user=contributor, node=draft.branched_from).exists()
        assert self._filtered_ids([contributor], True) == []

    def test_contributor_on_a_deleted_or_spam_project_is_included(self):
        deleted_contributor = UserFactory()
        spam_contributor = UserFactory()
        deleted = ProjectFactory(creator=deleted_contributor)
        deleted.is_deleted = True
        deleted.deleted = timezone.now()
        deleted.save()
        spam = ProjectFactory(creator=spam_contributor)
        spam.spam_status = SpamStatus.SPAM
        spam.save()
        assert self._filtered_ids([deleted_contributor], True) == [deleted_contributor.id]
        assert self._filtered_ids([spam_contributor], True) == [spam_contributor.id]

    def test_non_contributors_are_included_when_the_option_is_off(self):
        contributor = UserFactory()
        non_contributor = UserFactory()
        project = ProjectFactory()
        project.add_contributor(contributor, save=True)
        assert set(self._filtered_ids([contributor, non_contributor], False)) == {
            contributor.id,
            non_contributor.id,
        }

    def test_contributor_on_several_projects_appears_once(self):
        contributor = UserFactory()
        for _ in range(3):
            ProjectFactory(creator=contributor)
        NodeFactory(parent=ProjectFactory(creator=contributor), creator=contributor)
        assert Contributor.objects.filter(user=contributor, node__type='osf.node').count() > 1
        assert self._filtered_ids([contributor], True) == [contributor.id]

    def test_create_campaign_recipients_excludes_non_contributors(self, campaign):
        contributor = UserFactory()
        non_contributor = UserFactory()
        ProjectFactory(creator=contributor)
        _set_activity(contributor, 120)
        _set_activity(non_contributor, 120)
        campaign.metadata['filters'] = {
            'manual': {
                'operator': 'AND',
                'children': [
                    {
                        'field': 'id',
                        'lookup': 'in',
                        'value': f'{contributor.id},{non_contributor.id}',
                    },
                ],
            },
            'exclude_non_contributors': True,
        }
        campaign.save()
        create_campaign_recipients(campaign_id=campaign.id)
        recipients = NotificationCampaignRecipient.objects.filter(campaign=campaign)
        assert [(r.user_id, r.activity_score) for r in recipients] == [(contributor.id, 120)]
        campaign.refresh_from_db()
        assert campaign.recipient_count == 1


class TestCreateCampaignRecipients:

    def test_checkout_preset_creates_one_recipient_per_eligible_owner(self, campaign):
        owner = UserFactory()
        inactive_owner = UserFactory(date_disabled=timezone.now())
        deleted_owner = UserFactory(deleted=timezone.now())
        trashed_file_owner = UserFactory()
        deleted_project_owner = UserFactory()
        assert not inactive_owner.is_active

        assert deleted_owner.is_active
        project = ProjectFactory()
        root = project.get_addon('osfstorage').get_root()
        deleted_project = ProjectFactory()
        deleted_root = deleted_project.get_addon('osfstorage').get_root()
        for parent, name, checkout_owner, trashed in (
            (root, 'first.txt', owner, False),
            (root, 'second.txt', owner, False),
            (root, 'inactive-owner.txt', inactive_owner, False),
            (root, 'deleted-owner.txt', deleted_owner, False),
            (root, 'trashed.txt', trashed_file_owner, True),
            (root, 'also-trashed.txt', owner, True),
            (deleted_root, 'deleted-project.txt', deleted_project_owner, False),
            (deleted_root, 'also-deleted-project.txt', owner, False),
        ):
            file = parent.append_file(name)
            if trashed:
                file.delete()
            BaseFileNode.objects.filter(pk=file.pk).update(checkout=checkout_owner)

        # node deletion where file cleanup failed
        AbstractNode.objects.filter(pk=deleted_project.pk).update(is_deleted=True, deleted=timezone.now())

        preprint_owner = UserFactory()
        preprint = PreprintFactory(creator=preprint_owner)
        BaseFileNode.objects.filter(pk=preprint.primary_file.pk).update(checkout=preprint_owner)

        deleted_preprint_owner = UserFactory()
        deleted_preprint = PreprintFactory(creator=deleted_preprint_owner)
        BaseFileNode.objects.filter(pk=deleted_preprint.primary_file.pk).update(checkout=deleted_preprint_owner)
        file = deleted_preprint.root_folder.append_file('also-deleted-preprint.txt')
        BaseFileNode.objects.filter(pk=file.pk).update(checkout=preprint_owner)
        Preprint.objects.filter(pk=deleted_preprint.pk).update(deleted=timezone.now())

        campaign.metadata['filters'] = {'predefined': CHECKOUT_OWNERS_PRESET}
        campaign.save()

        create_campaign_recipients(campaign_id=campaign.id)

        recipients = NotificationCampaignRecipient.objects.filter(campaign=campaign)
        assert set(recipients.values_list('user_id', flat=True)) == {owner.id, preprint_owner.id}
        campaign.refresh_from_db()
        assert campaign.recipient_count == 2

    def test_creates_recipients_with_activity_scores(self, campaign):
        high = UserFactory()
        low = UserFactory()
        zero = UserFactory()
        _set_activity(high, 500)
        _set_activity(low, 50)

        create_campaign_recipients(
            Q(**{'id__in': [high.id, low.id, zero.id]}),
            campaign_id=campaign.id,
        )

        recipients = {
            r.user_id: r.activity_score
            for r in NotificationCampaignRecipient.objects.filter(campaign=campaign)
        }
        assert recipients[high.id] == 500
        assert recipients[low.id] == 50
        assert recipients[zero.id] == 0
        assert NotificationCampaignRecipient.objects.filter(campaign=campaign).count() == 3

    def test_respects_user_filters(self, campaign):
        included = UserFactory(is_staff=True)
        excluded = UserFactory(is_staff=False)
        _set_activity(included, 10)
        _set_activity(excluded, 10)

        create_campaign_recipients(
            build_query({'operator': 'AND', 'children': [{'field': 'id', 'lookup': 'in', 'value': f'{included.id}, {excluded.id}'}, {'field': 'is_staff', 'lookup': 'exact', 'value': True}]}),
            campaign_id=campaign.id,
        )

        user_ids = set(
            NotificationCampaignRecipient.objects.filter(campaign=campaign).values_list('user_id', flat=True)
        )
        assert user_ids == {included.id}

    def test_ordered_by_activity_score_descending(self, campaign):
        older = UserFactory()
        newer = UserFactory()
        mid = UserFactory()
        older.date_registered = timezone.now() - timedelta(days=3)
        mid.date_registered = timezone.now() - timedelta(days=2)
        newer.date_registered = timezone.now() - timedelta(days=1)
        older.save(update_fields=['date_registered'])
        mid.save(update_fields=['date_registered'])
        newer.save(update_fields=['date_registered'])

        _set_activity(older, 10)
        _set_activity(mid, 50)
        _set_activity(newer, 50)

        create_campaign_recipients(
            Q(**{'id__in': [older.id, newer.id, mid.id]}),
            campaign_id=campaign.id,
        )

        scores = _recipient_scores(campaign.id)
        assert scores == sorted(scores, reverse=True)
        reset_batch_ids(campaign.id)
        user_ids = _recipient_user_ids(campaign.id)
        assert user_ids == [newer.id, mid.id, older.id]


class TestGetCampaignRecipientStats:

    def test_empty_campaign(self, campaign):
        assert get_campaign_recipient_stats(campaign.id) == {
            'recipient_count': 0,
            'sent_count': 0,
            'failed_count': 0,
            'skipped_count': 0,
            'queued_count': 0,
            'awaiting_count': 0,
            'last_sent_at': None,
        }

    def test_counts_sent_failed_and_skipped(self, campaign, notification_type):
        sent = UserFactory()
        failed = UserFactory()
        skipped = UserFactory()
        pending = UserFactory()
        queued = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [sent.id, failed.id, skipped.id, pending.id, queued.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=sent).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=failed).update(
            status=NotificationCampaignRecipientStatus.FAILED
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=skipped).update(
            status=NotificationCampaignRecipientStatus.SKIPPED
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=queued).update(
            status=NotificationCampaignRecipientStatus.QUEUED
        )
        awaiting = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [awaiting.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=awaiting).update(
            status=NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        )

        assert get_campaign_recipient_stats(campaign.id) == {
            'recipient_count': 6,
            'sent_count': 1,
            'failed_count': 1,
            'skipped_count': 1,
            'queued_count': 1,
            'awaiting_count': 1,
            'last_sent_at': None,
        }

    def test_scopes_to_requested_campaign(self, campaign, notification_type):
        other = NotificationCampaign.objects.create(
            name='Other campaign',
            notification_type=notification_type,
            metadata={'filters': {}, 'context': {}, 'execution': {}},
        )
        user = UserFactory()
        other_user = UserFactory()
        create_campaign_recipients(build_query({'operator': 'AND', 'children': [{'field': 'id', 'lookup': 'in', 'value': f'{user.id}'}]}), campaign_id=campaign.id)
        create_campaign_recipients(build_query({'operator': 'AND', 'children': [{'field': 'id', 'lookup': 'in', 'value': f'{other_user.id}'}]}), campaign_id=other.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        NotificationCampaignRecipient.objects.filter(campaign=other).update(
            status=NotificationCampaignRecipientStatus.FAILED
        )

        assert get_campaign_recipient_stats(campaign.id) == {
            'recipient_count': 1,
            'sent_count': 1,
            'failed_count': 0,
            'skipped_count': 0,
            'queued_count': 0,
            'awaiting_count': 0,
            'last_sent_at': None,
        }
        assert get_campaign_recipient_stats(other.id) == {
            'recipient_count': 1,
            'sent_count': 0,
            'failed_count': 1,
            'skipped_count': 0,
            'queued_count': 0,
            'awaiting_count': 0,
            'last_sent_at': None,
        }

    def test_last_sent_at_is_latest_send(self, campaign):
        users = [UserFactory(), UserFactory()]
        create_campaign_recipients(Q(**{'id__in': [u.id for u in users]}), campaign_id=campaign.id)
        for user, sent_at in zip(users, [100, 200]):
            NotificationCampaignRecipient.objects.filter(campaign=campaign, user=user).update(sent_at=sent_at)

        assert get_campaign_recipient_stats(campaign.id)['last_sent_at'] == 200


class TestGetCampaignRecipientBatches:

    @pytest.fixture
    def users_and_recipients(self, campaign):
        threshold = 100
        high = UserFactory()
        low = UserFactory()
        zero = UserFactory()
        flagged = UserFactory()
        spam = UserFactory()
        spam.spam_status = SpamStatus.SPAM
        spam.save()
        flagged.spam_status = SpamStatus.FLAGGED
        flagged.save()

        _set_activity(high, 250)
        _set_activity(low, 40)
        _set_activity(flagged, 300)
        _set_activity(spam, 900)

        create_campaign_recipients(
            Q(**{'id__in': [high.id, low.id, zero.id, flagged.id, spam.id]}),
            campaign_id=campaign.id,
        )
        return {
            'threshold': threshold,
            'high': high,
            'low': low,
            'zero': zero,
            'flagged': flagged,
            'spam': spam,
        }

    def test_high_activity_non_spam(self, campaign, users_and_recipients):
        data = users_and_recipients
        user_ids = _recipient_user_ids(
            campaign.id,
            min_activity=data['threshold'],
            spam=False,
        )

        assert set(user_ids) == {data['high'].id, data['flagged'].id}

    def test_low_activity_non_spam_includes_zero(self, campaign, users_and_recipients):
        data = users_and_recipients
        user_ids = _recipient_user_ids(
            campaign.id,
            max_activity=data['threshold'],
            spam=False,
        )
        assert set(user_ids) == {data['low'].id, data['zero'].id}

    def test_spam_only(self, campaign, users_and_recipients):
        data = users_and_recipients
        user_ids = _recipient_user_ids(campaign.id, spam=True)
        assert user_ids == [data['spam'].id]

    def test_phases_cover_all_pending_recipients(self, campaign, users_and_recipients):
        data = users_and_recipients
        threshold = data['threshold']
        all_ids = (
            set(_recipient_user_ids(campaign.id, min_activity=threshold, spam=False))
            | set(_recipient_user_ids(campaign.id, max_activity=threshold, spam=False))
            | set(_recipient_user_ids(campaign.id, spam=True))
        )
        expected = {data['high'].id, data['low'].id, data['zero'].id, data['flagged'].id, data['spam'].id}
        assert all_ids == expected

    def test_batches_respect_batch_size(self, campaign):
        users = [UserFactory() for _ in range(5)]
        for i, user in enumerate(users):
            _set_activity(user, (i + 1) * 10)

        create_campaign_recipients(
            Q(**{'id__in': [u.id for u in users]}),
            campaign_id=campaign.id,
        )
        batches = []
        while True:
            batch_id = assign_batch_id_to_recipients(campaign_id=campaign.id, batch_size=2)
            if not batch_id:
                break

            batches.append(list(NotificationCampaignRecipient.objects.filter(batch_id=batch_id).values_list('user_id', flat=True)))

        assert [len(batch) for batch in batches] == [2, 2, 1]
        flat = {recipient_id for batch in batches for recipient_id in batch}
        assert len(flat) == 5

    def test_restart_failed_only_returns_failed(self, campaign, users_and_recipients):
        data = users_and_recipients
        failed = NotificationCampaignRecipient.objects.get(campaign=campaign, user=data['high'])
        failed.status = NotificationCampaignRecipientStatus.FAILED
        failed.save(update_fields=['status'])

        pending_ids = _recipient_user_ids(campaign.id, min_activity=data['threshold'], spam=False)
        assert data['high'].id not in pending_ids

        failed_ids = _recipient_user_ids(campaign.id, restart_failed=True, min_activity=data['threshold'], spam=False)
        assert failed_ids == [data['high'].id]

    def test_ignore_conflicts_on_duplicate_create(self, campaign):
        user = UserFactory()
        _set_activity(user, 10)
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        assert NotificationCampaignRecipient.objects.filter(campaign=campaign).count() == 1


class TestNotificationCampaignStart:

    @mock.patch('osf.email.notification_campaign.start_notification_campaign.delay')
    def test_campaign_start_sets_running_state(self, mock_delay, campaign):
        campaign.sent_count = 4
        campaign.failed_count = 4
        campaign.skipped_count = 4
        campaign.save()

        with mock.patch(
            'osf.models.notification_campaign.transaction.on_commit',
            side_effect=lambda callback: callback(),
        ):
            campaign.start()

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.RUNNING
        assert campaign.run_id is not None
        assert campaign.started_at is not None
        assert campaign.retries == 0
        assert campaign.sent_count == 0
        assert campaign.failed_count == 0
        assert campaign.skipped_count == 0
        mock_delay.assert_called_once_with(
            campaign_id=campaign.id,
            restart_failed=False,
            restart_stuck=False,
        )

    @mock.patch('osf.email.notification_campaign.start_notification_campaign.delay')
    def test_campaign_start_restart_stuck_counts(self, mock_delay, campaign):
        campaign.recipient_count = 10
        campaign.sent_count = 4
        campaign.failed_count = 4
        campaign.skipped_count = 2
        campaign.retries = 1
        campaign.save()

        with mock.patch(
            'osf.models.notification_campaign.transaction.on_commit',
            side_effect=lambda callback: callback(),
        ):
            campaign.start(restart_stuck=True)

        campaign.refresh_from_db()
        assert campaign.recipient_count == 10
        assert campaign.sent_count == 4
        assert campaign.failed_count == 0
        assert campaign.skipped_count == 2
        assert campaign.retries == 0
        mock_delay.assert_called_once_with(
            campaign_id=campaign.id,
            restart_failed=False,
            restart_stuck=True,
        )

    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign.apply_async')
    def test_start_schedules_workflow(self, mock_dispatch_campaign, campaign):
        high = UserFactory()
        low = UserFactory()
        spam = UserFactory()
        spam.spam_status = SpamStatus.SPAM
        spam.save()
        _set_activity(high, 250)
        _set_activity(low, 10)

        campaign.metadata['filters'] = {
            'manual': {'operator': 'AND', 'children': [{'field': 'id', 'lookup': 'in', 'value': f'{high.id},{low.id},{spam.id}'}]},
        }
        campaign.run_id = uuid.uuid4()
        campaign.save()
        create_campaign_recipients(campaign_id=campaign.id)

        start_notification_campaign(campaign.id)

        campaign.refresh_from_db()
        recipients = {
            r.user_id: r.activity_score
            for r in NotificationCampaignRecipient.objects.filter(campaign=campaign)
        }
        assert recipients == {high.id: 250, low.id: 10, spam.id: 0}
        assert campaign.recipient_count == 3
        mock_dispatch_campaign.assert_called_once()

    @pytest.mark.parametrize('sendgrid_bulk', [False, True])
    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign.apply_async')
    def test_start_uses_sendgrid_webhook_client_only_for_bulk(self, mock_dispatch_campaign, campaign, sendgrid_bulk):
        campaign.metadata['sendgrid_bulk'] = sendgrid_bulk
        campaign.run_id = uuid.uuid4()
        campaign.save()

        start_notification_campaign(campaign.id)

        mock_dispatch_campaign.assert_called_once()
        assert mock_dispatch_campaign.call_args.kwargs['kwargs']['use_sendgrid_webhook'] is sendgrid_bulk

    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign')
    def test_start_excludes_unconfirmed_accounts_when_enabled(self, mock_dispatch_campaign, campaign):
        confirmed = UserFactory()
        unconfirmed = UserFactory(date_confirmed=None, is_registered=False)
        _set_activity(confirmed, 100)
        _set_activity(unconfirmed, 100)

        campaign.metadata['filters'] = {
            'predefined': 'active',
            'manual': {
                'operator': 'AND',
                'children': [
                    {
                        'field': 'id',
                        'lookup': 'in',
                        'value': f'{confirmed.id},{unconfirmed.id}',
                    },
                    {
                        'field': 'date_confirmed',
                        'lookup': 'isnull',
                        'value': False,
                    },
                ],
            },
        }
        campaign.run_id = uuid.uuid4()
        campaign.save()
        create_campaign_recipients(campaign_id=campaign.id)
        mock_dispatch_campaign.return_value.apply_async = mock.Mock()

        start_notification_campaign(campaign.id)

        recipient_ids = set(
            NotificationCampaignRecipient.objects.filter(campaign=campaign).values_list(
                'user_id', flat=True
            )
        )
        assert recipient_ids == {confirmed.id}

    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign')
    def test_start_restart_failed_does_not_recreate_recipients(self, mock_dispatch_campaign, campaign):
        user = UserFactory()
        _set_activity(user, 50)
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        recipient.status = NotificationCampaignRecipientStatus.FAILED
        recipient.save(update_fields=['status'])

        campaign.run_id = uuid.uuid4()
        campaign.metadata['filters'] = {
            'manual': {'operator': 'AND', 'children': [{'field': 'id', 'lookup': 'in', 'value': str(user.id)}]},
        }
        campaign.save()
        mock_dispatch_campaign.return_value.apply_async = mock.Mock()

        start_notification_campaign(campaign.id, restart_failed=True)

        assert NotificationCampaignRecipient.objects.filter(campaign=campaign).count() == 1
        assert NotificationCampaignRecipient.objects.get(pk=recipient.pk).status == NotificationCampaignRecipientStatus.FAILED

    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign')
    def test_start_restart_stuck_resets_only_queued(self, mock_dispatch_campaign, campaign):
        user = UserFactory()
        other = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id, other.id]}), campaign_id=campaign.id)
        awaiting_sent_at = int(timezone.now().timestamp())
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=user).update(
            status=NotificationCampaignRecipientStatus.QUEUED,
            batch_id=uuid.uuid4(),
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=other).update(
            status=NotificationCampaignRecipientStatus.AWAITING_DELIVERY,
            batch_id=uuid.uuid4(),
            sent_at=awaiting_sent_at,
        )
        campaign.run_id = uuid.uuid4()
        campaign.recipient_count = 2
        campaign.save()
        mock_dispatch_campaign.return_value.apply_async = mock.Mock()

        start_notification_campaign(campaign.id, restart_stuck=True)

        queued = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        awaiting = NotificationCampaignRecipient.objects.get(campaign=campaign, user=other)
        assert queued.status == NotificationCampaignRecipientStatus.PENDING
        assert queued.batch_id is None
        assert awaiting.status == NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        assert awaiting.batch_id is not None
        assert awaiting.sent_at == awaiting_sent_at
        campaign.refresh_from_db()
        assert campaign.recipient_count == 2


class TestDispatchCampaign:

    @mock.patch('osf.email.notification_campaign.execution.process_campaign_retry.delay')
    @mock.patch('osf.email.notification_campaign.execution.send_campaign_batch.delay')
    def test_dispatch_passes_sendgrid_webhook_flag_down(self, mock_send_batch, mock_retry, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        campaign.run_id = uuid.uuid4()
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.save()

        dispatch_campaign(campaign.id, campaign.run_id, use_sendgrid_webhook=True)

        mock_send_batch.assert_called_once()
        assert mock_send_batch.call_args.kwargs['use_sendgrid_webhook'] is True
        mock_retry.assert_called_once_with(
            campaign_id=campaign.id,
            run_id=campaign.run_id,
            use_sendgrid_webhook=True,
        )


class TestSendCampaignBatch:

    @pytest.fixture
    def running_campaign(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.started_at = timezone.now()
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.save()
        return campaign

    @mock.patch('osf.email.notification_campaign.execution.send_email')
    def test_send_campaign_batch_marks_recipients_sent(self, mock_send_email, running_campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 1
        mock_send_email.assert_called_once()

    @mock.patch('osf.email.notification_campaign.execution.send_email', side_effect=Exception('send failed'))
    @mock.patch('osf.email.notification_campaign.execution.sentry.log_exception')
    def test_send_campaign_batch_marks_recipients_failed(self, mock_sentry, mock_send_email, running_campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.FAILED
        assert 'send failed' in recipient.error_message
        assert get_campaign_recipient_stats(running_campaign.id)['failed_count'] == 1

    def test_send_campaign_batch_skips_invalid_email_addresses(self, running_campaign):
        user = UserFactory()
        user.username = 'asd'
        user.save(update_fields=['username'])
        user.emails.all().delete()

        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SKIPPED
        assert recipient.error_message == 'Invalid email address'
        assert get_campaign_recipient_stats(running_campaign.id)['skipped_count'] == 1
        assert get_campaign_recipient_stats(running_campaign.id)['failed_count'] == 0
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 0

    @mock.patch('osf.email.notification_campaign.execution.send_email_with_send_grid')
    def test_send_campaign_batch_sendgrid_bulk_success(self, mock_sendgrid, running_campaign):
        user = UserFactory()
        running_campaign.metadata['sendgrid_bulk'] = True
        running_campaign.save(update_fields=['metadata'])
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        mock_sendgrid.assert_called_once()
        assert mock_sendgrid.call_args.kwargs.get('is_multiple') is True
        email_context = mock_sendgrid.call_args.kwargs.get('email_context') or {}
        custom_args = email_context['custom_args_list'][0]
        assert custom_args['campaign_recipient_id'] == str(recipient.id)
        assert custom_args['campaign_id'] == str(running_campaign.id)
        assert custom_args['sent_at'] == str(recipient.sent_at)
        assert recipient.status == NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        assert recipient.sent_at is not None
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 0
        assert get_campaign_recipient_stats(running_campaign.id)['failed_count'] == 0
        assert get_campaign_recipient_stats(running_campaign.id)['awaiting_count'] == 1
        assert get_campaign_recipient_stats(running_campaign.id)['queued_count'] == 0

    @mock.patch('osf.email.notification_campaign.execution.get_sendgrid_client')
    @mock.patch('osf.email.notification_campaign.execution.send_email_with_send_grid')
    def test_send_campaign_batch_sendgrid_bulk_uses_webhook_client(self, mock_sendgrid, mock_get_client, running_campaign):
        user = UserFactory()
        running_campaign.metadata['sendgrid_bulk'] = True
        running_campaign.save(update_fields=['metadata'])
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
            use_sendgrid_webhook=True,
        )

        mock_get_client.assert_called_once_with(use_webhook=True)
        assert mock_sendgrid.call_args.kwargs['client'] is mock_get_client.return_value

    @mock.patch('osf.email.notification_campaign.execution.get_sendgrid_client')
    @mock.patch('osf.email.notification_campaign.execution.send_email')
    def test_send_campaign_batch_single_send_reuses_client_for_batch(self, mock_send_email, mock_get_client, running_campaign):
        users = [UserFactory(), UserFactory()]
        create_campaign_recipients(Q(**{'id__in': [u.id for u in users]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=2)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        mock_get_client.assert_called_once_with(use_webhook=False)
        assert mock_send_email.call_count == 2
        assert all(c.kwargs['client'] is mock_get_client.return_value for c in mock_send_email.call_args_list)
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 2

    def test_build_sendgrid_personalizations_shared_to_list(self):
        personalizations = _build_sendgrid_personalizations(
            ['a@example.com', 'b@example.com'],
            is_multiple=False,
        )
        assert personalizations == [{
            'to': [
                {'email': 'a@example.com'},
                {'email': 'b@example.com'},
            ],
        }]

    def test_build_sendgrid_personalizations_one_per_recipient(self):
        personalizations = _build_sendgrid_personalizations(
            ['a@example.com', 'b@example.com'],
            is_multiple=True,
        )
        assert personalizations == [
            {'to': [{'email': 'a@example.com'}]},
            {'to': [{'email': 'b@example.com'}]},
        ]

    def test_build_sendgrid_personalizations_attaches_custom_args(self):
        personalizations = _build_sendgrid_personalizations(
            ['a@example.com', 'b@example.com'],
            email_context={
                'custom_args_list': [
                    {'campaign_recipient_id': '1', 'campaign_id': '9'},
                    {'campaign_recipient_id': '2', 'campaign_id': '9'},
                ],
            },
            is_multiple=True,
        )
        assert personalizations == [
            {
                'to': [{'email': 'a@example.com'}],
                'custom_args': {'campaign_recipient_id': '1', 'campaign_id': '9'},
            },
            {
                'to': [{'email': 'b@example.com'}],
                'custom_args': {'campaign_recipient_id': '2', 'campaign_id': '9'},
            },
        ]

    @mock.patch(
        'osf.email.notification_campaign.execution.send_email_with_send_grid',
        side_effect=Exception('bulk failed'),
    )
    @mock.patch('osf.email.notification_campaign.execution.sentry.log_exception')
    def test_send_campaign_batch_sendgrid_bulk_failure(self, mock_sentry, mock_sendgrid, running_campaign):
        user = UserFactory()
        running_campaign.metadata['sendgrid_bulk'] = True
        running_campaign.save(update_fields=['metadata'])
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.FAILED
        assert get_campaign_recipient_stats(running_campaign.id)['failed_count'] == 1
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 0

    @mock.patch('osf.email.notification_campaign.execution.sentry.log_message')
    def test_send_campaign_batch_logs_when_time_window_exceeded(self, mock_sentry, running_campaign):
        user = UserFactory()
        running_campaign.started_at = timezone.now() - timedelta(seconds=9)
        running_campaign.metadata['execution']['time_window'] = 8
        running_campaign.save()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        mock_sentry.reset_mock()

        with mock.patch('osf.email.notification_campaign.execution.send_email'):
            send_campaign_batch(
                context={},
                batch_id=batch_id,
                notification_type_name='blank',
                campaign_id=running_campaign.id,
                run_id=running_campaign.run_id,
                developer_reminder=True,
            )

        running_campaign.refresh_from_db()
        assert running_campaign.developer_reminder_sent is True
        mock_sentry.assert_called_once()

    @mock.patch('osf.email.notification_campaign.execution.sentry.log_message')
    def test_send_campaign_batch_skips_reminder_without_developer_reminder_flag(
        self, mock_sentry, running_campaign
    ):
        user = UserFactory()
        running_campaign.started_at = timezone.now() - timedelta(seconds=9)
        running_campaign.metadata['execution']['time_window'] = 8
        running_campaign.save()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        mock_sentry.reset_mock()

        with mock.patch('osf.email.notification_campaign.execution.send_email'):
            send_campaign_batch(
                context={},
                batch_id=batch_id,
                notification_type_name='blank',
                campaign_id=running_campaign.id,
                run_id=running_campaign.run_id,
            )

        running_campaign.refresh_from_db()
        assert running_campaign.developer_reminder_sent is False
        mock_sentry.assert_not_called()

    @mock.patch('osf.email.notification_campaign.execution.sentry.log_message')
    def test_send_campaign_batch_reminder_claimed_only_once(self, mock_sentry, running_campaign):
        user_a = UserFactory()
        user_b = UserFactory()
        running_campaign.started_at = timezone.now() - timedelta(seconds=9)
        running_campaign.metadata['execution']['time_window'] = 8
        running_campaign.save()
        create_campaign_recipients(
            Q(**{'id__in': [user_a.id, user_b.id]}),
            campaign_id=running_campaign.id,
        )
        batch_id_1 = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        batch_id_2 = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        mock_sentry.reset_mock()

        with mock.patch('osf.email.notification_campaign.execution.send_email'):
            send_campaign_batch(
                context={},
                batch_id=batch_id_1,
                notification_type_name='blank',
                campaign_id=running_campaign.id,
                run_id=running_campaign.run_id,
                developer_reminder=True,
            )
            send_campaign_batch(
                context={},
                batch_id=batch_id_2,
                notification_type_name='blank',
                campaign_id=running_campaign.id,
                run_id=running_campaign.run_id,
                developer_reminder=True,
            )

        running_campaign.refresh_from_db()
        assert running_campaign.developer_reminder_sent is True
        mock_sentry.assert_called_once()

    def test_send_campaign_batch_marks_failed_when_notification_type_missing(self, running_campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='does-not-exist',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        running_campaign.refresh_from_db()
        recipient.refresh_from_db()
        assert running_campaign.status == NotificationCampaignStatus.FAILED
        assert recipient.status == NotificationCampaignRecipientStatus.FAILED

    def test_send_campaign_batch_skips_stale_run_id(self, running_campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=uuid.uuid4(),
        )

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.QUEUED

    def test_send_campaign_batch_skips_cancelled_campaign(self, running_campaign):
        user = UserFactory()
        running_campaign.status = NotificationCampaignStatus.CANCELLED
        running_campaign.save(update_fields=['status'])
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.QUEUED

    @mock.patch('osf.email.notification_campaign.execution.send_email')
    def test_send_campaign_batch_uses_fallback_email_when_username_has_no_at(self, mock_send_email, running_campaign):
        user = UserFactory()
        user.username = 'invalid'
        user.save(update_fields=['username'])
        user.emails.all().delete()
        user.emails.create(address='fallback@example.com')

        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=running_campaign.id)
        batch_id = assign_batch_id_to_recipients(campaign_id=running_campaign.id, batch_size=1)
        recipient = NotificationCampaignRecipient.objects.get(campaign=running_campaign, user=user)

        send_campaign_batch(
            context={},
            batch_id=batch_id,
            notification_type_name='blank',
            campaign_id=running_campaign.id,
            run_id=running_campaign.run_id,
        )

        recipient.refresh_from_db()
        running_campaign.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert get_campaign_recipient_stats(running_campaign.id)['sent_count'] == 1
        assert get_campaign_recipient_stats(running_campaign.id)['failed_count'] == 0
        mock_send_email.assert_called_once()

class TestGetSendgridClient:

    @pytest.fixture(autouse=True)
    def clear_client_cache(self):
        _sendgrid_client.cache_clear()
        yield
        _sendgrid_client.cache_clear()

    @mock.patch('website.settings.SENDGRID_API_KEY_WITH_WEBHOOK', 'webhook-key')
    @mock.patch('website.settings.SENDGRID_API_KEY', 'default-key')
    def test_selects_api_key_by_webhook_flag(self):
        with mock.patch('osf.email.SendGridAPIClient') as mock_client_cls:
            get_sendgrid_client(use_webhook=True)
            get_sendgrid_client(use_webhook=False)

        assert mock_client_cls.call_args_list == [mock.call('webhook-key'), mock.call('default-key')]

    @mock.patch('website.settings.SENDGRID_API_KEY_WITH_WEBHOOK', None)
    @mock.patch('website.settings.SENDGRID_API_KEY', 'default-key')
    def test_webhook_falls_back_to_default_api_key(self):
        with mock.patch('osf.email.SendGridAPIClient') as mock_client_cls:
            get_sendgrid_client(use_webhook=True)

        mock_client_cls.assert_called_once_with('default-key')

    @mock.patch('website.settings.SENDGRID_API_KEY', 'default-key')
    def test_client_is_cached_per_api_key(self):
        assert get_sendgrid_client() is get_sendgrid_client()


class TestNotificationCampaignCancel:

    def test_cancel_sets_cancelled_status_and_completed_at(self, campaign):
        assert campaign.completed_at is None

        campaign.cancel()

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.CANCELLED
        assert campaign.completed_at is not None

    def test_cancel_does_not_overwrite_existing_completed_at(self, campaign):
        completed_at = timezone.now() - timedelta(hours=1)
        campaign.completed_at = completed_at
        campaign.save(update_fields=['completed_at'])

        campaign.cancel()

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.CANCELLED
        assert campaign.completed_at == completed_at


class TestProcessCampaignRetry:

    def test_process_campaign_retry_marks_completed_and_aggregates_stats(self, campaign):
        sent_user = UserFactory()
        skipped_user = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [sent_user.id, skipped_user.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=sent_user).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=skipped_user).update(
            status=NotificationCampaignRecipientStatus.SKIPPED
        )
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.COMPLETED
        assert campaign.recipient_count == 2
        assert campaign.sent_count == 1
        assert campaign.failed_count == 0
        assert campaign.skipped_count == 1
        assert campaign.completed_at is not None

    def test_process_campaign_retry_skips_stale_run_id(self, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        campaign.run_id = uuid.uuid4()
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=uuid.uuid4())

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.RUNNING
        assert campaign.completed_at is None
        assert campaign.sent_count == 0

    @mock.patch('osf.email.notification_campaign.execution.sentry.log_message')
    def test_process_campaign_retry_keeps_cancelled_status_and_syncs_stats(self, mock_sentry, campaign):
        sent_user = UserFactory()
        failed_user = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [sent_user.id, failed_user.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=sent_user).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=failed_user).update(
            status=NotificationCampaignRecipientStatus.FAILED
        )
        campaign.run_id = uuid.uuid4()
        campaign.status = NotificationCampaignStatus.CANCELLED
        campaign.save()
        mock_sentry.reset_mock()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.CANCELLED
        assert campaign.recipient_count == 2
        assert campaign.sent_count == 1
        assert campaign.failed_count == 1
        assert campaign.completed_at is not None
        assert mock_sentry.call_count == 1

    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign.apply_async')
    def test_process_campaign_retry_retries_failed_recipients(self, mock_dispatch_campaign, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        recipient.status = NotificationCampaignRecipientStatus.FAILED
        recipient.save(update_fields=['status'])
        campaign.run_id = uuid.uuid4()
        campaign.retries = 0
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.save()
        mock_dispatch_campaign.return_value.apply_async = mock.Mock()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.retries == 1
        assert campaign.status == NotificationCampaignStatus.RUNNING
        mock_dispatch_campaign.assert_called_once()

    def test_process_campaign_retry_marks_partially_completed_after_max_retries(self, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        recipient.status = NotificationCampaignRecipientStatus.FAILED
        recipient.save(update_fields=['status'])
        campaign.run_id = uuid.uuid4()
        campaign.retries = 2
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.PARTIALLY_COMPLETED
        assert campaign.failed_count == 1
        assert campaign.recipient_count == 1
        assert campaign.completed_at is not None

    @mock.patch('osf.email.notification_campaign.execution.process_campaign_retry.apply_async')
    def test_process_campaign_retry_waits_for_queued_recipients(self, mock_apply_async, campaign):
        queued_user = UserFactory()
        sent_user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [queued_user.id, sent_user.id]}), campaign_id=campaign.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=queued_user).update(
            status=NotificationCampaignRecipientStatus.QUEUED
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=sent_user).update(
            status=NotificationCampaignRecipientStatus.SENT
        )
        campaign.run_id = uuid.uuid4()
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.started_at = timezone.now()
        campaign.metadata['execution']['dispatch_interval'] = 60
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.RUNNING
        assert campaign.completed_at is None
        assert campaign.sent_count == 1
        mock_apply_async.assert_called_once_with(
            kwargs={'campaign_id': campaign.id, 'run_id': campaign.run_id, 'use_sendgrid_webhook': False},
            countdown=60,
        )

    @mock.patch('osf.email.notification_campaign.execution.process_campaign_retry.apply_async')
    def test_process_campaign_retry_waits_for_awaiting_delivery_recipients(self, mock_apply_async, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign).update(
            status=NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        )
        campaign.run_id = uuid.uuid4()
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.started_at = timezone.now()
        campaign.metadata['execution']['dispatch_interval'] = 60
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.RUNNING
        assert campaign.completed_at is None
        assert campaign.recipient_count == 1
        assert campaign.sent_count == 0
        assert campaign.failed_count == 0
        mock_apply_async.assert_called_once_with(
            kwargs={'campaign_id': campaign.id, 'run_id': campaign.run_id, 'use_sendgrid_webhook': False},
            countdown=60,
        )

    def test_process_campaign_retry_times_out_awaiting_delivery_marks_partial_without_retry(self, campaign):
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        NotificationCampaignRecipient.objects.filter(campaign=campaign).update(
            status=NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        )
        campaign.run_id = uuid.uuid4()
        campaign.retries = 0
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.started_at = timezone.now() - timedelta(seconds=10)
        campaign.metadata['execution']['delivery_timeout'] = 1
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        assert recipient.status == NotificationCampaignRecipientStatus.FAILED
        assert recipient.error_message == 'Delivery timeout'
        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.PARTIALLY_COMPLETED
        assert campaign.retries == 0
        assert campaign.failed_count == 1
        assert campaign.completed_at is not None

    @mock.patch('osf.email.notification_campaign.execution.process_campaign_retry.apply_async')
    @mock.patch('osf.email.notification_campaign.execution.dispatch_campaign.apply_async')
    def test_process_campaign_retry_waits_for_awaiting_delivery_before_retrying_failed(
        self, mock_dispatch_campaign, mock_apply_async, campaign
    ):
        queued_user = UserFactory()
        failed_user = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [queued_user.id, failed_user.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=queued_user).update(
            status=NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=failed_user).update(
            status=NotificationCampaignRecipientStatus.FAILED
        )
        campaign.run_id = uuid.uuid4()
        campaign.retries = 0
        campaign.status = NotificationCampaignStatus.RUNNING
        campaign.started_at = timezone.now()
        campaign.save()

        process_campaign_retry(campaign_id=campaign.id, run_id=campaign.run_id)

        campaign.refresh_from_db()
        assert campaign.status == NotificationCampaignStatus.RUNNING
        assert campaign.retries == 0
        assert campaign.completed_at is None
        mock_apply_async.assert_called_once()
        mock_dispatch_campaign.assert_not_called()


class TestProcessSendgridCampaignEvents:

    def _event(self, campaign, recipient, event, **extra):
        payload = {
            'event': event,
            'campaign_id': str(campaign.id),
            'campaign_recipient_id': str(recipient.id),
            'sent_at': str(recipient.sent_at),
        }
        payload.update(extra)
        return payload

    def _awaiting_recipient(self, campaign, user=None, sent_at=None):
        user = user or UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        recipient.status = NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        recipient.sent_at = sent_at if sent_at is not None else int(timezone.now().timestamp())
        recipient.save(update_fields=['status', 'sent_at'])
        return recipient

    def test_delivered_marks_awaiting_sent(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert recipient.error_message is None
        assert get_campaign_recipient_stats(campaign.id)['sent_count'] == 1
        assert get_campaign_recipient_stats(campaign.id)['awaiting_count'] == 0
        assert get_campaign_recipient_stats(campaign.id)['queued_count'] == 0

    def test_hard_bounce_marks_awaiting_skipped(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(
                campaign, recipient, 'bounce',
                type='bounce', reason='550 user unknown',
            ),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SKIPPED
        assert recipient.error_message == '550 user unknown'
        assert get_campaign_recipient_stats(campaign.id)['skipped_count'] == 1
        assert get_campaign_recipient_stats(campaign.id)['failed_count'] == 0
        assert get_campaign_recipient_stats(campaign.id)['awaiting_count'] == 0
        assert get_campaign_recipient_stats(campaign.id)['queued_count'] == 0

    def test_bounce_without_type_treated_as_hard_skipped(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'bounce', reason='mailbox full'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SKIPPED
        assert recipient.error_message == 'mailbox full'

    def test_soft_bounce_blocked_marks_awaiting_failed(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(
                campaign, recipient, 'bounce',
                type='blocked', reason='mailbox temporarily unavailable',
            ),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.FAILED
        assert recipient.error_message == 'mailbox temporarily unavailable'
        assert get_campaign_recipient_stats(campaign.id)['failed_count'] == 1
        assert get_campaign_recipient_stats(campaign.id)['awaiting_count'] == 0
        assert get_campaign_recipient_stats(campaign.id)['queued_count'] == 0

    def test_dropped_marks_awaiting_skipped(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'dropped', reason='Bounced Address'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SKIPPED
        assert recipient.error_message == 'Bounced Address'

    def test_deferred_is_ignored(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'deferred', reason='try again later'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        assert recipient.error_message in (None, '')

    def test_delivered_overrides_failed(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)
        recipient.status = NotificationCampaignRecipientStatus.FAILED
        recipient.error_message = 'bounce'
        recipient.save(update_fields=['status', 'error_message'])

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert recipient.error_message is None

    def test_delivered_overrides_skipped(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)
        recipient.status = NotificationCampaignRecipientStatus.SKIPPED
        recipient.error_message = 'dropped'
        recipient.save(update_fields=['status', 'error_message'])

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert recipient.error_message is None

    def test_delivered_in_same_batch_wins_over_hard_bounce(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'bounce', type='bounce', reason='hard'),
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert recipient.error_message is None

    def test_restart_failed_excludes_skipped_hard_bounces(self, campaign):
        soft = UserFactory()
        hard = UserFactory()
        create_campaign_recipients(
            Q(**{'id__in': [soft.id, hard.id]}),
            campaign_id=campaign.id,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=soft).update(
            status=NotificationCampaignRecipientStatus.FAILED,
        )
        NotificationCampaignRecipient.objects.filter(campaign=campaign, user=hard).update(
            status=NotificationCampaignRecipientStatus.SKIPPED,
        )

        batch_id = assign_batch_id_to_recipients(
            campaign_id=campaign.id,
            batch_size=10,
            restart_failed=True,
        )
        assert batch_id is not None
        retried = list(
            NotificationCampaignRecipient.objects.filter(batch_id=batch_id).values_list('user_id', flat=True)
        )
        assert retried == [soft.id]
        hard_recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=hard)
        assert hard_recipient.status == NotificationCampaignRecipientStatus.SKIPPED
        assert hard_recipient.batch_id is None

    def test_ignores_stale_sent_at(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)

        process_sendgrid_campaign_events([{
            'event': 'delivered',
            'campaign_id': str(campaign.id),
            'campaign_recipient_id': str(recipient.id),
            'sent_at': str(recipient.sent_at - 60),
        }])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.AWAITING_DELIVERY

    def test_accepts_webhook_after_run_id_rotated(self, campaign):
        """restart-stuck rotates run_id; awaiting webhooks must still apply via sent_at."""
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        recipient = self._awaiting_recipient(campaign)
        original_sent_at = recipient.sent_at

        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.SENT
        assert recipient.sent_at == original_sent_at

    def test_ignores_prior_send_after_resent(self, campaign):
        """After restart_failed resend, old sent_at webhooks must not apply."""
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        old_sent_at = int(timezone.now().timestamp()) - 300
        recipient = self._awaiting_recipient(campaign, sent_at=old_sent_at)
        new_sent_at = int(timezone.now().timestamp())
        recipient.sent_at = new_sent_at
        recipient.save(update_fields=['sent_at'])

        process_sendgrid_campaign_events([{
            'event': 'bounce',
            'campaign_id': str(campaign.id),
            'campaign_recipient_id': str(recipient.id),
            'sent_at': str(old_sent_at),
            'reason': 'stale',
        }])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.AWAITING_DELIVERY
        assert recipient.sent_at == new_sent_at

    def test_ignores_queued_recipients_not_yet_submitted(self, campaign):
        campaign.run_id = uuid.uuid4()
        campaign.save(update_fields=['run_id'])
        user = UserFactory()
        create_campaign_recipients(Q(**{'id__in': [user.id]}), campaign_id=campaign.id)
        recipient = NotificationCampaignRecipient.objects.get(campaign=campaign, user=user)
        recipient.status = NotificationCampaignRecipientStatus.QUEUED
        recipient.sent_at = int(timezone.now().timestamp())
        recipient.save(update_fields=['status', 'sent_at'])

        process_sendgrid_campaign_events([
            self._event(campaign, recipient, 'delivered'),
        ])

        recipient.refresh_from_db()
        assert recipient.status == NotificationCampaignRecipientStatus.QUEUED
