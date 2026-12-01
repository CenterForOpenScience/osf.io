from guardian.shortcuts import get_perms
from rest_framework import serializers as ser
from rest_framework.exceptions import ValidationError

from api.actions.serializers import ReviewableCountsRelationshipField
from api.base.utils import absolute_reverse, get_user_auth
from api.base.serializers import JSONAPISerializer, IDField, LinksField, RelationshipField, ShowIfVersion, TypeField, TypedRelationshipField
from api.nodes.serializers import RegistrationProviderRelationshipField
from api.collections_providers.fields import CollectionProviderRelationshipField
from api.preprints.serializers import PreprintProviderRelationshipField
from api.providers.workflows import Workflows
from api.base.metrics import MetricsSerializerMixin
from osf.models import CitationStyle, NotificationTypeEnum, RegistrationProvider, CollectionProvider
from osf.models.user import Email, OSFUser
from osf.models.validators import validate_email
from osf.utils.permissions import REVIEW_GROUPS, ADMIN
from website.settings import DOMAIN, OSF_PREPRINTS_LOGO


class ProviderSerializer(JSONAPISerializer):

    class Meta:
        type_ = 'providers'

    name = ser.CharField(read_only=True)
    description = ser.CharField(read_only=True)
    id = ser.CharField(read_only=True, max_length=200, source='_id')
    advisory_board = ser.CharField(read_only=True)
    example = ser.CharField(read_only=True, allow_null=True)
    domain = ser.CharField(read_only=True, allow_null=False)
    domain_redirect_enabled = ser.BooleanField(read_only=True)
    footer_links = ser.CharField(read_only=True)
    email_support = ser.CharField(read_only=True, allow_null=True)
    facebook_app_id = ser.IntegerField(read_only=True, allow_null=True)
    allow_submissions = ser.BooleanField(read_only=True)
    allow_commenting = ser.BooleanField(read_only=True)
    assets = ser.SerializerMethodField(read_only=True)

    share_source = ser.CharField(read_only=True)
    share_publish_type = ser.CharField(read_only=True)
    permissions = ser.SerializerMethodField()

    links = LinksField({
        'self': 'get_absolute_url',
        'external_url': 'get_external_url',
        'redirect_url': 'get_redirect_url',
    })

    subjects = TypedRelationshipField(
        related_view='providers:subject-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    highlighted_subjects = TypedRelationshipField(
        related_view='providers:highlighted-subject-list',
        related_view_kwargs={'provider_id': '<_id>'},
        related_meta={'has_highlighted_subjects': 'get_has_highlighted_subjects'},
    )
    access_requests_enabled = ShowIfVersion(ser.BooleanField(read_only=False, required=False), min_version='2.0', max_version='2.8')

    taxonomies = ShowIfVersion(
        TypedRelationshipField(
            related_view='providers:taxonomy-list',
            related_view_kwargs={'provider_id': '<_id>'},
        ), min_version='2.0', max_version='2.14',
    )

    highlighted_taxonomies = ShowIfVersion(
        TypedRelationshipField(
            related_view='providers:highlighted-taxonomy-list',
            related_view_kwargs={'provider_id': '<_id>'},
            related_meta={'has_highlighted_subjects': 'get_has_highlighted_subjects'},
        ), min_version='2.0', max_version='2.14',
    )

    licenses_acceptable = TypedRelationshipField(
        related_view='providers:license-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    required_metadata_template = RelationshipField(
        related_view='cedar-metadata-templates:cedar-metadata-template-detail',
        related_view_kwargs={'template_id': '<required_metadata_template._id>'},
        read_only=True,
    )

    schemas = TypedRelationshipField(
        related_view='providers:registration-providers:registration-schema-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    def get_redirect_url(self, obj):
        return obj.redirect_url

    def get_has_highlighted_subjects(self, obj):
        return obj.has_highlighted_subjects

    def get_absolute_url(self, obj):
        return obj.absolute_api_v2_url

    def get_external_url(self, obj):
        return obj.external_url

    def get_assets(self, obj):
        return {asset.name: asset.file.url for asset in obj.asset_files.all()} or None

    def get_permissions(self, obj):
        auth = get_user_auth(self.context['request'])
        if not auth.user:
            return []
        return get_perms(auth.user, obj)


class CollectionProviderSerializer(ProviderSerializer):
    class Meta:
        type_ = 'collection-providers'

    primary_collection = RelationshipField(
        related_view='collections:collection-detail',
        related_view_kwargs={'collection_id': '<primary_collection._id>'},
    )

    moderators = RelationshipField(
        related_view='providers:collection-providers:provider-moderator-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )
    reviews_workflow = ser.ChoiceField(choices=Workflows.choices(), read_only=True)

    subscriptions = RelationshipField(
        related_view='providers:collection-providers:notification-subscription-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    brand = RelationshipField(
        related_view='brands:brand-detail',
        related_view_kwargs={'brand_id': '<brand.id>'},
    )

    required_metadata_template = RelationshipField(
        related_view='cedar-metadata-templates:cedar-metadata-template-detail',
        related_view_kwargs={'template_id': '<required_metadata_template._id>'},
        read_only=True,
    )
    filterable_fields = frozenset([
        'allow_submissions',
        'allow_commenting',
        'description',
        'domain',
        'reviews_workflow',
        'domain_redirect_enabled',
        'id',
        'brand',
        'name',
    ])

    default_license_id = ser.SerializerMethodField(read_only=True)

    def get_default_license_id(self, obj):
        return obj.default_license._id if obj.default_license else None

class RegistrationProviderSerializer(ProviderSerializer):
    class Meta:
        type_ = 'registration-providers'

    branded_discovery_page = ser.BooleanField(read_only=True)

    brand = RelationshipField(
        related_view='brands:brand-detail',
        related_view_kwargs={'brand_id': '<brand.id>'},
    )

    moderators = RelationshipField(
        related_view='providers:registration-providers:provider-moderator-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    primary_collection = RelationshipField(
        related_view='collections:collection-detail',
        related_view_kwargs={'collection_id': '<primary_collection._id>'},
    )

    filterable_fields = frozenset([
        'allow_submissions',
        'allow_commenting',
        'brand',
        'description',
        'domain',
        'domain_redirect_enabled',
        'id',
        'name',
        'reviews_workflow',
        'permissions',
    ])

    reviews_workflow = ser.ChoiceField(choices=Workflows.choices(), read_only=True)
    reviews_comments_anonymous = ser.BooleanField(read_only=True)
    allow_updates = ser.BooleanField(read_only=True)
    allow_bulk_uploads = ser.BooleanField(read_only=True)
    registration_word = ser.CharField(read_only=True, allow_null=True)

    registrations = ReviewableCountsRelationshipField(
        related_view='providers:registration-providers:registrations-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    subscriptions = RelationshipField(
        related_view='providers:registration-providers:notification-subscription-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    required_metadata_template = RelationshipField(
        related_view='cedar-metadata-templates:cedar-metadata-template-detail',
        related_view_kwargs={'template_id': '<required_metadata_template._id>'},
    )

    links = LinksField({
        'self': 'get_absolute_url',
        'external_url': 'get_external_url',
        'redirect_url': 'get_redirect_url',
    })


class PreprintProviderSerializer(MetricsSerializerMixin, ProviderSerializer):

    class Meta:
        type_ = 'preprint-providers'

    filterable_fields = frozenset([
        'allow_submissions',
        'allow_commenting',
        'description',
        'domain',
        'domain_redirect_enabled',
        'id',
        'name',
        'share_publish_type',
        'reviews_workflow',
        'permissions',
        'advertise_on_discover_page',
    ])
    available_metrics = frozenset([
        'downloads',
        'views',
    ])

    preprint_word = ser.CharField(read_only=True, allow_null=True)
    additional_providers = ser.ListField(read_only=True, child=ser.CharField())
    assertions_enabled = ser.BooleanField()
    advertise_on_discover_page = ser.BooleanField(read_only=True)

    # Reviews settings are the only writable fields
    reviews_workflow = ser.ChoiceField(choices=Workflows.choices())
    reviews_comments_private = ser.BooleanField()
    reviews_comments_anonymous = ser.BooleanField()

    links = LinksField({
        'self': 'get_absolute_url',
        'preprints': 'get_preprints_url',
        'external_url': 'get_external_url',
        'redirect_url': 'get_redirect_url',
    })

    preprints = ReviewableCountsRelationshipField(
        related_view='providers:preprint-providers:preprints-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    citation_styles = RelationshipField(
        related_view='providers:preprint-providers:preprint-provider-citation-styles',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    moderators = RelationshipField(
        related_view='providers:preprint-providers:provider-moderator-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    subscriptions = RelationshipField(
        related_view='providers:preprint-providers:notification-subscription-list',
        related_view_kwargs={'provider_id': '<_id>'},
    )

    brand = RelationshipField(
        related_view='brands:brand-detail',
        related_view_kwargs={'brand_id': '<brand.id>'},
    )

    required_metadata_template = RelationshipField(
        related_view='cedar-metadata-templates:cedar-metadata-template-detail',
        related_view_kwargs={'template_id': '<required_metadata_template._id>'},
    )

    def get_preprints_url(self, obj):
        return absolute_reverse(
            'providers:preprint-providers:preprints-list', kwargs={
                'provider_id': obj._id,
                'version': self.context['request'].parser_context['kwargs']['version'],
            },
        )

    def validate(self, data):
        required_fields = ('reviews_workflow', 'reviews_comments_private', 'reviews_comments_anonymous')
        for field in required_fields:
            if data.get(field) is None:
                raise ValidationError('All reviews fields must be set at once: `{}`'.format('`, `'.join(required_fields)))
        return data

    def update(self, instance, validated_data):
        instance.reviews_workflow = validated_data['reviews_workflow']
        instance.reviews_comments_private = validated_data['reviews_comments_private']
        instance.reviews_comments_anonymous = validated_data['reviews_comments_anonymous']
        instance.save()
        return instance


class ModeratorSerializer(JSONAPISerializer):
    filterable_fields = frozenset([
        'full_name',
        'id',
        'permission_group',
    ])

    id = IDField(source='_id', required=False, allow_null=True)
    type = TypeField()
    full_name = ser.CharField(source='fullname', required=False, label='Full name', help_text='Display name used in the general user interface', max_length=186)
    permission_group = ser.CharField(required=True)
    email = ser.EmailField(required=False, write_only=True, validators=[validate_email])

    user = RelationshipField(
        related_view='users:user-detail',
        related_view_kwargs={'user_id': '<_id>'},
        always_embed=True,
        required=False,
    )

    links = LinksField({
        'self': 'get_absolute_url',
    })

    def get_provider(self, obj):
        return self.context['provider']._id

    def get_absolute_url(self, obj):
        raise NotImplementedError()

    class Meta:
        type_ = 'moderators'

    def create(self, validated_data):
        auth = get_user_auth(self.context['request'])
        user_id = validated_data.pop('_id', '')
        address = validated_data.pop('email', '')
        provider = self.context['provider']
        context = {
            'referrer_fullname': auth.user.fullname,
        }
        if user_id and address:
            raise ValidationError('Cannot specify both "id" and "email".')

        if user_id:
            user = OSFUser.load(user_id)
        elif address:
            try:
                email = Email.objects.get(address=address.lower())
            except Email.DoesNotExist:
                full_name = validated_data.pop('fullname', '')
                if not full_name:
                    raise ValidationError('"full_name" is required when adding a moderator via email.')
                user = OSFUser.create_unregistered(full_name, email=address)
                user.add_unclaimed_record(
                    provider,
                    referrer=auth.user,
                    given_name=full_name,
                    email=address,
                )
                claim_url = user.get_claim_url(provider._id, external=True)
                context['claim_url'] = claim_url
            else:
                user = email.user
        else:
            raise ValidationError('Must specify either "id" or "email".')

        if not user:
            raise ValidationError('Unable to find specified user.')
        context['user_fullname'] = user.fullname
        context['provider_name'] = provider.name

        if bool(get_perms(user, provider)):
            raise ValidationError('Specified user is already a moderator.')

        perm_group = validated_data.pop('permission_group', '')
        if perm_group not in REVIEW_GROUPS:
            raise ValidationError('Unrecognized permission_group')
        context['provider_name'] = provider.name
        context['provider__id'] = provider._id
        context['is_reviews_moderator_notification'] = True
        context['is_admin'] = perm_group == ADMIN

        if isinstance(provider, RegistrationProvider):
            provider_type_word = 'registries'
            context['notification_settings_url'] = f'{DOMAIN}registries/{provider._id}/moderation/settings'
        elif isinstance(provider, CollectionProvider):
            provider_type_word = 'collections'
            context['notification_settings_url'] = f'{DOMAIN}registries/{provider._id}/moderation/settings'
        else:
            provider_type_word = 'preprints'
            context['notification_settings_url'] = f'{DOMAIN}preprints/{provider._id}/moderation/notifications'

        context['provider_url'] = f'{provider.domain or DOMAIN}{provider_type_word}/{(provider._id if not provider.domain else '').strip('/')}'

        if provider._id == 'osf':
            logo = OSF_PREPRINTS_LOGO
        else:
            logo = provider._id
        context['logo'] = logo

        provider.add_to_group(user, perm_group)
        setattr(user, 'permission_group', perm_group)  # Allows reserialization
        if 'claim_url' in context:
            notification_type = NotificationTypeEnum.PROVIDER_CONFIRM_EMAIL_MODERATION
        else:
            notification_type = NotificationTypeEnum.PROVIDER_MODERATOR_ADDED
        notification_type.instance.emit(
            user=user,
            event_context=context,
        )
        return user

    def update(self, instance, validated_data):
        provider = self.context['provider']
        perm_group = validated_data.get('permission_group')
        if perm_group == instance.permission_group:
            return instance

        try:
            provider.remove_from_group(instance, instance.permission_group, unsubscribe=True)
        except ValueError as e:
            raise ValidationError(str(e))
        provider.add_to_group(instance, perm_group)
        setattr(instance, 'permission_group', perm_group)
        return instance


class PreprintModeratorSerializer(ModeratorSerializer):

    provider = PreprintProviderRelationshipField(
        related_view='providers:preprint-providers:preprint-provider-detail',
        related_view_kwargs={'provider_id': 'get_provider'},
        read_only=False,
    )

    def get_absolute_url(self, obj):
        return absolute_reverse(
            'providers:preprint-providers:provider-moderator-detail', kwargs={
                'provider_id': self.get_provider(obj),
                'moderator_id': obj._id,
                'version': self.context['request'].parser_context['kwargs']['version'],
            },
        )

class RegistrationModeratorSerializer(ModeratorSerializer):

    provider = RegistrationProviderRelationshipField(
        related_view='providers:registration-providers:registration-provider-detail',
        related_view_kwargs={'provider_id': 'get_provider'},
        read_only=True,
    )

    def get_absolute_url(self, obj):
        return absolute_reverse(
            'providers:registration-providers:provider-moderator-detail', kwargs={
                'provider_id': self.get_provider(obj),
                'moderator_id': obj._id,
                'version': self.context['request'].parser_context['kwargs']['version'],
            },
        )


class CollectionsModeratorSerializer(ModeratorSerializer):

    provider = CollectionProviderRelationshipField(
        related_view='providers:collection-providers:collection-provider-detail',
        related_view_kwargs={'provider_id': 'get_provider'},
        read_only=True,
    )

    def get_absolute_url(self, obj):
        return absolute_reverse(
            'providers:collection-providers:provider-moderator-detail', kwargs={
                'provider_id': self.get_provider(obj),
                'moderator_id': obj._id,
                'version': self.context['request'].parser_context['kwargs']['version'],
            },
        )


class CitationStyleSerializer(ser.ModelSerializer):
    """
    Serializer for CitationStyle model.
    """

    class Meta:
        model = CitationStyle
        fields = '__all__'  # Or specify the fields you want to serialize
