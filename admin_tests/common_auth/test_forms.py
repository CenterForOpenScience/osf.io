from django.contrib.admin import AdminSite
from django.contrib.auth.models import Group
from django.test import RequestFactory

from admin.common_auth.forms import OBJECT_PERMISSION_GROUP_PREFIXES, UserRegistrationForm
from osf.admin import OSFUserAdmin
from osf.models import OSFUser
from osf_tests.factories import AuthUserFactory
from tests.base import AdminTestCase


class TestUserRegistrationForm(AdminTestCase):
    def test_user_reg_form_success(self):
        form_data = {
            'osf_id': 'abc12',
        }
        form = UserRegistrationForm(form_data)
        self.assertTrue(form.is_valid())

    def test_user_reg_form_failure(self):
        # Every field is required, password length should be >= 5
        form_data = {
            'osf_id': 'thisiswaytoolong',
        }
        form = UserRegistrationForm(form_data)
        self.assertFalse(form.is_valid())

    def test_group_choices_are_admin_app_groups_only(self):
        object_groups = {
            Group.objects.create(name=f'{prefix}test_group') for prefix in OBJECT_PERMISSION_GROUP_PREFIXES
        }
        choices = set(UserRegistrationForm().fields['group_perms'].queryset)

        assert {
            Group.objects.get(name=name)
            for name in ('read_only', 'osf_admin', 'metrics_only', 'celery_panel', 'admin_user_management')
        } <= choices
        assert not choices & object_groups

    def test_object_permission_groups_cannot_be_granted(self):
        for name in ('osfgroup_test_manager', 'institution_test_institutional_admins'):
            group = Group.objects.create(name=name)
            form = UserRegistrationForm({'osf_id': 'abc12', 'group_perms': [group.id]})
            assert not form.is_valid()
            assert 'group_perms' in form.errors


class TestOSFUserAdminForm(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.model_admin = OSFUserAdmin(OSFUser, AdminSite())
        self.user = AuthUserFactory()
        self.object_groups = [
            Group.objects.create(name=f'{prefix}test_group') for prefix in OBJECT_PERMISSION_GROUP_PREFIXES
        ]

    def test_change_form_excludes_object_permission_groups_and_password(self):
        request = RequestFactory().get('/')
        form = self.model_admin.get_form(request, self.user)()

        choices = set(form.fields['groups'].queryset)
        assert Group.objects.get(name='read_only') in choices
        assert Group.objects.get(name='osf_admin') in choices
        assert choices.isdisjoint(self.object_groups)
        assert 'password' not in form.fields

    def test_saving_visible_groups_preserves_object_permission_groups(self):
        old_group = Group.objects.get(name='read_only')
        new_group = Group.objects.get(name='osf_admin')
        self.user.groups.add(old_group, *self.object_groups)
        password = self.user.password
        request = RequestFactory().post('/', {'groups': [new_group.pk]})
        form_class = self.model_admin.get_form(request, self.user, fields=['groups'])
        form = form_class(request.POST, instance=self.user)

        assert form.is_valid(), form.errors
        form.save(commit=False)
        self.model_admin.save_model(request, self.user, form, change=True)
        self.model_admin.save_related(request, form, [], change=True)

        self.user.refresh_from_db()
        assert set(self.user.groups.all()) == {new_group, *self.object_groups}
        assert self.user.password == password
