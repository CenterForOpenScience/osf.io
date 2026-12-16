"""Views that currently have NONE of the approved permission classes (ENG-12950 audit baseline).

These are not endorsed as correct: they are the backlog for Engineering Management / Product review
(see the "API permissions report" on the admin Management Commands page). For each one, decide whether it
should get an existing approved class, a new class, Public or Special -- then delete it from this list.

test_view_classes_have_approved_authorization_permission_class fails for any view that is neither covered
nor listed here, and for any entry here that is now covered or no longer exists, so the list can only shrink.
"""

KNOWN_UNCOVERED_VIEWS = frozenset({
    # actions
    'api.actions.views.ActionDetail',
    'api.actions.views.NodeRequestActionCreate',
    'api.actions.views.PreprintRequestActionCreate',
    'api.actions.views.ReviewActionListCreate',
    # alerts
    'api.alerts.views.DismissedAlertDetail',
    'api.alerts.views.DismissedAlertList',
    # applications
    'api.applications.views.ApplicationDetail',
    'api.applications.views.ApplicationList',
    'api.applications.views.ApplicationReset',
    # cedar_metadata_records
    'api.cedar_metadata_records.views.CedarMetadataRecordCreate',
    'api.cedar_metadata_records.views.CedarMetadataRecordDetail',
    'api.cedar_metadata_records.views.CedarMetadataRecordMetadataDownload',
    # cedar_metadata_templates
    'api.cedar_metadata_templates.views.CedarMetadataTemplateList',
    # chronos
    'api.chronos.views.ChronosSubmissionDetail',
    'api.chronos.views.ChronosSubmissionList',
    # collection_submission_actions
    'api.collection_submission_actions.views.CollectionSubmissionActionDetail',
    'api.collection_submission_actions.views.CollectionSubmissionActionList',
    # collection_submissions
    'api.collection_submissions.views.CollectionSubmissionActionsList',
    # collections
    'api.collections.views.CollectionDetail',
    'api.collections.views.CollectionLinkedNodesRelationship',
    'api.collections.views.CollectionLinkedPreprintsRelationship',
    'api.collections.views.CollectionLinkedRegistrationsRelationship',
    'api.collections.views.CollectionList',
    'api.collections.views.CollectionSubmissionDetail',
    'api.collections.views.CollectionSubmissionList',
    'api.collections.views.CollectionSubmissionSubjectsList',
    'api.collections.views.CollectionSubmissionSubjectsRelationshipList',
    'api.collections.views.LegacyCollectionSubmissionDetail',
    'api.collections.views.LegacyCollectionSubmissionList',
    'api.collections.views.LinkedNodesList',
    'api.collections.views.LinkedPreprintsList',
    'api.collections.views.LinkedRegistrationsList',
    'api.collections.views.NodeLinksDetail',
    'api.collections.views.NodeLinksList',
    # comments
    'api.comments.views.CommentDetail',
    'api.comments.views.CommentReportDetail',
    'api.comments.views.CommentReportsList',
    # custom_metadata
    'api.custom_metadata.views.CustomFileMetadataDetail',
    'api.custom_metadata.views.CustomItemMetadataDetail',
    # draft_nodes
    'api.draft_nodes.views.DraftNodeDraftRegistrationsList',
    # draft_registrations
    'api.draft_registrations.views.DraftBibliographicContributorsList',
    'api.draft_registrations.views.DraftContributorDetail',
    'api.draft_registrations.views.DraftContributorsList',
    'api.draft_registrations.views.DraftRegistrationDetail',
    'api.draft_registrations.views.DraftRegistrationList',
    # guids
    'api.guids.views.GuidDetail',
    # ia
    'api.ia.views.IACallbackView',
    # identifiers
    'api.identifiers.views.IdentifierDetail',
    # institutions
    'api.institutions.views.InstitutionAuth',
    'api.institutions.views.InstitutionDetail',
    'api.institutions.views.InstitutionList',
    'api.institutions.views.InstitutionNodeList',
    'api.institutions.views.InstitutionRegistrationList',
    'api.institutions.views.InstitutionUserList',
    # licenses
    'api.licenses.views.LicenseDetail',
    'api.licenses.views.LicenseList',
    # logs
    'api.logs.views.NodeLogDetail',
    # meetings
    'api.meetings.views.MeetingDetail',
    'api.meetings.views.MeetingList',
    'api.meetings.views.MeetingSubmissionDetail',
    'api.meetings.views.MeetingSubmissionList',
    # metaschemas
    'api.metaschemas.views.DeprecatedMetaSchemaDetail',
    'api.metaschemas.views.DeprecatedMetaSchemasList',
    'api.metaschemas.views.DeprecatedRegistrationMetaSchemaDetail',
    'api.metaschemas.views.DeprecatedRegistrationMetaSchemaList',
    # metrics
    'api.metrics.views.NodeAnalyticsQuery',
    'api.metrics.views.UniqueUserVisitsQuery',
    'api.metrics.views.UserVisitsQuery',
    # nodes
    'api.nodes.views.NodeCitationDetail',
    'api.nodes.views.NodeCitationStyleDetail',
    'api.nodes.views.NodeCommentsList',
    'api.nodes.views.NodeContributorDetail',
    'api.nodes.views.NodeDraftRegistrationDetail',
    'api.nodes.views.NodeDraftRegistrationsList',
    'api.nodes.views.NodeForksList',
    'api.nodes.views.NodeInstitutionsRelationship',
    'api.nodes.views.NodeLinkedNodesRelationship',
    'api.nodes.views.NodeLinkedRegistrationsRelationship',
    'api.nodes.views.NodeLinksDetail',
    'api.nodes.views.NodeList',
    'api.nodes.views.NodeRegistrationsList',
    'api.nodes.views.NodeReorderComponents',
    'api.nodes.views.NodeRequestListCreate',
    'api.nodes.views.NodeSettings',
    'api.nodes.views.NodeStorage',
    'api.nodes.views.NodeViewOnlyLinkDetail',
    'api.nodes.views.NodeViewOnlyLinksList',
    # preprint_providers
    'api.preprint_providers.views.DeprecatedPreprintProviderDetail',
    'api.preprint_providers.views.DeprecatedPreprintProviderLicenseList',
    'api.preprint_providers.views.DeprecatedPreprintProviderModeratorsDetail',
    'api.preprint_providers.views.DeprecatedPreprintProviderModeratorsList',
    'api.preprint_providers.views.DeprecatedPreprintProviderPreprintList',
    # preprints
    'api.preprints.views.PreprintActionList',
    'api.preprints.views.PreprintCitationDetail',
    'api.preprints.views.PreprintCitationStyleDetail',
    'api.preprints.views.PreprintContributorDetail',
    'api.preprints.views.PreprintFilesList',
    'api.preprints.views.PreprintIdentifierList',
    'api.preprints.views.PreprintInstitutionsList',
    'api.preprints.views.PreprintInstitutionsRelationship',
    'api.preprints.views.PreprintRequestListCreate',
    # providers
    'api.providers.views.CollectionProviderLicenseList',
    'api.providers.views.CollectionProviderModeratorsDetail',
    'api.providers.views.CollectionProviderModeratorsList',
    'api.providers.views.CollectionProviderSubmissionList',
    'api.providers.views.PreprintProviderDetail',
    'api.providers.views.PreprintProviderLicenseList',
    'api.providers.views.PreprintProviderModeratorsDetail',
    'api.providers.views.PreprintProviderModeratorsList',
    'api.providers.views.PreprintProviderPreprintList',
    'api.providers.views.PreprintProviderWithdrawRequestList',
    'api.providers.views.RegistrationBulkCreate',
    'api.providers.views.RegistrationProviderActionList',
    'api.providers.views.RegistrationProviderLicenseList',
    'api.providers.views.RegistrationProviderModeratorsDetail',
    'api.providers.views.RegistrationProviderModeratorsList',
    'api.providers.views.RegistrationProviderRegistrationList',
    'api.providers.views.RegistrationProviderRequestList',
    'api.providers.views.RegistrationProviderSchemaList',
    'api.providers.views.RegistrationProviderSubmissionList',
    # registrations
    'api.registrations.views.RegistrationCitationDetail',
    'api.registrations.views.RegistrationCitationStyleDetail',
    'api.registrations.views.RegistrationCommentsList',
    'api.registrations.views.RegistrationContributorDetail',
    'api.registrations.views.RegistrationForksList',
    'api.registrations.views.RegistrationInstitutionsRelationship',
    'api.registrations.views.RegistrationLinkedNodesRelationship',
    'api.registrations.views.RegistrationLinkedRegistrationsRelationship',
    'api.registrations.views.RegistrationList',
    'api.registrations.views.RegistrationNodeLinksDetail',
    'api.registrations.views.RegistrationRegistrationsList',
    'api.registrations.views.RegistrationRequestList',
    'api.registrations.views.RegistrationResourceList',
    'api.registrations.views.RegistrationSchemaResponseList',
    'api.registrations.views.RegistrationViewOnlyLinkDetail',
    'api.registrations.views.RegistrationViewOnlyLinksList',
    # requests
    'api.requests.views.RequestActionList',
    'api.requests.views.RequestDetail',
    # resources
    'api.resources.views.ResourceDetail',
    'api.resources.views.ResourceList',
    # schema_responses
    'api.schema_responses.views.SchemaResponseActionDetail',
    'api.schema_responses.views.SchemaResponseActionList',
    'api.schema_responses.views.SchemaResponseDetail',
    'api.schema_responses.views.SchemaResponseList',
    # schemas
    'api.schemas.views.FileMetadataSchemaDetail',
    'api.schemas.views.FileMetadataSchemaList',
    'api.schemas.views.RegistrationSchemaBlockDetail',
    'api.schemas.views.RegistrationSchemaBlocks',
    'api.schemas.views.RegistrationSchemaDetail',
    'api.schemas.views.RegistrationSchemaList',
    # scopes
    'api.scopes.views.ScopeDetail',
    'api.scopes.views.ScopeList',
    # sparse
    'api.sparse.views.SparseNodeList',
    'api.sparse.views.SparseRegistrationList',
    'api.sparse.views.SparseUserNodeList',
    'api.sparse.views.SparseUserRegistrationList',
    # subscriptions
    'api.subscriptions.views.CollectionProviderSubscriptionDetail',
    'api.subscriptions.views.CollectionProviderSubscriptionList',
    'api.subscriptions.views.PreprintProviderSubscriptionDetail',
    'api.subscriptions.views.PreprintProviderSubscriptionList',
    'api.subscriptions.views.RegistrationProviderSubscriptionDetail',
    'api.subscriptions.views.RegistrationProviderSubscriptionList',
    'api.subscriptions.views.SubscriptionDetail',
    'api.subscriptions.views.SubscriptionList',
    # tokens
    'api.tokens.views.TokenDetail',
    'api.tokens.views.TokenList',
    'api.tokens.views.TokenScopesList',
    # users
    'api.users.views.UserAccountExport',
    'api.users.views.UserAddonAccountDetail',
    'api.users.views.UserAddonAccountList',
    'api.users.views.UserAddonDetail',
    'api.users.views.UserAddonList',
    'api.users.views.UserChangePassword',
    'api.users.views.UserDetail',
    'api.users.views.UserDraftPreprints',
    'api.users.views.UserDraftRegistrations',
    'api.users.views.UserEmailsDetail',
    'api.users.views.UserEmailsList',
    'api.users.views.UserIdentitiesDetail',
    'api.users.views.UserIdentitiesList',
    'api.users.views.UserInstitutions',
    'api.users.views.UserInstitutionsRelationship',
    'api.users.views.UserList',
    'api.users.views.UserMessageView',
    'api.users.views.UserNodes',
    'api.users.views.UserPreprints',
    'api.users.views.UserRegistrations',
    'api.users.views.UserSettings',
    # view_only_links
    'api.view_only_links.views.ViewOnlyLinkDetail',
    'api.view_only_links.views.ViewOnlyLinkNodes',
    'api.view_only_links.views.ViewOnlyLinkNodesRelationships',
    # waffle
    'api.waffle.views.WaffleList',
    # wikis
    'api.wikis.views.WikiVersionContent',
    'api.wikis.views.WikiVersionDetail',
})
