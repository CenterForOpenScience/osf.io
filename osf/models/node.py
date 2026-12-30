import functools
import itertools
import logging
import re
from urllib.parse import urljoin
import warnings

from rest_framework import status as http_status

import bson
from django.db.models import Q
from dirtyfields import DirtyFieldsMixin
from django.apps import apps
from django.contrib.auth.models import AnonymousUser, Permission
from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import ImproperlyConfigured
from django.core.paginator import Paginator
from django.urls import reverse
from django.db import models, connection, IntegrityError
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.functional import cached_property
from psycopg2._psycopg import AsIs
from typedmodels.models import TypedModel, TypedModelManager
from guardian.models import (
    GroupObjectPermissionBase,
    UserObjectPermissionBase,
)
from guardian.shortcuts import get_objects_for_user

from framework import status
from framework.auth import oauth_scopes
from framework.celery_tasks.handlers import enqueue_task, get_task_from_queue
from framework.exceptions import PermissionsError, HTTPError
from framework.sentry import log_exception
from osf.exceptions import InvalidTagError, NodeStateError, TagNotFoundError, ValidationError
from osf.models.notification_type import NotificationTypeEnum
from .contributor import Contributor
from .collection_submission import CollectionSubmission

from .identifiers import Identifier, IdentifierMixin
from .licenses import NodeLicenseRecord
from .metadata import GuidMetadataRecord
from .mixins import (AddonModelMixin, CommentableMixin, Loggable, GuardianMixin,
                     NodeLinkMixin, SpamOverrideMixin, RegistrationResponseMixin,
                     EditableFieldsMixin, ShareIndexMixin)
from .node_relation import NodeRelation
from .nodelog import NodeLog
from .private_link import PrivateLink
from .tag import Tag
from .user import OSFUser
from .validators import validate_title, validate_doi
from framework.auth.core import Auth
from osf.external.gravy_valet import (
    request_helpers as gv_requests,
    translations as gv_translations,
)
from osf.utils.datetime_aware_jsonfield import DateTimeAwareJSONField
from osf.utils.fields import NonNaiveDateTimeField
from osf.utils.requests import get_request_and_user_id, string_type_request_headers, get_current_request
from osf.utils.workflows import CollectionSubmissionStates, RegistrationModerationStates
from osf.utils import sanitize
from website import language, settings
from website.citations.utils import datetime_to_csl
from website.project import signals as project_signals
from website.project import tasks as node_tasks
from website.project.model import NodeUpdateError
from website.identifiers.tasks import update_doi_metadata_on_change
from website.identifiers.clients import DataCiteClient
from osf import features
from osf.utils.permissions import (
    ADMIN,
    ADMIN_NODE,
    CREATOR_PERMISSIONS,
    PERMISSIONS,
    READ,
    WRITE_NODE,
    READ_NODE,
    WRITE
)
import waffle
from website.util.metrics import OsfSourceTags, CampaignSourceTags
from website.util import api_url_for, api_v2_url, web_url_for
from .base import BaseModel, GuidMixin, GuidMixinQuerySet, check_manually_assigned_guid
from api.base.exceptions import Conflict
from api.caching.tasks import update_storage_usage
from api.caching import settings as cache_settings
from api.caching.utils import storage_usage_cache

logger = logging.getLogger(__name__)


class AbstractNodeQuerySet(GuidMixinQuerySet):

    def get_roots(self):
        return self.filter(
            id__in=self.exclude(type__in=['osf.collection', 'osf.draftnode']).values_list(
                'root_id', flat=True))

    def get_children(self, root, active=False, include_root=False):
        # If `root` is a root node, we can use the 'descendants' related name
        # rather than doing a recursive query
        if root.id == root.root_id:
            query = root.descendants.all() if include_root else root.descendants.exclude(id=root.id)
            if active:
                query = query.filter(is_deleted=False)
            return query
        else:
            sql = """
                WITH RECURSIVE descendants AS (
                SELECT
                    parent_id,
                    child_id,
                    1 AS LEVEL,
                    ARRAY[parent_id] as pids
                FROM %s
                %s
                WHERE is_node_link IS FALSE AND parent_id = %s %s
                UNION ALL
                SELECT
                    d.parent_id,
                    s.child_id,
                    d.level + 1,
                    d.pids || s.parent_id
                FROM descendants AS d
                    JOIN %s AS s
                    ON d.child_id = s.parent_id
                WHERE s.is_node_link IS FALSE AND %s = ANY(pids)
                ) SELECT array_agg(DISTINCT child_id)
                FROM descendants
                WHERE parent_id = %s;
            """
            with connection.cursor() as cursor:
                node_relation_table = AsIs(NodeRelation._meta.db_table)
                cursor.execute(sql, [
                    node_relation_table,
                    AsIs(
                        f'LEFT JOIN osf_abstractnode ON {node_relation_table}.child_id = osf_abstractnode.id' if active else ''),
                    root.pk,
                    AsIs('AND osf_abstractnode.is_deleted IS FALSE' if active else ''),
                    node_relation_table,
                    root.pk,
                    root.pk])
                row = cursor.fetchone()[0]
                if not row:
                    return AbstractNode.objects.filter(id=root.pk) if include_root else AbstractNode.objects.none()
                if include_root:
                    row.append(root.pk)
                return AbstractNode.objects.filter(id__in=row)

    def can_view(self, user=None, private_link=None, **custom_filters):
        if private_link is not None:
            if isinstance(private_link, PrivateLink):
                private_link = private_link.key
            if not isinstance(private_link, str):
                raise TypeError(f'"private_link" must be either {str} or {PrivateLink}. Got {private_link!r}')

            return self.filter(private_links__is_deleted=False, private_links__key=private_link).filter(
                is_deleted=False)

        # By default, only public nodes are shown. However, custom filters can be provided.
        # This is useful when you want to display a specific subset of nodes unrelated to
        # the current user (e.g. only `pending` nodes for moderators).
        qs = self.filter(is_public=True) if not custom_filters else self.filter(**custom_filters)
        if user is not None and not isinstance(user, AnonymousUser):
            qs |= get_objects_for_user(user, READ_NODE, self, with_superuser=False)
            qs |= self.extra(where=["""
                "osf_abstractnode".id in (
                    WITH RECURSIVE implicit_read AS (
                        SELECT N.id as node_id
                        FROM osf_abstractnode as N, auth_permission as P, osf_nodegroupobjectpermission as G, osf_osfuser_groups as UG
                        WHERE P.codename = 'admin_node'
                        AND G.permission_id = P.id
                        AND UG.osfuser_id = %s
                        AND G.group_id = UG.group_id
                        AND G.content_object_id = N.id
                        AND N.type = 'osf.node'
                    UNION ALL
                        SELECT "osf_noderelation"."child_id"
                        FROM "implicit_read"
                        LEFT JOIN "osf_noderelation" ON "osf_noderelation"."parent_id" = "implicit_read"."node_id"
                        WHERE "osf_noderelation"."is_node_link" IS FALSE
                    ) SELECT * FROM implicit_read
                )
            """], params=(user.id,))

        return qs.filter(is_deleted=False)


class AbstractNodeManager(TypedModelManager):

    def get_queryset(self):
        qs = AbstractNodeQuerySet(self.model, using=self._db)
        # Filter by typedmodels type
        return self._filter_by_type(qs)

    # AbstractNodeQuerySet methods

    def get_roots(self):
        return self.get_queryset().get_roots()

    def get_children(self, root, active=False, include_root=False):
        return self.get_queryset().get_children(root, active=active, include_root=include_root)

    def can_view(self, user=None, private_link=None):
        return self.get_queryset().can_view(user=user, private_link=private_link)

    def get_nodes_for_user(self, user, permission=READ_NODE, base_queryset=None, include_public=False):
        """
        Return all AbstractNodes that the user has permissions to - either through contributorship or group membership.
        - similar to guardian.get_objects_for_user(self, READ_NODE, AbstractNode, with_superuser=False).  If include_public is True,
        queryset is expanded to include public nodes.

        :param User user: User object to check
        :param permission: Permission string to check, official perm, i.e. 'read_node', 'write_node', 'admin_node'
        :param base_queryset: If filtering on a smaller queryset is desired, pass in a starting queryset
        :param include_public: If True, will include public nodes in query that user may not have explicit perms to
        :returns node queryset that the user has perms to
        """
        OSFUserGroup = apps.get_model('osf', 'osfuser_groups')
        if base_queryset is None:
            base_queryset = self

        if permission not in PERMISSIONS:
            raise ValueError(f'Permission must be one of {PERMISSIONS[0]}, {PERMISSIONS[1]}, or {PERMISSIONS[2]}.')

        nodes = base_queryset.filter(is_deleted=False)
        permission_object_id = Permission.objects.get(codename=permission).id
        user_groups = OSFUserGroup.objects.filter(osfuser_id=user.id if user else None).values_list('group_id',
                                                                                                    flat=True)
        node_groups = NodeGroupObjectPermission.objects.filter(group_id__in=user_groups,
                                                               permission_id=permission_object_id).values_list(
            'content_object_id', flat=True)
        query = Q(id__in=node_groups)
        if include_public:
            query |= Q(is_public=True)
        return nodes.filter(query)


class AbstractNode(DirtyFieldsMixin, TypedModel, AddonModelMixin, IdentifierMixin, EditableFieldsMixin, GuardianMixin,
                   NodeLinkMixin, CommentableMixin, SpamOverrideMixin, Loggable, GuidMixin, RegistrationResponseMixin,
                   ShareIndexMixin, BaseModel):
    """
    All things that inherit from AbstractNode will appear in
    the same table and will be differentiated by the `type` column.
    """

    #: Whether this is a pointer or not
    primary = True
    settings_type = 'node'  # Needed for addons

    FIELD_ALIASES = {
        # TODO: Find a better way
        '_id': 'guids___id',
        'nodes': '_nodes',
        'contributors': '_contributors',
    }

    # Node fields that trigger an update to Solr on save
    SEARCH_UPDATE_FIELDS = {
        'title',
        'category',
        'description',
        'is_fork',
        'retraction',
        'embargo',
        'is_public',
        'is_deleted',
        'node_license',
    }

    # Node fields that trigger an identifier update on save
    IDENTIFIER_UPDATE_FIELDS = {
        'title',
        'description',
        'is_public',
        'contributors',
        'is_deleted',
        'node_license'
    }

    # Node fields that trigger a check to the spam filter on save
    SPAM_CHECK_FIELDS = {
        'title',
        'description',
    }

    SPAM_ADDONS = {
        'forward': 'addons_forward_node_settings__url',
        'wiki': 'wikis__versions__content'
    }

    # Fields that are writable by Node.update
    WRITABLE_WHITELIST = [
        'title',
        'description',
        'category',
        'is_public',
        'node_license',
    ]

    # Named constants
    PRIVATE = 'private'
    PUBLIC = 'public'

    LICENSE_QUERY = re.sub(r'\s+', ' ', """WITH RECURSIVE ascendants AS (
            SELECT
                N.node_license_id,
                R.parent_id
            FROM "{noderelation}" AS R
                JOIN "{abstractnode}" AS N ON N.id = R.parent_id
            WHERE R.is_node_link IS FALSE
                AND R.child_id = %s
        UNION ALL
            SELECT
                N.node_license_id,
                R.parent_id
            FROM ascendants AS D
                JOIN "{noderelation}" AS R ON D.parent_id = R.child_id
                JOIN "{abstractnode}" AS N ON N.id = R.parent_id
            WHERE R.is_node_link IS FALSE
            AND D.node_license_id IS NULL
    ) SELECT {fields} FROM "{nodelicenserecord}"
    WHERE id = (SELECT node_license_id FROM ascendants WHERE node_license_id IS NOT NULL) LIMIT 1;""")

    _contributors = models.ManyToManyField(OSFUser,
                                           through=Contributor,
                                           related_name='nodes')

    creator = models.ForeignKey(OSFUser,
                                db_index=True,
                                related_name='nodes_created',
                                on_delete=models.SET_NULL,
                                null=True, blank=True)
    deleted_date = NonNaiveDateTimeField(null=True, blank=True)
    deleted = NonNaiveDateTimeField(null=True, blank=True)
    file_guid_to_share_uuids = DateTimeAwareJSONField(default=dict, blank=True)
    forked_date = NonNaiveDateTimeField(db_index=True, null=True, blank=True)
    forked_from = models.ForeignKey('self',
                                    related_name='forks',
                                    on_delete=models.SET_NULL,
                                    null=True, blank=True)
    is_fork = models.BooleanField(default=False, db_index=True)
    is_public = models.BooleanField(default=False, db_index=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    access_requests_enabled = models.BooleanField(null=True, blank=True, default=True, db_index=True)

    custom_citation = models.TextField(blank=True, null=True)

    # One of 'public', 'private'
    # TODO: Add validator
    comment_level = models.CharField(default='public', max_length=10)

    root = models.ForeignKey('AbstractNode',
                             default=None,
                             related_name='descendants',
                             on_delete=models.SET_NULL, null=True, blank=True)

    _nodes = models.ManyToManyField('AbstractNode',
                                    through=NodeRelation,
                                    through_fields=('parent', 'child'),
                                    related_name='parent_nodes')

    files = GenericRelation('osf.OsfStorageFile', object_id_field='target_object_id',
                            content_type_field='target_content_type')

    # For ContributorMixin
    guardian_object_type = 'node'

    # For ContributorMixin
    base_perms = PERMISSIONS

    groups = {
        'read': (READ_NODE,),
        'write': (READ_NODE, WRITE_NODE,),
        'admin': (READ_NODE, WRITE_NODE, ADMIN_NODE,)
    }
    group_format = 'node_{self.id}_{group}'

    article_doi = models.CharField(max_length=128,
                                   validators=[validate_doi],
                                   null=True, blank=True)

    custom_storage_usage_limit_public = models.DecimalField(decimal_places=9, max_digits=100, null=True, blank=True)
    custom_storage_usage_limit_private = models.DecimalField(decimal_places=9, max_digits=100, null=True, blank=True)

    schema_responses = GenericRelation('osf.SchemaResponse', related_query_name='nodes')

    class Meta:
        base_manager_name = 'objects'
        index_together = (('is_public', 'is_deleted', 'type'))
        permissions = (
            ('view_node', 'Can view node details'),
            ('read_node', 'Can read the node'),
            ('write_node', 'Can edit the node'),
            ('admin_node', 'Can manage the node'),
        )

    objects = AbstractNodeManager()

    @cached_property
    def parent_node(self):
        try:
            node_rel = self._parents.filter(is_node_link=False)[0]
        except IndexError:
            node_rel = None
        if node_rel:
            parent = node_rel.parent
            if parent:
                return parent
        return None

    @property
    def storage_limit_status(self):
        """ This should indicate if a node is at or over a certain storage threshold indicating a status. If nodes have
        a custom limit this should indicate that."""
        return settings.StorageLimits.from_node_usage(
            self.storage_usage,
            self.custom_storage_usage_limit_private,
            self.custom_storage_usage_limit_public
        )

    @property
    def nodes(self):
        """Return queryset of nodes."""
        return self.get_nodes()

    @property
    def node_ids(self):
        return list(self._nodes.all().values_list('guids___id', flat=True))

    @property
    def linked_from(self):
        """Return the nodes that have linked to this node."""
        return self.parent_nodes.filter(node_relations__is_node_link=True)

    @property
    def linked_from_collections(self):
        """Return the collections that have linked to this node."""
        return self.linked_from.filter(type='osf.collection')

    def get_nodes(self, **kwargs):
        """Return list of children nodes. ``kwargs`` are used to filter against
        children. In addition `is_node_link=<bool>` can be passed to filter against
        node links.
        """
        # Prepend 'child__' to kwargs for filtering
        filter_kwargs = {}
        if 'is_node_link' in kwargs:
            filter_kwargs['is_node_link'] = kwargs.pop('is_node_link')
        for key, val in kwargs.items():
            filter_kwargs[f'child__{key}'] = val
        node_relations = (NodeRelation.objects.filter(parent=self, **filter_kwargs)
                          .select_related('child')
                          .order_by('_order'))
        return [each.child for each in node_relations]

    @property
    def linked_nodes(self):
        child_pks = NodeRelation.objects.filter(
            parent=self,
            is_node_link=True
        ).select_related('child').values_list('child', flat=True)
        return self._nodes.filter(pk__in=child_pks)

    # permissions = Permissions are now on contributors
    piwik_site_id = models.IntegerField(null=True, blank=True)
    suspended = models.BooleanField(default=False, db_index=True)

    # The node (if any) used as a template for this node's creation
    template_node = models.ForeignKey('self',
                                      related_name='templated_from',
                                      on_delete=models.SET_NULL,
                                      null=True, blank=True)
    # Dictionary field mapping node wiki page to sharejs private uuid.
    # {<page_name>: <sharejs_id>}
    wiki_private_uuids = DateTimeAwareJSONField(default=dict, blank=True)

    identifiers = GenericRelation(Identifier, related_query_name='nodes')

    def __init__(self, *args, **kwargs):
        self._parent = kwargs.pop('parent', None)
        self._is_templated_clone = False
        super().__init__(*args, **kwargs)

    def __repr__(self):
        return ('(title={self.title!r}, category={self.category!r}) '
                'with guid {self._id!r}').format(self=self)

    @property
    def is_registration(self):
        """For v1 compat."""
        return False

    @property
    def is_original(self):
        return not self.is_registration and not self.is_fork

    @property
    def collection_submissions(self):
        return CollectionSubmission.objects.filter(
            guid=self.guids.first(),
            collection__provider__isnull=False,
            collection__deleted__isnull=True,
            collection__is_bookmark_collection=False,
        )

    @property
    def has_linked_published_preprints(self):
        # Node holds supplemental material for published preprint(s)
        Preprint = apps.get_model('osf.Preprint')
        return self.preprints.filter(Preprint.objects.no_user_query).exists()

    @property
    def is_collection(self):
        """For v1 compat"""
        return False

    @property  # TODO Separate out for submodels
    def absolute_api_v2_url(self):
        if self.is_registration:
            path = f'/registrations/{self._id}/'
        elif self.is_collection:
            path = f'/collections/{self._id}/'
        elif self.type == 'osf.draftnode':
            path = f'/draft_nodes/{self._id}/'
        else:
            path = f'/nodes/{self._id}/'
        return api_v2_url(path)

    @property
    def absolute_url(self):
        if not self.url:
            return None
        return urljoin(settings.DOMAIN, self.url)

    @property
    def deep_url(self):
        return f'/project/{self._primary_key}/'

    @property
    def sanction(self):
        """For v1 compat. Registration has the proper implementation of this property."""
        return None

    @property
    def is_retracted(self):
        """For v1 compat."""
        return False

    @property
    def is_pending_registration(self):
        """For v1 compat."""
        return False

    @property
    def is_pending_retraction(self):
        """For v1 compat."""
        return False

    @property
    def is_pending_embargo(self):
        """For v1 compat."""
        return False

    @property
    def is_embargoed(self):
        """For v1 compat."""
        return False

    @property
    def archiving(self):
        """For v1 compat."""
        return False

    @property
    def embargo_end_date(self):
        """For v1 compat."""
        return False

    @property
    def forked_from_guid(self):
        if self.forked_from:
            return self.forked_from._id
        return None

    @property
    def linked_nodes_self_url(self):
        return self.absolute_api_v2_url + 'relationships/linked_nodes/'

    @property
    def linked_registrations_self_url(self):
        return self.absolute_api_v2_url + 'relationships/linked_registrations/'

    @property
    def linked_nodes_related_url(self):
        return self.absolute_api_v2_url + 'linked_nodes/'

    @property
    def linked_registrations_related_url(self):
        return self.absolute_api_v2_url + 'linked_registrations/'

    @property
    def institutions_url(self):
        return self.absolute_api_v2_url + 'institutions/'

    @property
    def institutions_relationship_url(self):
        return self.absolute_api_v2_url + 'relationships/institutions/'

    @property
    def callbacks_url(self):
        return self.absolute_api_v2_url + 'callbacks/'

    # For Comment API compatibility
    @property
    def target_type(self):
        """The object "type" used in the OSF v2 API."""
        return 'nodes'

    @property
    def root_target_page(self):
        """The comment page type associated with Nodes."""
        Comment = apps.get_model('osf.Comment')
        return Comment.OVERVIEW

    def belongs_to_node(self, node_id):
        """Check whether this node matches the specified node."""
        return self._id == node_id

    @property
    def category_display(self):
        """The human-readable representation of this node's category."""
        return settings.NODE_CATEGORY_MAP[self.category]

    @property
    def url(self):
        return f'/{self._primary_key}/'

    @property
    def api_url(self):
        if not self.url:
            logger.error(f'Node {self._id} has a parent that is not a project')
            return None
        return f'/api/v1{self.deep_url}'

    @property
    def display_absolute_url(self):
        url = self.absolute_url
        if url is not None:
            return re.sub(r'https?:', '', url).strip('/')

    @property
    def nodes_active(self):
        return self._nodes.filter(is_deleted=False)

    def web_url_for(self, view_name, _absolute=False, _guid=False, *args, **kwargs):
        return web_url_for(view_name, pid=self._primary_key,
                           _absolute=_absolute, _guid=_guid, *args, **kwargs)

    def api_url_for(self, view_name, _absolute=False, *args, **kwargs):
        return api_url_for(view_name, pid=self._primary_key, _absolute=_absolute, *args, **kwargs)

    def api_v2_url_for(self, path_str, params=None, **kwargs):
        return api_url_for(path_str, params=params, **kwargs)

    @property
    def project_or_component(self):
        # The distinction is drawn based on whether something has a parent node, rather than by category
        return 'project' if not self.parent_node else 'component'

    @property
    def templated_list(self):
        return self.templated_from.filter(is_deleted=False)

    @property
    def draft_registrations_active(self):
        DraftRegistration = apps.get_model('osf.DraftRegistration')
        return DraftRegistration.objects.filter(
            models.Q(branched_from=self) &
            models.Q(deleted__isnull=True) &
            (
                models.Q(registered_node=None)
                | models.Q(registered_node__deleted__isnull=False)
                | models.Q(registered_node__moderation_state=RegistrationModerationStates.REJECTED.db_name)
            ),
        )

    @property
    def has_active_draft_registrations(self):
        return self.draft_registrations_active.exists()

    @property
    def csl(self):  # formats node information into CSL format for citation parsing
        """a dict in CSL-JSON schema

        For details on this schema, see:
            https://github.com/citation-style-language/schema#csl-json-schema
        """
        csl = {
            'id': self._id,
            'title': sanitize.unescape_entities(self.title),
            'author': [
                contributor.csl_name(self._id)  # method in auth/model.py which parses the names of authors
                for contributor in self.visible_contributors
            ],
            'publisher': 'OSF',
            'type': 'webpage',
            'URL': self.display_absolute_url,
        }

        doi = self.get_identifier_value('doi')
        if doi:
            csl['DOI'] = doi

        if self.registered_date:
            csl['issued'] = datetime_to_csl(self.registered_date)
        else:
            if self.logs.exists():
                csl['issued'] = datetime_to_csl(self.logs.latest().date)

        return csl

    @property
    def should_request_identifiers(self):
        return not self.all_tags.filter(name='qatest').exists()

    @classmethod
    def bulk_update_search(cls, nodes, index=None):
        from api.share.utils import update_share
        for _node in nodes:
            update_share(_node)
        from website.search import search, exceptions
        try:
            serialize = functools.partial(search.update_node, index=index, bulk=True, async_update=False)
            search.bulk_update_nodes(serialize, nodes, index=index)
        except exceptions.SearchUnavailableError as e:
            logger.exception(e)
            log_exception(e)

    def update_search(self):
        from api.share.utils import update_share
        update_share(self)
        from website.search import search, exceptions
        try:
            search.update_node(self, bulk=False, async_update=True)
            if self.collection_submissions.exists() and self.is_public:
                search.update_collected_metadata(self._id)
        except exceptions.SearchUnavailableError as e:
            logger.exception(e)
            log_exception(e)

    def delete_search_entry(self):
        from website.search import search, exceptions
        try:
            search.delete_node(self)
        except exceptions.SearchUnavailableError as e:
            logger.exception(e)
            log_exception(e)

    @classmethod
    def find_by_institutions(cls, inst, query=None):
        return inst.nodes.filter(query) if query else inst.nodes.all()

    def _is_embargo_date_valid(self, end_date):
        now = timezone.now()
        if (end_date - now) >= settings.EMBARGO_END_DATE_MIN:
            if (end_date - now) <= settings.EMBARGO_END_DATE_MAX:
                return True
        return False

    def can_view(self, auth):
        if auth and getattr(auth.private_link, 'anonymous', False):
            return auth.private_link.nodes.filter(pk=self.pk).exists()

        if not auth and not self.is_public:
            return False

        return (self.is_public or
                (auth.user and self.has_permission(auth.user, READ)) or
                auth.private_key in self.private_link_keys_active or
                self.is_admin_parent(auth.user))

    def can_edit(self, auth=None, user=None):
        """Return if a user is authorized to edit this node.
        Must specify one of (`auth`, `user`).

        :param Auth auth: Auth object to check
        :param User user: User object to check
        :returns: Whether user has permission to edit this node.
        """
        if not auth and not user:
            raise ValueError('Must pass either `auth` or `user`')
        if auth and user:
            raise ValueError('Cannot pass both `auth` and `user`')
        user = user or auth.user
        if auth:
            is_api_node = auth.api_node == self
        else:
            is_api_node = False
        return (user and self.has_permission(user, WRITE)) or is_api_node

    def get_logs_queryset(self, auth):
        return NodeLog.objects.filter(
            node_id=self.id,
            should_hide=False
        ).order_by('-date').prefetch_related(
            'node__guids', 'user__guids', 'original_node__guids',
        )

    def get_absolute_url(self):
        return self.absolute_api_v2_url

    def has_permission_on_children(self, user, permission):
        """Checks if the given user has a given permission on any child nodes
            that are not registrations or deleted
        """
        if self.has_permission(user, permission):
            return True
        for node in self.nodes_primary.filter(is_deleted=False):
            if node.has_permission_on_children(user, permission):
                return True
        return False

    def is_admin_parent(self, user, include_group_admin=True):
        """
        :param user: OSFUser to check for admin permissions
        :param bool include_group_admin: Check if a user is an admin on the parent project via a group.
                                    Useful for checking parent permissions for non-group actions like registrations.
        :return: bool Does the user have admin permissions on this object or its parents?
        """
        if self.has_permission(user, ADMIN, check_parent=False):
            ret = True
            if not include_group_admin and not self.is_contributor(user):
                ret = False
            return ret
        parent = self.parent_node
        if parent:
            return parent.is_admin_parent(user, include_group_admin=include_group_admin)
        return False

    def find_readable_descendants(self, auth):
        """ Returns a generator of first descendant node(s) readable by <user>
        in each descendant branch.
        """
        new_branches = []
        for node in self.nodes_primary.filter(is_deleted=False):
            if node.can_view(auth):
                yield node
            else:
                new_branches.append(node)

        for bnode in new_branches:
            for node in bnode.find_readable_descendants(auth):
                yield node

    @property
    def parents(self):
        if self.parent_node:
            return [self.parent_node] + self.parent_node.parents
        return []

    def get_users_with_perm(self, permission):
        # Returns queryset of all User objects with a specific permission for the given node
        # Can either have these perms through contributorship or group membership.
        # Implicit admin not included here, and superusers not included.
        if permission not in self.groups:
            return False

        perm = Permission.objects.get(codename=f'{permission}_node')
        node_group_objects = NodeGroupObjectPermission.objects.filter(permission_id=perm.id,
                                                                      content_object_id=self.id).values_list('group_id',
                                                                                                             flat=True)
        return OSFUser.objects.filter(groups__id__in=node_group_objects).distinct('id', 'family_name')

    @property
    def admin_contributor_or_group_member_ids(self):
        # Overrides ContributorMixin
        # Admin contributors or group members on parent, or current resource,
        # Called when removing project subscriptions.
        return self._get_admin_user_ids(include_self=True)

    @property
    def parent_admin_contributor_ids(self):
        """
        Contributors who have admin permissions on a parent (excludes group members),
        and by default, don't have perms on the current node

        """
        return self._get_admin_contributor_ids()

    def _get_admin_contributor_ids(self, include_self=False):
        def get_admin_contributor_ids(node):
            return node.get_group(ADMIN).user_set.filter(is_active=True).values_list('guids___id', flat=True)

        contributor_ids = set(self.contributors.values_list('guids___id', flat=True))
        admin_ids = set(get_admin_contributor_ids(self)) if include_self else set()
        for parent in self.parents:
            admins = get_admin_contributor_ids(parent)
            admin_ids.update(set(admins).difference(contributor_ids))
        return admin_ids

    @property
    def parent_admin_contributors(self):
        """
        Returns node contributors who are admins on the parent node and not the current
        node (excludes group members)
        """
        return OSFUser.objects.filter(
            guids___id__in=self.parent_admin_contributor_ids
        ).order_by('family_name')

    @property
    def parent_admin_user_ids(self):
        return self._get_admin_user_ids()

    def _get_admin_user_ids(self, include_self=False):
        def get_admin_user_ids(node):
            return node.get_users_with_perm(ADMIN).values_list('guids___id', flat=True)

        contributor_ids = set(self.get_users_with_perm(READ).values_list('guids___id', flat=True))
        admin_ids = set(get_admin_user_ids(self)) if include_self else set()
        for parent in self.parents:
            admins = get_admin_user_ids(parent)
            admin_ids.update(set(admins).difference(contributor_ids))
        return admin_ids

    @property
    def parent_admin_users(self):
        """
        Returns users who are admins on the parent node (and not the current node)

        Includes contributors and members of OSF Groups
        """
        return OSFUser.objects.filter(
            guids___id__in=self.parent_admin_user_ids
        ).order_by('family_name')

    @property
    def contributors_and_group_members(self):
        """
        Returns a queryset of all users who are either contributors
        on the node, or have permission through OSFGroup membership
        """
        return self.get_users_with_perm(READ)

    @property
    def registrations_all(self):
        """For v1 compat."""
        return self.registrations.all()

    @cached_property
    def osfstorage_region(self):
        from addons.osfstorage.models import Region
        osfs_settings = self._settings_model('osfstorage')
        region_subquery = osfs_settings.objects.filter(owner=self.id).values_list('region_id', flat=True)[0]
        return Region.objects.get(id=region_subquery)

    @property
    def parent_id(self):
        if hasattr(self, 'annotated_parent_id'):
            # If node has been annotated with "annotated_parent_id"
            # in a queryset, use that value.  Otherwise, fetch the parent_node guid.
            return self.annotated_parent_id
        else:
            if self.parent_node:
                return self.parent_node._id
            return None

    @property
    def license(self):
        if self.node_license_id:
            return self.node_license
        with connection.cursor() as cursor:
            cursor.execute(self.LICENSE_QUERY.format(
                abstractnode=AbstractNode._meta.db_table,
                noderelation=NodeRelation._meta.db_table,
                nodelicenserecord=NodeLicenseRecord._meta.db_table,
                fields=', '.join(f'"{NodeLicenseRecord._meta.db_table}"."{f.column}"' for f in
                                 NodeLicenseRecord._meta.concrete_fields)
            ), [self.id])
            res = cursor.fetchone()
            if res:
                return NodeLicenseRecord.from_db(self._state.db, None, res)
        return None

    @property
    def all_tags(self):
        """Return a queryset containing all of this node's tags (incl. system tags)."""
        # Tag's default manager only returns non-system tags, so we can't use self.tags
        return Tag.all_tags.filter(abstractnode_tagged=self)

    @property
    def system_tags_objects(self):
        return self.all_tags.filter(system=True)

    @property
    def system_tags(self):
        """The system tags associated with this node. This currently returns a list of string
        names for the tags, for compatibility with v1. Eventually, we can just return the
        QuerySet.
        """
        return self.system_tags_objects.values_list('name', flat=True)

    # Override Taggable
    def add_tag_log(self, tag, auth):
        self.add_log(
            action=NodeLog.TAG_ADDED,
            params={
                'parent_node': self.parent_id,
                'node': self._id,
                'tag': tag.name
            },
            auth=auth,
            save=False
        )

    # Override Taggable
    def on_tag_added(self, tag):
        self.update_search()

    def remove_tag(self, tag, auth, save=True):
        if not tag:
            raise InvalidTagError

        tag_obj = self.tags.filter(name=tag).first() or self.all_tags.filter(name=tag).first()
        if not tag_obj:
            raise TagNotFoundError

        if tag_obj.system:
            # because system tags are hidden by default TagManager
            tag_obj.delete()
        else:
            self.tags.remove(tag_obj)
            self.add_log(
                action=NodeLog.TAG_REMOVED,
                params={
                    'parent_node': self.parent_id,
                    'node': self._id,
                    'tag': tag,
                },
                auth=auth,
                save=False,
            )

        if save:
            self.save()

        self.update_search()
        return True

    def remove_tags(self, tags, auth, save=True):
        """
        Unlike remove_tag, this optimization method assumes that the provided
        tags are already present on the node.
        """
        super().remove_tags(tags, auth, save)
        self.update_search()
        return True

    def set_visible(self, user, visible, log=True, auth=None, save=False):
        if not self.is_contributor(user):
            raise ValueError(f'User {user} not in contributors')
        if visible and not Contributor.objects.filter(node=self, user=user, visible=True).exists():
            contributor = Contributor.objects.get(
                node=self,
                user=user,
                visible=False
            )
            try:
                contributor.visible = True
                contributor.save()
            except IntegrityError as e:
                if 'Curators cannot be made bibliographic contributors' in str(e):
                    raise Conflict(str(e)) from e
                raise e
        elif not visible and Contributor.objects.filter(node=self, user=user, visible=True).exists():
            if Contributor.objects.filter(node=self, visible=True).count() == 1:
                raise ValueError('Must have at least one visible contributor')
            Contributor.objects.filter(node=self, user=user, visible=True).update(visible=False)
        else:
            return
        message = (
            NodeLog.MADE_CONTRIBUTOR_VISIBLE
            if visible
            else NodeLog.MADE_CONTRIBUTOR_INVISIBLE
        )
        if log:
            self.add_log(
                message,
                params={
                    'parent': self.parent_id,
                    'node': self._id,
                    'contributors': [user._id],
                },
                auth=auth,
                save=False,
            )
        if save:
            self.save()

    @property
    def log_class(self):
        # Override for ContributorMixin
        return NodeLog

    @property
    def contributor_class(self):
        # Override for ContributorMixin
        return Contributor

    @property
    def contributor_kwargs(self):
        # Override for ContributorMixin
        return {'node': self}

    @property
    def log_params(self):
        # Override for ContributorMixin, some node logs were using
        # parent node as "parent", others use "project" as parent.
        # Logging both for consistency
        return {
            'parent_node': self.parent_id,
            'project': self.parent_id,
            'node': self._primary_key,
        }

    @property
    def order_by_contributor_field(self):
        # Needed for Contributor Mixin
        return 'contributor___order'

    @property
    def state_error(self):
        # Override for ContributorMixin
        return NodeStateError

    @property
    def visible_contributors(self):
        # Override for ContributorMixin
        OSFUser = apps.get_model('osf.OSFUser')
        return OSFUser.objects.filter(
            contributor__node=self,
            contributor__visible=True
        ).order_by('contributor___order')

    def get_spam_fields(self, saved_fields=None):
        # Override for SpamOverrideMixin
        check_fields = self.SPAM_CHECK_FIELDS.copy()
        for addon, check_field in self.SPAM_ADDONS.items():
            if self.has_addon(addon):
                check_fields.add(check_field)

        if not saved_fields or (self.is_public and 'is_public' in saved_fields):
            return check_fields
        return check_fields.intersection(saved_fields)

    def callback(self, callback, recursive=False, *args, **kwargs):
        """Invoke callbacks of attached add-ons and collect messages.

        :param str callback: Name of callback method to invoke
        :param bool recursive: Apply callback recursively over nodes
        :return list: List of callback messages
        """
        messages = []

        for addon in self.get_addons():
            method = getattr(addon, callback)
            message = method(self, *args, **kwargs)
            if message:
                messages.append(message)

        if recursive:
            for child in self._nodes.filter(is_deleted=False):
                messages.extend(
                    child.callback(
                        callback, recursive, *args, **kwargs
                    )
                )

        return messages

    def can_comment(self, auth):
        if self.comment_level == 'public':
            return auth.logged_in and (
                self.is_public or
                (auth.user and self.has_permission(auth.user, READ))
            )
        return self.is_contributor_or_group_member(auth.user)

    def check_privacy_change_viability(self, auth=None):
        if auth and isinstance(self, Node):
            if self.storage_limit_status is settings.StorageLimits.NOT_CALCULATED:
                raise NodeStateError('This project\'s node storage usage could not be calculated. Please try again.')
            elif self.storage_limit_status.value >= settings.StorageLimits.OVER_PRIVATE:
                raise NodeStateError(
                    'This project exceeds private project storage limits and thus cannot be converted into a private project.')

    def set_privacy(self, permissions, auth=None, log=True, save=True, meeting_creation=False, check_addons=True, force=False, should_hide=False):
        """Set the permissions for this node. Also, based on meeting_creation, queues
        an email to user about abilities of public projects.

        :param permissions: A string, either 'public' or 'private'
        :param auth: All the auth information including user, API key.
        :param bool log: Whether to add a NodeLog for the privacy change.
        :param bool meeting_creation: Whether this was created due to a meetings email.
        :param bool check_addons: Check and collect messages for addons?
        :param bool force: force private for spam.
        """
        if auth and not self.has_permission(auth.user, ADMIN):
            raise PermissionsError('Must be an admin to change privacy settings.')

        if permissions == 'public' and not self.is_public:
            if self.is_spam or (settings.SPAM_FLAGGED_MAKE_NODE_PRIVATE and self.is_spammy):
                # TODO: Should say will review within a certain agreed upon time period.
                raise NodeStateError(
                    'This project has been marked as spam. Please contact the help desk if you think this is in error.')
            if self.is_registration:
                if self.is_pending_embargo:
                    raise NodeStateError('An unapproved embargoed registration cannot be made public.')
                elif self.is_pending_registration:
                    raise NodeStateError('An unapproved registration cannot be made public.')
                elif self.is_embargoed:
                    # Embargoed registrations can be made public early
                    self.request_embargo_termination(auth.user)
                    return False

                if self.should_request_identifiers and not self.get_identifier_value('doi'):
                    try:
                        doi = (self.request_identifier('doi') or {}).get('doi')
                        if not doi:
                            raise ValueError('DOI creation returned no DOI')
                    except Exception as e:
                        from osf.models.admin_log_entry import update_admin_log, DOI_CREATION_FAILED
                        logger.exception(
                            'Failed to create DOI for registration %s during set_privacy.', self._id
                        )
                        if auth and auth.user:
                            update_admin_log(
                                user_id=auth.user.id,
                                object_id=self._id,
                                object_repr=f'Registration {self.title}',
                                message=f'DOI creation failed during make public: {e}',
                                action_flag=DOI_CREATION_FAILED
                            )
                    else:
                        self.set_identifier_value('doi', doi)
            self.is_public = True
        elif permissions == 'private' and self.is_public:
            if self.is_registration and not self.is_pending_embargo and not force:
                raise NodeStateError('Public registrations must be withdrawn, not made private.')

            self.check_privacy_change_viability(auth)

            self.is_public = False
            self._remove_from_associated_collections(auth, force=force)
        else:
            return False

        # After set permissions callback
        if check_addons:
            for addon in self.get_addons():
                message = addon.after_set_privacy(self, permissions)
                if message:
                    status.push_status_message(message, kind='info', trust=False)

        # Update existing identifiers metadata
        if self.get_identifier_value('doi'):
            try:
                update_doi_metadata_on_change(self._id)
            except Exception as e:
                from osf.models.admin_log_entry import update_admin_log, DOI_UPDATE_FAILED
                logger.exception(
                    f'Failed to update DOI metadata for {self._id} during set_privacy. '
                )
                # Log DOI metadata update failures for tracking
                if auth and auth.user and self.is_registration:
                    update_admin_log(
                        user_id=auth.user.id,
                        object_id=self._id,
                        object_repr=f'Registration {self.title}',
                        message=f'DOI metadata update failed: {str(e)}. DataCite may be unavailable.',
                        action_flag=DOI_UPDATE_FAILED
                    )

        if log:
            action = NodeLog.MADE_PUBLIC if permissions == 'public' else NodeLog.MADE_PRIVATE
            self.add_log(
                action=action,
                params={
                    'project': self.parent_id,
                    'node': self._primary_key,
                },
                auth=auth,
                save=False,
                should_hide=should_hide
            )
        if save:
            self.save()
        if auth and permissions == 'public':
            for contributor in self.contributors:
                NotificationTypeEnum.NODE_NEW_PUBLIC_PROJECT.instance.emit(
                    user=contributor,
                    subscribed_object=self,
                    event_context={
                        'user_fullname': contributor.fullname,
                        'domain': settings.DOMAIN,
                        'nid': self._id,
                        'project_title': self.title,
                        'node_absolute_url': self.absolute_url,
                    },
                    save=False
                )
        return True

    @property
    def private_links_active(self):
        if self.is_spammy:
            return PrivateLink.objects.none()
        return self.private_links.filter(is_deleted=False)

    @property
    def private_link_keys_active(self):
        if self.is_spammy:
            return set()
        return self.private_links.filter(is_deleted=False).values_list('key', flat=True)

    @property
    def private_link_keys_deleted(self):
        return self.private_links.filter(is_deleted=True).values_list('key', flat=True)

    def get_root(self):
        sql = """
            WITH RECURSIVE ascendants AS (
              SELECT
                parent_id,
                child_id,
                1 AS LEVEL,
                ARRAY[child_id] as cids
              FROM %s
              WHERE is_node_link IS FALSE and child_id = %s
              UNION ALL
              SELECT
                S.parent_id,
                D.child_id,
                D.level + 1,
                D.cids || S.child_id
              FROM ascendants AS D
                JOIN %s AS S
                  ON D.parent_id = S.child_id
              WHERE S.is_node_link IS FALSE
                AND %s = ANY(cids)
            ) SELECT parent_id
              FROM ascendants
              WHERE child_id = %s
              ORDER BY level DESC
              LIMIT 1;
        """
        with connection.cursor() as cursor:
            node_relation_table = AsIs(NodeRelation._meta.db_table)
            cursor.execute(sql, [node_relation_table, self.pk, node_relation_table, self.pk, self.pk])
            res = cursor.fetchone()
            if res:
                return AbstractNode.objects.get(pk=res[0])
            return self

    def find_readable_antecedent(self, auth):
        """ Returns first antecedent node readable by <user>.
        """
        next_parent = self.parent_node
        while next_parent:
            if next_parent.can_view(auth):
                return next_parent
            next_parent = next_parent.parent_node

    def copy_contributors_from(self, resource):
        """Copies the contributors from node (including permissions and visibility) into this node."""
        contribs = []
        current_contributors = self.contributor_set.values_list('user_id', flat=True)
        for contrib in resource.contributor_set.all():
            if contrib.user.id not in current_contributors:
                permission = contrib.permission
                node_contrib = Contributor(
                    node=self,
                    user=contrib.user,
                    _order=contrib._order,
                    visible=contrib.visible
                )
                contribs.append(node_contrib)
                self.add_permission(contrib.user, permission, save=True)
        Contributor.objects.bulk_create(contribs)

    def is_draft_node_prevented_to_be_changed_to_node(self):
        request = get_current_request()
        if request:
            return waffle.flag_is_active(request, features.PREVENT_PROJECT_CREATION)
        try:
            flag = waffle.get_waffle_flag_model().objects.get(
                name=features.PREVENT_PROJECT_CREATION
            )
            return flag.everyone
        except waffle.get_waffle_flag_model().DoesNotExist:
            return False

    def register_node(self, schema, auth, draft_registration, parent=None, child_ids=None, provider=None, manual_guid=None):
        """Make a frozen copy of a node.

        :param schema: Schema object
        :param auth: All the auth information including user, API key.
        :param draft registration: Draft registration
        :param parent Node: parent registration of registration to be created
        :param provider RegistrationProvider: provider to submit the registration to
        """
        # NOTE: Admins can register child nodes even if they don't have write access to them, but not if they are group admins
        not_contributor_or_admin_parent = not self.is_contributor(auth.user) and not self.is_admin_parent(
            user=auth.user, include_group_admin=False)
        cannot_edit_or_admin_parent = not self.can_edit(auth=auth) and not self.is_admin_parent(user=auth.user)
        if cannot_edit_or_admin_parent or not_contributor_or_admin_parent:
            raise PermissionsError(
                f'User {auth.user._id} does not have permission to register this node'
            )
        if self.is_collection:
            raise NodeStateError('Folders may not be registered')
        original = self

        # Note: Cloning a node will clone each WikiPage on the node and all the related WikiVersions
        # and point them towards the registration
        if original.is_deleted:
            raise NodeStateError('Cannot register deleted node.')

        registered = original.clone()
        registered.recast('osf.registration')
        registered.custom_citation = ''
        registered.registered_date = timezone.now()
        registered.registered_user = auth.user
        registered.registered_from = original
        registered.provider = provider
        if not registered.registered_meta:
            registered.registered_meta = {}
        registered.registered_meta[schema._id] = draft_registration.registration_metadata

        registered.forked_from = self.forked_from
        registered.creator = self.creator
        registered.node_license = original.license.copy() if original.license else None
        registered.wiki_private_uuids = {}
        # Need to save here in order to set many-to-many fields, set is_public to false to avoid Spam filter/reindexing.
        registered.is_public = False

        if manual_guid:
            if not check_manually_assigned_guid(manual_guid):
                raise ValidationError(f'GUID cannot be manually assigned: guid_str={manual_guid}.')
            from osf.models import Guid
            guid_obj = Guid.objects.create(_id=manual_guid)
            registered._manual_guid = manual_guid
            # Initial save to just to create the PK
            registered.save(manually_assign_guid=True)
            guid_obj.referent = registered
            guid_obj.object_id = registered.pk
            from django.contrib.contenttypes.models import ContentType
            guid_obj.content_type = ContentType.objects.get_for_model(registered)
            guid_obj.save()
            # First save after PK created, must be done right after GUID is updated
            registered.save(first_save_after_guid_assignment=True)
        else:
            registered.save()

        registered.registered_schema.add(schema)

        # Clone each log from the original node for this registration.
        self.clone_logs(registered, is_registration=True)

        registered.access_requests_enabled = False

        if parent:
            node_relation = NodeRelation.objects.get(parent=parent.registered_from, child=original)
            NodeRelation.objects.get_or_create(_order=node_relation._order, parent=parent, child=registered)

        GuidMetadataRecord.objects.copy(from_=original, to_=registered)

        # After register callback
        for addon in original.get_addons():
            _, message = addon.after_register(original, registered, auth.user)
            if message:
                status.push_status_message(message, kind='info', trust=False)

        for node_relation in original.node_relations.filter(child__is_deleted=False):
            node_contained = node_relation.child

            if node_relation.is_node_link:
                NodeRelation.objects.get_or_create(
                    is_node_link=True,
                    parent=registered,
                    child=node_contained
                )
                continue
            else:
                if child_ids and node_contained._id not in child_ids:
                    if node_contained.node_relations.filter(child__is_deleted=False, child__guids___id__in=child_ids,
                                                            is_node_link=False).exists():
                        # We can't skip a node with children that we have to register.
                        raise NodeStateError('The parents of all child nodes being registered must be registered.')
                    continue

                # Register child nodes
                node_contained.register_node(
                    schema=schema,
                    auth=auth,
                    draft_registration=draft_registration,
                    provider=provider,
                    parent=registered,
                    child_ids=child_ids,
                )

        registered.root = None  # Recompute root on save

        from osf.models import DraftNode
        if isinstance(self, DraftNode) and self.is_draft_node_prevented_to_be_changed_to_node():
            # New approach: DraftNode stays as DraftNode
            registered.branched_from_node = False
        elif not self.logs.filter(action=NodeLog.PROJECT_CREATED_FROM_DRAFT_REG).exists():
            registered.branched_from_node = True
        elif self.registrations.count() == 1:
            # First registration on a converted  DratNode is *the* "No-Project registration"
            registered.branched_from_node = False
        else:
            registered.branched_from_node = True
        registered.save()

        # Copying over editable fields as the last step so the root is accurate
        if registered.get_root() == registered:
            # If registration is root, pull editable fields from both draft registration and node,
            # draft registration trumps
            resource = draft_registration
            alternative_resource = self
        else:
            # If registration is a component, pull editable fields from component only, not the draft_registration
            resource = self
            alternative_resource = None

        registered.copy_editable_fields(resource, alternative_resource=alternative_resource)
        registered.copy_registration_responses_into_schema_response(draft_registration)

        if settings.ENABLE_ARCHIVER:
            registered.refresh_from_db()
            project_signals.after_create_registration.send(self, dst=registered, user=auth.user)

        return registered

    def path_above(self, auth):
        parents = self.parents
        return '/' + '/'.join([p.title if p.can_view(auth) else '-- private project --' for p in reversed(parents)])

    # TODO: Deprecate this; it duplicates much of what serialize_project already
    # does
    def serialize(self, auth=None):
        """Dictionary representation of node that is nested within a NodeLog's
        representation.
        """
        # TODO: incomplete implementation
        return {
            'id': str(self._primary_key),
            'category': self.category_display,
            'node_type': self.project_or_component,
            'url': self.url,
            # TODO: Titles shouldn't contain escaped HTML in the first place
            'title': sanitize.unescape_entities(self.title),
            'path': self.path_above(auth),
            'api_url': self.api_url,
            'is_public': self.is_public,
            'is_registration': self.is_registration,
        }

    def has_node_link_to(self, node):
        return self.node_relations.filter(child=node, is_node_link=True).exists()

    def get_primary(self, node):
        return NodeRelation.objects.filter(parent=self, child=node, is_node_link=False).exists()

    # TODO optimize me
    def get_descendants_recursive(self, primary_only=False):
        query = self.nodes_primary if primary_only else self._nodes
        for node in query.all():
            yield node
            if not primary_only:
                primary = self.get_primary(node)
                if primary:
                    yield from node.get_descendants_recursive(primary_only=primary_only)
            else:
                yield from node.get_descendants_recursive(primary_only=primary_only)

    @property
    def nodes_primary(self):
        """For v1 compat."""
        child_pks = NodeRelation.objects.filter(
            parent=self,
            is_node_link=False
        ).values_list('child', flat=True)
        return self._nodes.filter(pk__in=child_pks)

    @property
    def has_pointers_recursive(self):
        """Recursively checks whether the current node or any of its nodes
        contains a pointer.
        """
        if self.linked_nodes.exists():
            return True
        for node in self.nodes_primary:
            if node.has_pointers_recursive:
                return True
        return False

    def add_affiliations(self, user, new):
        # add all of the user's affiliations to the forked or templated node
        for affiliation in user.get_affiliated_institutions():
            new.affiliated_institutions.add(affiliation)

    def fork_node(
            self,
            auth,
            title=None,
            parent=None,
            notification_type=None
    ):
        """Recursively fork a node.

        :param Auth auth: Consolidated authorization
        :param str title: Optional text to prepend to forked title
        :param Node parent: Sets parent, should only be non-null when recursing
        :return: Forked node
        """
        if notification_type is None:
            notification_type = NotificationTypeEnum.NODE_CONTRIBUTOR_ADDED_DEFAULT
        Registration = apps.get_model('osf.Registration')
        PREFIX = 'Fork of '
        user = auth.user

        # Non-contributors can't fork private nodes
        if not (self.is_public or self.has_permission(user, READ)):
            raise PermissionsError(f'{user!r} does not have permission to fork node {self._id!r}')

        when = timezone.now()

        original = self

        if original.is_deleted:
            raise NodeStateError('Cannot fork deleted node.')

        # Note: Cloning a node will clone each WikiPage on the node and all the related WikiVersions
        # and point them towards the fork
        forked = original.clone()
        if isinstance(forked, Registration):
            forked.recast('osf.node')

        forked.custom_storage_usage_limit_private = None
        forked.custom_storage_usage_limit_public = None
        forked.custom_citation = ''
        forked.is_fork = True
        forked.forked_date = when
        forked.forked_from = original
        forked.creator = user
        forked.node_license = original.license.copy() if original.license else None
        forked.wiki_private_uuids = {}

        # Forks default to private status
        forked.is_public = False

        # Need to save here in order to access m2m fields
        forked.save()

        forked.tags.add(*self.all_tags.values_list('pk', flat=True))
        forked.subjects.add(*self.subjects.values_list('pk', flat=True))

        GuidMetadataRecord.objects.copy(from_=original, to_=forked)

        if parent:
            node_relation = NodeRelation.objects.get(parent=parent.forked_from, child=original)
            NodeRelation.objects.get_or_create(_order=node_relation._order, parent=parent, child=forked)

        for node_relation in original.node_relations.filter(child__is_deleted=False):
            node_contained = node_relation.child
            # Fork child nodes
            if not node_relation.is_node_link:
                try:  # Catch the potential PermissionsError above
                    node_contained.fork_node(
                        auth=auth,
                        title='',
                        parent=forked,
                    )
                except PermissionsError:
                    pass  # If this exception is thrown omit the node from the result set
            else:
                # Copy linked nodes
                NodeRelation.objects.get_or_create(
                    is_node_link=True,
                    parent=forked,
                    child=node_contained
                )

        if title is None:
            forked.title = PREFIX + original.title
        elif title == '':
            forked.title = original.title
        else:
            forked.title = title

        if len(forked.title) > 512:
            forked.title = forked.title[:512]

        self.add_affiliations(user, forked)
        forked.add_contributor(
            contributor=user,
            permissions=CREATOR_PERMISSIONS,
            log=False,
            save=False
        )

        forked.root = None  # Recompute root on save

        forked.add_log(
            action=NodeLog.NODE_FORKED,
            params={
                'parent_node': original.parent_id,
                'node': original._primary_key,
                'registration': forked._primary_key,  # TODO: Remove this in favor of 'fork'
                'fork': forked._primary_key,
            },
            auth=auth,
            log_date=when,
            save=False,
        )

        # Clone each log from the original node for this fork.
        self.clone_logs(forked)

        # After fork callback
        for addon in original.get_addons():
            addon.after_fork(original, forked, user)

        forked.save()

        # Need to call this after save for the notifications to be created with the _primary_key
        project_signals.contributor_added.send(
            forked,
            contributor=user,
            auth=auth,
            notification_type=notification_type
        )

        return forked

    def clone_logs(self, node, is_registration=False, page_size=100):
        paginator = Paginator(self.logs.order_by('pk').all(), page_size)
        for page_num in paginator.page_range:
            page = paginator.page(page_num)
            # Instantiate NodeLogs "manually"
            # because BaseModel#clone() is too slow for large projects
            logs_to_create = []
            for log in page:
                instance = NodeLog(
                    _id=bson.ObjectId(),
                    action=log.action,
                    date=log.date,
                    params=log.params,
                    should_hide=log.should_hide,
                    foreign_user=log.foreign_user,
                    # Set foreign keys, not their objects
                    # to speed things up
                    node_id=node.pk,
                    user_id=log.user_id,
                    original_node_id=log.original_node_id
                )
                # after registration creation we clone logs from project to it, including spam logs
                # and if project is public, cloned logs will have was_public = True
                # however registration is private until all approvals, thus we shouldn't run set_privacy
                if is_registration and instance.action in [log.FLAG_SPAM, log.CONFIRM_SPAM]:
                    instance.params['was_public'] = False

                logs_to_create.append(instance)

            NodeLog.objects.bulk_create(logs_to_create)

    def use_as_template(self, auth, changes=None, top_level=True, parent=None):
        """Create a new project, using an existing project as a template.

        :param auth: The user to be assigned as creator
        :param changes: A dictionary of changes, keyed by node id, which
                        override the attributes of the template project or its
                        children.
        :param Bool top_level: indicates existence of parent TODO: deprecate
        :param Node parent: parent template. Should only be passed in during recursion
        :return: The `Node` instance created.
        """
        Registration = apps.get_model('osf.Registration')
        changes = changes or dict()

        # build the dict of attributes to change for the new node
        try:
            attributes = changes[self._id]
            # TODO: explicitly define attributes which may be changed.
        except (AttributeError, KeyError):
            attributes = dict()

        if self.is_deleted:
            raise NodeStateError('Cannot use deleted node as template.')

        # Non-contributors can't template private nodes
        if not (self.is_public or self.has_permission(auth.user, READ)):
            raise PermissionsError(f'{auth.user!r} does not have permission to template node {self._id!r}')

        new = self.clone()
        if isinstance(new, Registration):
            new.recast('osf.node')

        new._is_templated_clone = True  # This attribute may be read in post_save handlers

        # Clear quasi-foreign fields
        new.wiki_private_uuids.clear()
        new.file_guid_to_share_uuids.clear()

        # set attributes which may be overridden by `changes`
        new.is_public = False
        new.description = ''
        new.custom_citation = ''

        # apply `changes`
        for attr, val in attributes.items():
            setattr(new, attr, val)

        # set attributes which may NOT be overridden by `changes`
        new.creator = auth.user
        new.template_node = self
        # Need to save in order to access contributors m2m table
        new.save(suppress_log=True)
        new.add_contributor(contributor=auth.user, permissions=CREATOR_PERMISSIONS, log=False, save=False)
        new.is_fork = False
        new.node_license = self.license.copy() if self.license else None

        self.add_affiliations(auth.user, new)

        # If that title hasn't been changed, apply the default prefix (once)
        if (
                new.title == self.title and top_level and
                language.TEMPLATED_FROM_PREFIX not in new.title
        ):
            new.title = ''.join((language.TEMPLATED_FROM_PREFIX, new.title,))

        if len(new.title) > 512:
            new.title = new.title[:512]

        # Slight hack - created is a read-only field.
        new.created = timezone.now()

        new.save(suppress_log=True)

        # Need to call this after save for the notifications to be created with the _primary_key
        project_signals.contributor_added.send(
            new,
            contributor=auth.user,
            auth=auth,
            notification_type=NotificationTypeEnum.NODE_CONTRIBUTOR_ADDED_ACCESS_REQUEST
        )

        # Log the creation
        new.add_log(
            NodeLog.CREATED_FROM,
            params={
                'node': new._primary_key,
                'template_node': {
                    'id': self._primary_key,
                    'url': self.url,
                    'title': self.title,
                },
            },
            auth=auth,
            log_date=new.created,
            save=False,
        )
        new.save()

        if parent:
            node_relation = NodeRelation.objects.get(parent=parent.template_node, child=self)
            NodeRelation.objects.get_or_create(_order=node_relation._order, parent=parent, child=new)

        # deal with the children of the node, if any
        for node_relation in self.node_relations.select_related('child').filter(child__is_deleted=False):
            node_contained = node_relation.child
            # template child nodes
            if not node_relation.is_node_link:
                try:  # Catch the potential PermissionsError above
                    node_contained.use_as_template(auth, changes, top_level=False, parent=new)
                except PermissionsError:
                    pass

        new.root = None
        new.save()  # Recompute root on save()
        return new

    def next_descendants(self, auth, condition=lambda auth, node: True):
        """
        Recursively find the first set of descendents under a given node that meet a given condition

        returns a list of [(node, [children]), ...]
        """
        ret = []
        for node in self._nodes.order_by('created').all():
            if condition(auth, node):
                # base case
                ret.append((node, []))
            else:
                ret.append((node, node.next_descendants(auth, condition)))
        ret = [item for item in ret if item[1] or condition(auth, item[0])]  # prune empty branches
        return ret

    def node_and_primary_descendants(self):
        """Return an iterator for a node and all of its primary (non-pointer) descendants.

        :param node Node: target Node
        """
        return itertools.chain([self], self.get_descendants_recursive(primary_only=True))

    def get_active_contributors_recursive(self, unique_users=False, *args, **kwargs):
        """Yield (admin, node) tuples for this node and
        descendant nodes. Excludes contributors on node links and inactive users.

        :param bool unique_users: If True, a given admin will only be yielded once
            during iteration.
        """
        visited_user_ids = set()
        for node in self.node_and_primary_descendants(*args, **kwargs):
            for contrib in node.active_contributors(*args, **kwargs):
                if unique_users:
                    if contrib._id not in visited_user_ids:
                        visited_user_ids.add(contrib._id)
                        yield (contrib, node)
                else:
                    yield (contrib, node)

    def get_admin_contributors_recursive(self, unique_users=False, *args, **kwargs):
        """Yield (admin, node) tuples for this node and
        descendant nodes. Excludes contributors on node links and inactive users.
        Excludes group members.

        :param bool unique_users: If True, a given admin will only be yielded once
            during iteration.
        """
        visited_user_ids = set()
        for node in self.node_and_primary_descendants(*args, **kwargs):
            for contrib in node.contributors.all():
                if node.has_permission(contrib, ADMIN) and contrib.is_active:
                    if unique_users:
                        if contrib._id not in visited_user_ids:
                            visited_user_ids.add(contrib._id)
                            yield (contrib, node)
                    else:
                        yield (contrib, node)

    def set_access_requests_enabled(self, access_requests_enabled, auth, save=False):
        user = auth.user
        if not self.has_permission(user, ADMIN):
            raise PermissionsError('Only admins can modify access requests enabled')
        self.access_requests_enabled = access_requests_enabled
        if self.access_requests_enabled:
            self.add_log(
                NodeLog.NODE_ACCESS_REQUESTS_ENABLED,
                {
                    'project': self.parent_id,
                    'node': self._id,
                    'user': user._id,
                },
                auth=auth
            )
        else:
            self.add_log(
                NodeLog.NODE_ACCESS_REQUESTS_DISABLED,
                {
                    'project': self.parent_id,
                    'node': self._id,
                    'user': user._id,
                },
                auth=auth
            )
        if save:
            self.save()

    def save(self, *args, **kwargs):

        from .registrations import Registration

        if isinstance(self, Registration):
            manually_assign_guid = kwargs.pop('manually_assign_guid', False)
            first_save_after_guid_assignment = kwargs.pop('first_save_after_guid_assignment', False)
            if manually_assign_guid and first_save_after_guid_assignment:
                raise ValueError('manually_assign_guid and first_save_after_guid_assignment are mutually exclusive')
            first_save = not bool(self.pk) or first_save_after_guid_assignment
            if manually_assign_guid and first_save:
                return super().save(*args, **kwargs)
        else:
            first_save = not bool(self.pk)

        if 'suppress_log' in kwargs.keys():
            self._suppress_log = kwargs['suppress_log']
            del kwargs['suppress_log']
        else:
            self._suppress_log = False
        saved_fields = self.get_dirty_fields(check_relationship=True) or []
        ret = super().save(*args, **kwargs)
        if saved_fields:
            self.on_update(first_save, saved_fields)

        if 'node_license' in saved_fields:
            children = list(self.descendants.filter(node_license=None, is_public=True, is_deleted=False))
            while len(children):
                batch = children[:99]
                self.bulk_update_search(batch)
                children = children[99:]

        if first_save:
            self.update_group_permissions()
            if not isinstance(self, Registration):
                Contributor.objects.get_or_create(
                    user=self.creator,
                    node=self,
                    visible=True,
                )
                self.add_permission(self.creator, ADMIN)
        return ret

    def update_or_enqueue_on_node_updated(self, user_id, first_save, saved_fields):
        """
        If an earlier version of the on_node_updated task exists in the queue, update it
        with the appropriate saved_fields. Otherwise, enqueue on_node_updated.

        This ensures that on_node_updated is only queued once for a given node.
        """
        # All arguments passed as kwargs so that we can check signature.kwargs and update as necessary
        task = get_task_from_queue('website.project.tasks.on_node_updated',
                                   predicate=lambda task: task.kwargs['node_id'] == self._id)
        if task:
            # Ensure saved_fields is JSON-serializable by coercing it to a list
            task.kwargs['saved_fields'] = list(set(task.kwargs['saved_fields']).union(saved_fields))
        else:
            enqueue_task(node_tasks.on_node_updated.s(node_id=self._id, user_id=user_id, first_save=first_save,
                                                      saved_fields=saved_fields))

    def update_or_enqueue_on_resource_updated(self, user_id, first_save, saved_fields):
        # Needed for ContributorMixin
        return self.update_or_enqueue_on_node_updated(user_id, first_save, saved_fields)

    def on_update(self, first_save, saved_fields):
        User = apps.get_model('osf.OSFUser')
        request, user_id = get_request_and_user_id()
        request_headers = string_type_request_headers(request)
        self.update_or_enqueue_on_node_updated(user_id, first_save, saved_fields)

        user = User.load(user_id)
        if user:
            # Specifically call the super class save method to avoid recursion into model save method.
            super().save()
            self.check_spam(user, saved_fields, request_headers)

    def resolve(self):
        """For compat with v1 Pointers."""
        return self

    def set_title(self, title, auth, save=False):
        """Set the title of this Node and log it.

        :param str title: The new title.
        :param auth: All the auth information including user, API key.
        """
        # Called so validation does not have to wait until save.
        validate_title(title)

        original_title = self.title
        new_title = sanitize.strip_html(title)
        # Title hasn't changed after sanitization, bail out
        if original_title == new_title:
            return False
        self.title = new_title
        self.add_log(
            action=NodeLog.EDITED_TITLE,
            params={
                'parent_node': self.parent_id,
                'node': self._primary_key,
                'title_new': self.title,
                'title_original': original_title,
            },
            auth=auth,
            save=False,
        )
        if save:
            self.save()
        return None

    def set_description(self, description, auth, save=False):
        """Set the description and log the event.

        :param str description: The new description
        :param auth: All the auth information including user, API key.
        :param bool save: Save self after updating.
        """
        original = self.description
        new_description = sanitize.strip_html(description)
        if original == new_description:
            return False
        self.description = new_description
        self.add_log(
            action=NodeLog.EDITED_DESCRIPTION,
            params={
                'parent_node': self.parent_id,
                'node': self._primary_key,
                'description_new': self.description,
                'description_original': original
            },
            auth=auth,
            save=False,
        )
        if save:
            self.save()
        return None

    def set_category(self, category, auth, save=False):
        """Set the category and log the event.

        :param str category: The new category
        :param auth: All the auth information including user, API key.
        :param bool save: Save self after updating.
        """
        original = self.category
        new_category = category
        if original == new_category:
            return False
        self.category = new_category
        self.add_log(
            action=NodeLog.CATEGORY_UPDATED,
            params={
                'parent_node': self.parent_id,
                'node': self._primary_key,
                'category_new': self.category,
                'category_original': original
            },
            auth=auth,
            save=False,
        )
        if save:
            self.save()
        return None

    def set_article_doi(self, article_doi, auth, save=False):
        """Set the article_doi and log the event.

        :param str article_doi: The new article doi
        :param auth: All the auth information including user, API key.
        :param bool save: Save self after updating.
        """
        original = self.article_doi
        new_doi = article_doi
        if original == new_doi:
            return False
        self.article_doi = new_doi
        self.add_log(
            action=NodeLog.ARTICLE_DOI_UPDATED,
            params={
                'parent_node': self.parent_id,
                'node': self._primary_key,
                'article_doi_new': self.article_doi,
                'article_doi_original': original
            },
            auth=auth,
            save=False,
        )
        if save:
            self.save()
        return None

    def update(self, fields, auth=None, save=True):
        """Update the node with the given fields.

        :param dict fields: Dictionary of field_name:value pairs.
        :param Auth auth: Auth object for the user making the update.
        :param bool save: Whether to save after updating the object.
        """
        if not fields:  # Bail out early if there are no fields to update
            return False
        values = {}
        for key, value in fields.items():
            if key not in self.WRITABLE_WHITELIST:
                if self.is_registration:
                    raise NodeUpdateError(reason='Registered content cannot be updated', key=key)
                else:
                    continue
            # Title, description, and category have special methods for logging purposes
            if key == 'title':
                # not all nodes have this attribute but it's possible to update their title (e.g. Registration)
                if not hasattr(self, 'is_bookmark_collection'):
                    self.set_title(title=value, auth=auth, save=False)
                    continue
                if not self.is_bookmark_collection:
                    self.set_title(title=value, auth=auth, save=False)
                else:
                    raise NodeUpdateError(reason='Bookmark collections cannot be renamed.', key=key)
            elif key == 'description':
                self.set_description(description=value, auth=auth, save=False)
            elif key == 'category':
                self.set_category(category=value, auth=auth, save=False)
            elif key == 'is_public':
                self.set_privacy(
                    Node.PUBLIC if value else Node.PRIVATE,
                    auth=auth,
                    log=True,
                    save=False
                )
            elif key == 'node_license':
                self.set_node_license(
                    {
                        'id': value.get('id'),
                        'year': value.get('year'),
                        'copyrightHolders': value.get('copyrightHolders') or value.get('copyright_holders', [])
                    },
                    auth,
                    save=save
                )
            elif key == 'article_doi' and self.type == 'osf.registration':
                self.set_article_doi(article_doi=value, auth=auth, save=False)
            else:
                with warnings.catch_warnings():
                    try:
                        # This is in place because historically projects and components
                        # live on different ElasticSearch indexes, and at the time of Node.save
                        # there is no reliable way to check what the old Node.category
                        # value was. When the category changes it is possible to have duplicate/dead
                        # search entries, so always delete the ES doc on category change
                        # TODO: consolidate Node indexes into a single index, refactor search
                        if key == 'category':
                            self.delete_search_entry()
                        ###############
                        old_value = getattr(self, key)
                        if old_value != value:
                            values[key] = {
                                'old': old_value,
                                'new': value,
                            }
                            setattr(self, key, value)
                    except AttributeError:
                        raise NodeUpdateError(reason=f"Invalid value for attribute '{key}'", key=key)
                    except warnings.Warning:
                        raise NodeUpdateError(reason=f"Attribute '{key}' doesn't exist on the Node class", key=key)
        if save:
            updated = self.get_dirty_fields()
            self.save()
        else:
            updated = []
        for key in values:
            values[key]['new'] = getattr(self, key)
        if values:
            self.add_log(
                NodeLog.UPDATED_FIELDS,
                params={
                    'node': self._id,
                    'updated_fields': {
                        key: {
                            'old': values[key]['old'],
                            'new': values[key]['new']
                        }
                        for key in values
                    }
                },
                auth=auth)
        return updated

    def add_remove_node_log(self, auth, date):
        node_to_log = self.parent_node if self.parent_node else self
        log_action = NodeLog.NODE_REMOVED if self.parent_node else NodeLog.PROJECT_DELETED
        node_to_log.add_log(
            log_action,
            params={
                'project': self._primary_key,
            },
            auth=auth,
            log_date=date,
            save=True,
        )

    def remove_node(self, auth, date=None):
        """Marks a node plus every node in its hierarchy as deleted

        TODO: Call a hook on addons
        Adds a log to the parent node if applicable

        :param auth: an instance of :class:`Auth`.
        :param date: Date node was removed
        :param datetime date: `datetime.datetime` or `None`
        """
        # TODO: rename "date" param - it's shadowing a global
        hierarchy = Node.objects.get_children(self, active=True, include_root=True).filter(is_deleted=False)
        if (not auth or isinstance(auth.user, AnonymousUser)) or (
                len(hierarchy) != (Node.objects.get_nodes_for_user(auth.user, ADMIN_NODE, hierarchy)).count()):
            raise PermissionsError(
                f'{auth.user!r} does not have permission to modify this '
                f'{self.category or "node"}, or a component in its hierarchy.'
            )

        # After delete callback
        remove_addons(auth, hierarchy)

        Comment = apps.get_model('osf.Comment')
        Comment.objects.filter(node__id__in=hierarchy).update(root_target=None)

        log_date = date or timezone.now()
        for node in hierarchy:
            # Add log to parents
            node.is_deleted = True
            node.deleted_date = log_date
            node.deleted = log_date
            node.add_remove_node_log(auth=auth, date=log_date)
            project_signals.node_deleted.send(node)
            node._remove_from_associated_collections(auth)

        Node.objects.bulk_update(hierarchy, fields=['is_deleted', 'deleted_date', 'deleted'])

        if len(hierarchy.filter(is_public=True)):
            AbstractNode.bulk_update_search(hierarchy.filter(is_public=True))

        return True

    def add_addon(self, name, auth, log=True):
        ret = super().add_addon(name, auth)
        if ret and log:
            self.add_log(
                action=NodeLog.ADDON_ADDED,
                params={
                    'project': self.parent_id,
                    'node': self._id,
                    'addon': ret.__class__._meta.app_config.full_name,
                },
                auth=auth,
                save=False,
            )
            self.save()  # TODO Required?
        return ret

    def delete_addon(self, addon_name, auth, _force=False):
        """Delete an add-on from the node.

        :param str addon_name: Name of add-on
        :param Auth auth: Consolidated authorization object
        :param bool _force: For migration testing ONLY. Do not set to True
            in the application, or else projects will be allowed to delete
            mandatory add-ons!
        :return bool: Add-on was deleted
        """
        ret = super().delete_addon(addon_name, auth, _force)
        if ret:
            config = settings.ADDONS_AVAILABLE_DICT[addon_name]
            self.add_log(
                action=NodeLog.ADDON_REMOVED,
                params={
                    'project': self.parent_id,
                    'node': self._primary_key,
                    'addon': config.full_name,
                },
                auth=auth,
                save=False,
            )
            self.save()
            # TODO: save here or outside the conditional? @mambocab
        return ret

    def has_addon_on_children(self, addon):
        """Checks if a given node has a specific addon on child nodes
            that are not registrations or deleted
        """
        if self.has_addon(addon):
            return True

        # TODO: Optimize me into one query
        for node_relation in self.node_relations.filter(is_node_link=False, child__is_deleted=False).select_related(
                'child'):
            node = node_relation.child
            if node.has_addon_on_children(addon):
                return True
        return False

    def is_derived_from(self, other, attr):
        derived_from = getattr(self, attr)
        while True:
            if derived_from is None:
                return False
            if derived_from == other:
                return True
            derived_from = getattr(derived_from, attr)

    def is_fork_of(self, other):
        return self.is_derived_from(other, 'forked_from')

    def is_registration_of(self, other):
        return self.is_derived_from(other, 'registered_from')

    def get_verified_links(self):
        return gv_translations.get_verified_links(self._id)

    def serialize_waterbutler_credentials(self, provider_name):
        return self.get_addon(provider_name).serialize_waterbutler_credentials()

    def serialize_waterbutler_settings(self, provider_name):
        return self.get_addon(provider_name).serialize_waterbutler_settings()

    def create_waterbutler_log(self, auth, action, payload):
        try:
            metadata = payload['metadata']
            node_addon = self.get_addon(payload['provider'], auth=auth)
        except KeyError:
            raise HTTPError(http_status.HTTP_400_BAD_REQUEST)

        if node_addon is None:
            raise HTTPError(http_status.HTTP_400_BAD_REQUEST)

        metadata['path'] = metadata['path'].lstrip('/')

        return node_addon.create_waterbutler_log(auth, action, metadata)

    def can_view_files(self, auth=None):
        return self.can_view(auth)

    @property
    def file_read_scope(self):
        return oauth_scopes.CoreScopes.NODE_FILE_READ

    @property
    def file_write_scope(self):
        return oauth_scopes.CoreScopes.NODE_FILE_WRITE

    def get_doi_client(self):
        try:
            return DataCiteClient(self)
        except ImproperlyConfigured:
            pass

    def request_identifier_update(self, category, create=False):
        if self.get_identifier_value(category) or not create:
            return super().request_identifier_update(category)

        if not self.is_public or self.deleted or not self.should_request_identifiers:
            return None

        identifiers = self.request_identifier(category)
        if identifiers:
            self.set_identifier_value(category, identifiers[category])
        return identifiers

    def update_custom_citation(self, custom_citation, auth):
        if not self.has_permission(auth.user, ADMIN):
            raise PermissionsError('Only admins can update a custom citation')

        if (custom_citation == self.custom_citation) or not (custom_citation or self.custom_citation):
            return
        elif custom_citation == '':
            log_action = NodeLog.CUSTOM_CITATION_REMOVED
        elif self.custom_citation:
            log_action = NodeLog.CUSTOM_CITATION_EDITED
        else:
            log_action = NodeLog.CUSTOM_CITATION_ADDED

        self.custom_citation = custom_citation
        self.add_log(
            log_action,
            params={
                'node': self._primary_key,
            },
            auth=auth,
            log_date=timezone.now(),
        )
        self.save()

    @property
    def storage_usage(self):
        key = cache_settings.STORAGE_USAGE_KEY.format(target_id=self._id)

        storage_usage_total = storage_usage_cache.get(key)
        if storage_usage_total is not None:
            return storage_usage_total
        else:
            update_storage_usage(self)  # sets cache
            return storage_usage_cache.get(key)

    # Overrides ContributorMixin
    # TODO: Deprecate this when we emberize contributors management for nodes
    def add_contributor(self, *args, **kwargs):
        contributor = super().add_contributor(*args, **kwargs)
        if contributor and not contributor.is_registered:
            self._add_related_source_tags(contributor)

        return contributor

    # Overrides ContributorMixin
    def _add_related_source_tags(self, contributor):
        osf_provider_tag, created = Tag.all_tags.get_or_create(name=OsfSourceTags.Osf.value, system=True)
        source_tag = self.all_tags.filter(
            system=True,
            name__in=[
                CampaignSourceTags.OsfRegisteredReports.value,
                CampaignSourceTags.Osf4m.value
            ]
        ).first() or osf_provider_tag
        contributor.add_system_tag(source_tag)

    def _remove_from_associated_collections(self, auth=None, force=False):
        for submission in self.guids.first().collectionsubmission_set.all():
            associated_collection = submission.collection
            if associated_collection.is_bookmark_collection and not self.deleted:
                if self.contributors.filter(pk=associated_collection.creator.id).exists():
                    continue

            user = getattr(auth, 'user', None)

            if submission.state == CollectionSubmissionStates.ACCEPTED and not force:
                submission.remove(
                    user=user,
                    comment='Removed from collection due to implicit removal due to privacy changes.',
                    removed_due_to_privacy=True
                )
            elif submission.state == CollectionSubmissionStates.PENDING and user and not force:
                submission.cancel(
                    user=user,
                    comment='Request to review this submission was canceled due to privacy changes.',
                )
            elif force and submission.state == CollectionSubmissionStates.ACCEPTED:
                submission.remove(
                    comment='Removed from collection via system command.',  # typically spam
                    force=True
                )
            elif force and submission.state == CollectionSubmissionStates.PENDING:
                submission.cancel(
                    comment='Rejected from collection via system command.',  # typically spam
                    force=True
                )

    def _get_addons_from_gv_without_caching(self, gv_pk, requesting_user_id, auth=None):
        requesting_user = OSFUser.load(requesting_user_id)
        services = gv_translations.get_external_services(requesting_user)
        for service in services:
            if service.short_name == gv_pk:
                break
        else:
            return []

        return self._get_addons_from_gv(requesting_user_id, service.type, auth=auth)

    def _get_addon_from_gv(self, gv_pk, requesting_user_id, auth=None, cached=True):
        request = get_current_request()
        # This is to avoid making multiple requests to GV
        # within the lifespan of one request on the OSF side
        if cached:
            try:
                gv_addons = request.gv_addons
            except AttributeError:
                gv_addons = request.gv_addons = self._get_addons_from_gv_without_caching(gv_pk, requesting_user_id, auth=auth)
        else:
            gv_addons = self._get_addons_from_gv_without_caching(gv_pk, requesting_user_id, auth=auth)

        for item in gv_addons:
            if item.short_name == gv_pk:
                return item

    def _get_addons_from_gv(self, requesting_user_id, service_type=None, auth=None):
        requesting_user = OSFUser.load(requesting_user_id)
        all_node_addon_data = gv_requests.iterate_addons_for_resource(
            requested_resource=self,
            requesting_user=requesting_user,
            addon_type=service_type,
            auth=auth
        )
        return [
            gv_translations.make_ephemeral_node_settings(
                gv_addon_data=addon_data,
                requested_resource=self,
                requesting_user=requesting_user,
            )
            for addon_data in all_node_addon_data
        ]


class NodeUserObjectPermission(UserObjectPermissionBase):
    """
    Direct Foreign Key Table for guardian - User models - we typically add object
    perms directly to Django groups instead of users, so this will be used infrequently
    """
    content_object = models.ForeignKey(AbstractNode, on_delete=models.CASCADE)


class NodeGroupObjectPermission(GroupObjectPermissionBase):
    """
    Direct Foreign Key Table for guardian - Group models. Makes permission checks faster.

    This table gives a Django group a particular permission to an AbstractNode.
    For example, every time a node is created, an admin, write, and read Django group
    are created for the node. The "write" group has write/read perms to the node.

    Those links are stored here:  content_object_id (node_id), group_id, permission_id
    """
    content_object = models.ForeignKey(AbstractNode, on_delete=models.CASCADE)


class Node(AbstractNode):
    """
    Concrete Node class: Instance of AbstractNode(TypedModel). All things that inherit
    from AbstractNode will appear in the same table and will be differentiated by the `type` column.

    FYI: Behaviors common between Registration and Node should be on the parent class.
    """

    @property
    def api_v2_url(self):
        return reverse('nodes:node-detail', kwargs={'node_id': self._id, 'version': 'v2'})

    @property
    def is_bookmark_collection(self):
        """For v1 compat"""
        return False


def remove_addons(auth, resource_object_list):
    for config in AbstractNode.ADDONS_AVAILABLE:
        try:
            settings_model = config.node_settings
        except LookupError:
            settings_model = None

        if settings_model:
            addon_list = settings_model.objects.filter(owner__in=resource_object_list, is_deleted=False)
            for addon in addon_list:
                addon.after_delete(auth.user)


@receiver(post_save, sender=Node)
def add_project_created_log(sender, instance, created, **kwargs):
    if created and instance.is_original and not instance._suppress_log:
        # Define log fields for non-component project
        log_action = NodeLog.PROJECT_CREATED
        log_params = {
            'node': instance._id,
        }
        if getattr(instance, 'parent_node', None):
            log_params.update({'parent_node': instance.parent_node._id})

        # Add log with appropriate fields
        instance.add_log(
            log_action,
            params=log_params,
            auth=Auth(user=instance.creator),
            log_date=instance.created,
            save=True,
        )


@receiver(post_save, sender=Node)
def send_osf_signal(sender, instance, created, **kwargs):
    if created and instance.is_original and not instance._suppress_log:
        project_signals.project_created.send(instance)


@receiver(post_save, sender=Node)
@receiver(post_save, sender='osf.DraftNode')
def add_default_node_addons(sender, instance, created, **kwargs):
    if (created or instance._is_templated_clone) and instance.is_original and not instance._suppress_log:
        for addon in settings.ADDONS_AVAILABLE:
            if 'node' in addon.added_default:
                instance.add_addon(addon.short_name, auth=None, log=False)


@receiver(post_save, sender=Node)
@receiver(post_save, sender='osf.Registration')
@receiver(post_save, sender='osf.DraftNode')
def set_parent_and_root(sender, instance, created, *args, **kwargs):
    if getattr(instance, '_parent', None):
        NodeRelation.objects.get_or_create(
            parent=instance._parent,
            child=instance,
            is_node_link=False
        )
        # remove cached copy of parent_node
        try:
            del instance.__dict__['parent_node']
        except KeyError:
            pass
    if not instance.root:
        instance.root = instance.get_root()
        instance.save()
