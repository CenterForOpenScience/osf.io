import re
from functools import cached_property

from addons.wiki.tests.factories import WikiFactory, WikiVersionFactory
from api_tests.utils import create_test_file, create_test_preprint_file
from osf.models import NodeRelation, RegistrationSchema
from osf.utils import permissions
from osf_tests import factories

# Query strings for views that reject the default API version before reaching their object.
VERSION_QUERY = {
    'NodeLinksList': '2.0',
    'NodeLinksDetail': '2.0',
    'RegistrationNodeLinksList': '2.0',
    'RegistrationNodeLinksDetail': '2.0',
}



def _resource(type_, id_=None, attributes=None, **extra):
    return {'type': type_, **({'id': id_} if id_ else {}), 'attributes': attributes or {}, **extra}


def _related(**relationships):
    return {name: {'data': {'type': type_, 'id': id_}} for name, (type_, id_) in relationships.items()}


BODIES = {
    ('SchemaResponseList', 'post'): lambda w: _resource('schema-responses', relationships=_related(registration=('registrations', w.registration._id))),
    ('CollectionSubmissionActionList', 'post'): lambda w: _resource('collection-submission-actions', attributes={'trigger': 'accept'}, relationships=_related(target=('collection-submissions', w.collection_submission._id))),
    ('PreprintVersionsList', 'post'): lambda w: _resource('preprints', attributes={'subjects': [[w.subject._id]]}),
    ('PreprintRequestListCreate', 'post'): lambda w: _resource('preprint-requests', attributes={'request_type': 'withdrawal'}),
    ('RegistrationActionList', 'post'): lambda w: _resource('schema-response-actions', attributes={'trigger': 'submit'}, relationships=_related(target=('registrations', w.registration._id))),
    ('PreprintRequestActionCreate', 'post'): lambda w: _resource('preprint-request-actions', attributes={'trigger': 'accept'}, relationships=_related(target=('preprint-requests', w.preprint_request._id))),
    ('NodeRequestActionCreate', 'post'): lambda w: _resource('node-request-actions', attributes={'trigger': 'accept'}, relationships=_related(target=('node-requests', w.node_request._id))),
    ('PreprintActionList', 'post'): lambda w: _resource('actions', attributes={'trigger': 'submit'}, relationships=_related(target=('preprints', w.preprint._id))),
    ('ReviewActionListCreate', 'post'): lambda w: _resource('actions', attributes={'trigger': 'submit'}, relationships=_related(target=('preprints', w.preprint._id))),
    ('ApplicationList', 'post'): lambda w: _resource('applications', attributes={'name': 'app', 'home_url': 'https://osf.io', 'callback_url': 'https://osf.io'}),
    ('ApplicationReset', 'post'): lambda w: _resource('applications', w.application.client_id, attributes={'name': 'app', 'home_url': 'https://osf.io', 'callback_url': 'https://osf.io'}),
    ('TokenList', 'post'): lambda w: _resource('tokens', attributes={'name': 'token', 'scopes': 'osf.full_read'}),
    ('NodeForksList', 'post'): lambda w: _resource('nodes'),
    ('RegistrationForksList', 'post'): lambda w: _resource('nodes'),
    ('NodeChildrenList', 'post'): lambda w: _resource('nodes', attributes={'title': 'child', 'category': 'project'}),
    ('SparseNodeChildrenList', 'post'): lambda w: _resource('sparse-nodes', attributes={'title': 'child', 'category': 'project'}),
    ('NodeRegistrationsList', 'post'): lambda w: _resource('registrations', attributes={'draft_registration': w.draft._id}),
    ('RegistrationRegistrationsList', 'post'): lambda w: _resource('registrations', attributes={'draft_registration': w.draft._id}),
    ('NodeWikiList', 'post'): lambda w: _resource('wikis', attributes={'name': 'page'}),
    ('RegistrationWikiList', 'post'): lambda w: _resource('wikis', attributes={'name': 'page'}),
    ('WikiVersions', 'post'): lambda w: _resource('wiki-versions'),
    ('CommentReportsList', 'post'): lambda w: _resource('comment_reports', attributes={'category': 'spam', 'message': 'spam'}),
    ('DraftRegistrationList', 'post'): lambda w: _resource('draft_registrations', attributes={'acceptable_use_confirmed': True}, relationships=_related(registration_schema=('registration-schemas', w.schema._id), branched_from=('nodes', w.node._id))),
    ('NodeDraftRegistrationsList', 'post'): lambda w: _resource('draft_registrations', attributes={'acceptable_use_confirmed': True}, relationships=_related(registration_schema=('registration-schemas', w.schema._id))),
    ('CollectionList', 'post'): lambda w: _resource('collections', attributes={'title': 'collection'}),
    ('LegacyCollectionSubmissionList', 'post'): lambda w: _resource('collected-metadata', attributes={'guid': w.node._id}),
    ('CollectionProviderSubmissionList', 'post'): lambda w: _resource('collected-metadata', attributes={'guid': w.node._id}),
    ('CollectionSubmissionList', 'post'): lambda w: _resource('collection-submissions', attributes={'guid': w.node._id}),
    ('RegistrationProviderSubmissionList', 'post'): lambda w: _resource('collection-submissions', attributes={'guid': w.node._id}),
    ('UserDetail', 'put'): lambda w: _resource('users', w.other_user._id),
    ('UserDetail', 'patch'): lambda w: _resource('users', w.other_user._id),
    ('CollectionList', 'put'): lambda w: [_resource('collections', w.collection._id)],
    ('CollectionList', 'patch'): lambda w: [_resource('collections', w.collection._id)],
    ('CollectionList', 'delete'): lambda w: [_resource('collections', w.collection._id)],
    ('NodeLinksList', 'delete'): lambda w: [_resource('node_links', w.node_link._id)],
    ('NodeContributorsList', 'delete'): lambda w: [_resource('contributors', f'{w.node._id}-{w.user._id}')],
    ('PreprintContributorsList', 'delete'): lambda w: [_resource('contributors', f'{w.preprint._id}-{w.user._id}')],
    ('PreprintBibliographicContributorsList', 'delete'): lambda w: [_resource('contributors', f'{w.preprint._id}-{w.user._id}')],
    ('DraftContributorsList', 'delete'): lambda w: [_resource('contributors', f'{w.draft._id}-{w.user._id}')],
    ('DraftBibliographicContributorsList', 'delete'): lambda w: [_resource('contributors', f'{w.draft._id}-{w.user._id}')],
    ('NodeReorderComponents', 'put'): lambda w: [_resource('nodes', w.node._id)],
    ('NodeReorderComponents', 'patch'): lambda w: [_resource('nodes', w.node._id)],
    ('NodeLinksList', 'post'): lambda w: _resource('node_links', relationships=_related(nodes=('nodes', w.linked_node._id))),
    ('NodeCommentsList', 'post'): lambda w: _resource('comments', attributes={'content': 'comment'}, relationships=_related(target=('nodes', w.node._id))),
    ('RegistrationCommentsList', 'post'): lambda w: _resource('comments', attributes={'content': 'comment'}, relationships=_related(target=('registrations', w.registration._id))),
    ('CollectionLinkedNodesRelationship', 'post'): lambda w: [{'type': 'linked_nodes', 'id': w.linked_node._id}],
    ('NodeLinkedNodesRelationship', 'post'): lambda w: [{'type': 'linked_nodes', 'id': w.linked_node._id}],
    ('InstitutionNodesRelationship', 'post'): lambda w: [{'type': 'nodes', 'id': w.linked_node._id}],
    ('CollectionLinkedPreprintsRelationship', 'post'): lambda w: [{'type': 'linked_preprints', 'id': w.preprint._id}],
    ('CollectionLinkedRegistrationsRelationship', 'post'): lambda w: [{'type': 'linked_registrations', 'id': w.registration._id}],
    ('NodeLinkedRegistrationsRelationship', 'post'): lambda w: [{'type': 'linked_registrations', 'id': w.registration._id}],
    ('InstitutionRegistrationsRelationship', 'post'): lambda w: [{'type': 'registrations', 'id': w.registration._id}],
    ('NodeInstitutionsRelationship', 'post'): lambda w: [{'type': 'institutions', 'id': w.institution._id}],
    ('DraftInstitutionsRelationship', 'post'): lambda w: [{'type': 'institutions', 'id': w.institution._id}],
    ('RegistrationInstitutionsRelationship', 'post'): lambda w: [{'type': 'institutions', 'id': w.institution._id}],
}


class World:

    @cached_property
    def user(self):
        user = factories.AuthUserFactory()
        user.add_or_update_affiliated_institution(self.institution)
        return user

    @cached_property
    def other_user(self):
        return factories.AuthUserFactory()

    @cached_property
    def institution(self):
        return factories.InstitutionFactory()

    @cached_property
    def node(self):
        return factories.ProjectFactory(creator=self.user, is_public=True)

    @cached_property
    def linked_node(self):
        return factories.ProjectFactory(creator=self.user, is_public=True)

    @cached_property
    def node_link(self):
        self.node.add_node_link(self.linked_node, auth=self.auth, save=True)
        return NodeRelation.objects.get(parent=self.node, child=self.linked_node)

    @cached_property
    def application(self):
        return factories.ApiOAuth2ApplicationFactory(owner=self.user)

    @cached_property
    def schema(self):
        return RegistrationSchema.objects.get_latest_version('Open-Ended Registration')

    @cached_property
    def subject(self):
        return factories.SubjectFactory(provider=self.preprint_provider)

    @cached_property
    def node_request(self):
        return factories.NodeRequestFactory(creator=self.other_user, target=self.node, request_type='access')

    @cached_property
    def preprint_request(self):
        return factories.PreprintRequestFactory(creator=self.other_user, target=self.preprint, request_type='withdrawal')

    @cached_property
    def auth(self):
        from framework.auth.core import Auth
        return Auth(self.user)

    @cached_property
    def registration(self):
        return factories.RegistrationFactory(project=self.node, creator=self.user, is_public=True)

    @cached_property
    def registration_link(self):
        linked = factories.RegistrationFactory(creator=self.user, is_public=True)
        return NodeRelation.objects.create(parent=self.registration, child=linked, is_node_link=True)

    @cached_property
    def draft(self):
        return factories.DraftRegistrationFactory(initiator=self.user, branched_from=self.node)

    @cached_property
    def draft_without_node(self):
        return factories.DraftRegistrationFactory(initiator=self.user)

    @cached_property
    def preprint_provider(self):
        provider = factories.PreprintProviderFactory(reviews_workflow='pre-moderation')
        provider.add_to_group(self.user, permissions.ADMIN)
        return provider

    @cached_property
    def preprint(self):
        return factories.PreprintFactory(creator=self.user, provider=self.preprint_provider)

    @cached_property
    def collection_provider(self):
        provider = factories.CollectionProviderFactory()
        provider.add_to_group(self.user, permissions.ADMIN)
        return provider

    @cached_property
    def registration_provider(self):
        provider = factories.RegistrationProviderFactory()
        provider.add_to_group(self.user, permissions.ADMIN)
        return provider

    @cached_property
    def primary_collection_of_registration_provider(self):
        return factories.CollectionFactory(creator=self.user, is_public=True, provider=self.registration_provider)

    @cached_property
    def collection(self):
        return factories.CollectionFactory(creator=self.user, is_public=True, provider=self.collection_provider)

    @cached_property
    def collection_submission(self):
        return self.collection.collect_object(self.node, self.user)

    @cached_property
    def node_file(self):
        return create_test_file(self.node, self.user)

    @cached_property
    def registration_file(self):
        return create_test_file(self.registration, self.user)

    @cached_property
    def draft_node_file(self):
        return create_test_file(self.draft_without_node.branched_from, self.user)

    @cached_property
    def preprint_file(self):
        return create_test_preprint_file(self.preprint, self.user, filename='second_file')

    @cached_property
    def wiki(self):
        wiki = WikiFactory(node=self.node, user=self.user)
        WikiVersionFactory(wiki_page=wiki, user=self.user)
        return wiki

    @cached_property
    def comment(self):
        comment = factories.CommentFactory(node=self.node, user=self.other_user)
        comment.reports = {self.user._id: {'category': 'spam', 'text': 'spam', 'retracted': False}}
        comment.save()
        return comment

    @cached_property
    def private_link(self):
        link = factories.PrivateLinkFactory(creator=self.user)
        link.nodes.add(self.node, self.registration)
        return link

    @cached_property
    def schema_response(self):
        return self.registration.schema_responses.first() or factories.SchemaResponseFactory(
            registration=self.registration, initiator=self.user,
        )

    # URL keyword arguments, chosen by the route they appear in.

    def kwarg(self, name, path):
        name = 'token_id' if name == '_id' else name
        resolver = getattr(self, f'_{name}', None)
        assert resolver, f'No scenario for URL argument {name!r} in {path}; add it to World'
        return resolver(path)

    def _resource(self, path):
        if path.startswith(('/v2/registrations/', '/v2/sparse/registrations/')):
            return self.registration
        if path.startswith('/v2/draft_nodes/'):
            return self.draft_without_node.branched_from
        if path.startswith('/v2/sparse/nodes/') and '/linked_' in path:
            return self.registration  # these views resolve the id as a registration
        return self.node

    def _node_id(self, path):
        return self._resource(path)._id

    def _user_id(self, path):
        if path.endswith('/claim/'):
            return self.unregistered_user._id
        if path.startswith('/v2/users/'):
            return self.other_user._id  # asking for yourself skips the object check
        return self.user._id

    @cached_property
    def unregistered_user(self):
        return factories.UnregUserFactory()

    def _preprint_id(self, path):
        return self.preprint._id

    def _draft_id(self, path):
        return self.draft._id

    def _guid_id(self, path):
        if path.startswith('/v2/custom_file_'):
            return self.node_file.get_guid()._id
        return self.node._id

    def _node_guid(self, path):
        return self.node._id

    def _timespan(self, path):
        return 'week'

    def _provider(self, path):
        if '/addons/' in path:
            return 'box'
        return 'osfstorage'

    def _file(self, path):
        if path.startswith('/v2/registrations/'):
            return self.registration_file
        if path.startswith('/v2/draft_nodes/'):
            return self.draft_node_file
        return self.node_file

    def _path(self, path):
        if path.endswith('(?:.*/)?)'):
            return '/'
        return f'/{self._file(path)._id}'

    def _file_id(self, path):
        return self.node_file._id

    def _version_id(self, path):
        if path.startswith('/v2/wikis/'):
            return '1'
        return self.node_file.versions.first().identifier

    def _wiki_id(self, path):
        return self.wiki._id

    def _comment_id(self, path):
        return self.comment._id

    def _node_link_id(self, path):
        if path.startswith('/v2/collections/'):
            self.collection.collect_object(self.linked_node, self.user)
            return self.linked_node._id
        if path.startswith('/v2/registrations/'):
            return self.registration_link._id
        return self.node_link._id

    def _link_id(self, path):
        return self.private_link._id

    def _collection_id(self, path):
        return self.collection._id

    def _collection_submission_id(self, path):
        submission = self.collection_submission
        if path.startswith('/v2/collection_submissions/'):
            return submission._id
        return self.node._id

    def _provider_id(self, path):
        if '/collections/' in path:
            self.collection  # submissions go to the provider's primary collection
            self.collection.save()
            self.collection_provider.primary_collection = self.collection
            self.collection_provider.save()
            return self.collection_provider._id
        if '/registrations/' in path:
            self.registration_provider.primary_collection = self.primary_collection_of_registration_provider
            self.registration_provider.save()
            return self.registration_provider._id
        return self.preprint_provider._id

    def _institution_id(self, path):
        return self.institution._id

    def _log_id(self, path):
        return self.node.logs.first()._id

    def _identifier_id(self, path):
        return factories.IdentifierFactory(referent=self.preprint)._id

    def _client_id(self, path):
        return self.application.client_id

    def _token_id(self, path):
        return factories.ApiOAuth2PersonalTokenFactory(owner=self.user)._id

    def _scope_id(self, path):
        return factories.ApiOAuth2ScopeFactory().name

    def _meeting_id(self, path):
        return self.conference.endpoint

    @cached_property
    def conference(self):
        conference = factories.ConferenceFactory()
        conference.submissions.add(self.node)
        return conference

    def _submission_id(self, path):
        if path.startswith('/_/chronos/'):
            return factories.ChronosSubmissionFactory(preprint=self.preprint, submitter=self.user).publication_id
        self.conference
        return self.node._id

    def _record_id(self, path):
        return factories.CedarMetadataRecordFactory(
            template=factories.CedarMetadataTemplateFactory(
                schema_name='schema', cedar_id='cedar', template={}, template_version=1, active=True,
            ),
            guid=self.node.guids.first(),
            metadata={},
        )._id

    def _target_id(self, path):
        return self.registration._id

    def _action_id(self, path):
        if path.startswith('/v2/collection_submission_actions/'):
            self.collection_submission
            return self.collection_submission.actions.first()._id
        return factories.ReviewActionFactory(target=self.preprint)._id

    def _schema_response_id(self, path):
        return self.schema_response._id

    def _schema_response_action_id(self, path):
        return factories.SchemaResponseActionFactory(
            target=self.schema_response, creator=self.user,
            trigger='submit', from_state='in_progress', to_state='unapproved',
        )._id

    def _subscription_id(self, path):
        return f'{self.user._id}_global_file_updated'


def request_body(world, view_name, method, url):
    if view_name == 'NodeLinksList' and method == 'delete' and url.startswith('/v2/collections/'):
        world.collection.collect_object(world.linked_node, world.user)
        return {'data': [_resource('node_links', world.linked_node._id)]}
    build = BODIES.get((view_name, method))
    if build:
        return {'data': build(world)}
    return {'data': _resource('unknown', world.node._id)}


def build_url(world, view_name, pattern):
    """Fill the named groups of a URL pattern with objects from ``world``."""
    url, i = '', 0
    while i < len(pattern):
        match = re.compile(r'\(\?P<(\w+)>|<(?:\w+:)?(\w+)>').match(pattern, i)
        if not match:
            url += pattern[i]
            i += 1
            continue
        i = match.end()
        if match.group(1):  # skip the group's regex, which may contain parentheses
            depth = 1
            while depth:
                depth += {'(': 1, ')': -1}.get(pattern[i], 0)
                i += 1
        url += str(world.kwarg(match.group(1) or match.group(2), pattern))
    url = url.removesuffix('/?')
    if view_name in VERSION_QUERY:
        url += f'?version={VERSION_QUERY[view_name]}'
    elif '/preprint_providers/' in url:
        url += '?version=2.0'
    return url
