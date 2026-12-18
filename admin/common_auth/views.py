from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Count, F, Max, Prefetch, Q
from django.urls import reverse, reverse_lazy
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.generic import ListView, TemplateView, View
from django.views.generic.edit import FormView, UpdateView, CreateView
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.contrib.auth import login, REDIRECT_FIELD_NAME, authenticate, logout

from osf.models.user import OSFUser
from osf.models import AdminProfile, FailedLogin
from admin.base.utils import login_not_required
from admin.common_auth.forms import (
    LoginForm, UserRegistrationForm, DeskUserForm, TwoFactorForm, FailedLoginFilterForm, get_admin_app_groups,
)
from admin.common_auth import ratelimit

LOGIN_ERROR_MESSAGE = 'Unable to log in. Please check your credentials and try again.'
RATE_LIMITED_MESSAGE = 'Too many failed login attempts. Please try again later.'


class LoginView(FormView):
    form_class = LoginForm
    redirect_field_name = REDIRECT_FIELD_NAME
    template_name = 'login.html'

    @method_decorator(login_not_required)
    @method_decorator(csrf_protect)
    @method_decorator(never_cache)
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def get_form_class(self):
        if self.request.method == 'POST':
            if 'code' in self.request.POST:
                return TwoFactorForm

        return LoginForm

    def login_failed(self, message=LOGIN_ERROR_MESSAGE):
        messages.error(self.request, message)
        return redirect('auth:login')

    def post(self, request, *args, **kwargs):
        form = self.get_context_data()['form']
        if not form.is_valid():
            return self.login_failed()

        if isinstance(form, LoginForm):
            return self.password_step(form)
        return self.two_factor_step(form)

    def password_step(self, form):
        if ratelimit.is_limited(form.cleaned_data['email']):
            return self.login_failed(RATE_LIMITED_MESSAGE)

        user = authenticate(
            username=form.cleaned_data['email'].strip(),
            password=form.cleaned_data['password'].strip(),
        )
        # only staff users with two-factor auth enabled can log in to the admin app
        if not user or not user.is_staff or not user.enabled_two_factor_settings:
            ratelimit.record_failure(self.request, form.cleaned_data['email'], FailedLogin.View.ADMIN, FailedLogin.Method.PASSWORD)
            return self.login_failed()

        # the two-factor step is a separate request, so the guid tells it which user is logging in
        # and admin_login_id proves that this user has passed the password step
        return render(
            self.request,
            'two_factor.html',
            {
                'form': TwoFactorForm(
                    initial={
                        'guid': user._id,
                        'admin_login_id': user.admin_login_id,
                    }
                )
            }
        )

    def two_factor_step(self, form):
        user = OSFUser.load(form.cleaned_data['guid'])
        if not user or not user.is_active or not user.check_admin_login_id(form.cleaned_data['admin_login_id']):
            return self.login_failed()

        two_factor_settings = user.enabled_two_factor_settings
        if not two_factor_settings or not two_factor_settings.verify_code(form.cleaned_data['code']):
            ratelimit.record_failure(self.request, user.username, FailedLogin.View.ADMIN, FailedLogin.Method.TWO_FACTOR)
            return self.login_failed()

        # during 2FA step we don't authenticate user via authenticate(),
        # so need to specify backend to set all appropriate attributes to the user correctly
        user.backend = 'api.base.authentication.backends.ODMBackend'
        login(self.request, user)
        return redirect(self.get_success_url())

    def get_success_url(self):
        redirect_to = self.request.GET.get(self.redirect_field_name, '')
        if not redirect_to or redirect_to == '/':
            redirect_to = reverse('home')
        return redirect_to

def logout_user(request):
    logout(request)
    return redirect('auth:login')


class RegisterUser(PermissionRequiredMixin, FormView):
    form_class = UserRegistrationForm
    template_name = 'register.html'
    permission_required = 'osf.admin_user_management'
    raise_exception = True

    def form_valid(self, form):
        osf_id = form.cleaned_data.get('osf_id')
        osf_user = OSFUser.load(osf_id)

        if not osf_user:
            raise Http404(f'OSF user with id "{osf_id}" not found. Please double check.')

        osf_user.is_staff = True
        osf_user.save()

        # create AdminProfile for this new user
        profile, created = AdminProfile.objects.get_or_create(user=osf_user)
        osf_user.groups.add(*form.cleaned_data.get('group_perms'))
        osf_user.save()

        if created:
            messages.success(self.request, f'Registration successful for OSF User {osf_user.username}!')
        else:
            messages.success(self.request, f'Permissions update successful for OSF User {osf_user.username}!')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('auth:register')

    def get_initial(self):
        initial = super().get_initial()
        initial['osf_id'] = self.request.GET.get('id')
        return initial


class AdminUserAudit(PermissionRequiredMixin, TemplateView):
    """Lists every staff user and superuser, with their admin groups, so their admin access can be reviewed"""
    template_name = 'admin_audit.html'
    permission_required = 'osf.admin_user_management'
    raise_exception = True
    paginate_by = 25

    def get_context_data(self, **kwargs):
        admin_users = OSFUser.objects.filter(
            Q(is_staff=True) | Q(is_superuser=True)
        ).annotate(
            guid=F('guids___id')
        ).prefetch_related(
            Prefetch('groups', queryset=get_admin_app_groups(), to_attr='admin_app_groups')
        ).order_by('-is_superuser', 'username')
        page = Paginator(admin_users, self.paginate_by).get_page(self.request.GET.get('page'))
        return super().get_context_data(page=page, admin_users=page.object_list, **kwargs)


class FailedLoginList(PermissionRequiredMixin, ListView):
    template_name = 'failed_logins.html'
    context_object_name = 'failed_logins'
    paginate_by = 50
    permission_required = 'osf.view_failedlogin'
    raise_exception = True

    def get_queryset(self):
        self.filter_form = FailedLoginFilterForm(self.request.GET)
        if not self.filter_form.is_valid():
            return FailedLogin.objects.none()
        cleaned_data = self.filter_form.cleaned_data
        failed_logins = FailedLogin.objects.all()
        email = ratelimit.normalize_email(cleaned_data['email'])
        if email:
            failed_logins = failed_logins.filter(email=email)
        if cleaned_data['ip']:
            failed_logins = failed_logins.filter(ip=cleaned_data['ip'])
        if cleaned_data['since']:
            failed_logins = failed_logins.filter(created__gte=timezone.now() - self.filter_form.WINDOWS[cleaned_data['since']])

        group_by = cleaned_data['group_by']
        if group_by:
            other = 'ip' if group_by == 'email' else 'email'
            return failed_logins.values(group_by).annotate(
                failures=Count('id'),
                distinct_others=Count(other, distinct=True),
                last_failure=Max('created'),
            ).order_by('-failures', '-last_failure')
        return failed_logins.order_by('-created', '-id')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = {name: value for name, value in self.request.GET.items() if name in self.filter_form.fields and value}
        cleaned_data = self.filter_form.cleaned_data if self.filter_form.is_valid() else {}
        context.update(
            filter_form=self.filter_form,
            group_by=cleaned_data.get('group_by', ''),
            since=cleaned_data.get('since', ''),
            page=context['page_obj'],
            extra_query_params=f'&{urlencode(filters)}' if filters else '',
        )
        return context


class AdminUserAuditChange(PermissionRequiredMixin, View):
    """Base for the admin audit page actions: changes one user, then goes back to the audit page"""
    permission_required = 'osf.admin_user_management'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        user = get_object_or_404(OSFUser, guids___id=kwargs['guid'])
        if user == request.user:
            messages.error(request, 'You cannot change your own staff or superuser status.')
        else:
            self.change(user)
        return redirect(self.get_success_url())

    def change(self, user):
        raise NotImplementedError

    def get_success_url(self):
        url = reverse('auth:admin_audit')
        page = self.request.POST.get('page', '')
        return f'{url}?page={page}' if page.isdigit() else url


class AdminUserStaffChange(AdminUserAuditChange):
    """Sets is_staff to the posted value, which grants or revokes access to the admin app"""

    def change(self, user):
        user.is_staff = self.request.POST.get('is_staff') == 'true'
        user.save()
        status = 'granted' if user.is_staff else 'revoked'
        messages.success(self.request, f'Staff status {status} for {user.username}.')


class AdminUserSuperuserRevoke(AdminUserAuditChange):
    """Takes away superuser status"""

    def change(self, user):
        user.is_superuser = False
        user.save()
        messages.success(self.request, f'Superuser status revoked for {user.username}.')


class DeskUserCreateFormView(PermissionRequiredMixin, CreateView):
    form_class = DeskUserForm
    template_name = 'desk/settings.html'
    success_url = reverse_lazy('auth:desk')
    permission_required = 'osf.view_desk'
    raise_exception = True

    def form_valid(self, form):
        form.instance.user = self.request.user
        return super().form_valid(form)


class DeskUserUpdateFormView(PermissionRequiredMixin, UpdateView):
    form_class = DeskUserForm
    template_name = 'desk/settings.html'
    success_url = reverse_lazy('auth:desk')
    permission_required = 'osf.view_desk'
    raise_exception = True

    def get_object(self, queryset=None):
        return self.request.user.admin_profile
