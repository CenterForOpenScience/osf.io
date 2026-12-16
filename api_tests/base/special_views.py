"""Registry of views marked ``Special`` and the test module that exercises their access conditions.

``Special`` always allows access; the real access rules live inside the view (signed webhooks, emailed
tokens, etc.). So each such view must have dedicated tests covering authorized, unauthorized, and
malformed-credential cases. ``test_special_views_are_registered_with_tests`` fails if a view gains
``Special`` without an entry here, if an entry outlives its ``Special`` marker, or if the named test
module does not exist.
"""
from api.crossref.views import ParseCrossRefConfirmation
from api.metrics.views import (
    CountedAuthUsageView,
    SSRMetricsView,
)
from api.registrations.views import RegistrationCallbackView
from api.sendgrid.views import SendGridEventWebhook
from api.users.views import (
    ClaimUser,
    ConfirmClaimUser,
    ConfirmEmailView,
    ExternalLogin,
    ExternalLoginConfirmEmailView,
    ResendConfirmation,
    ResetPassword,
    SanctionResponseView,
)
from api.wb.views import CopyFileMetadataView, MoveFileMetadataView

SPECIAL_VIEW_TESTS = {
    ClaimUser: 'api_tests.users.views.test_user_claim',
    ConfirmClaimUser: 'api_tests.users.views.test_user_claim',
    ConfirmEmailView: 'api_tests.users.views.test_user_confirm',
    ExternalLogin: 'api_tests.users.views.test_user_external_login',
    ExternalLoginConfirmEmailView: 'api_tests.users.views.test_user_confirm_external_login',
    ResendConfirmation: 'api_tests.users.views.test_user_resend_confirmation',
    ResetPassword: 'api_tests.users.views.test_user_settings_reset_password',
    SanctionResponseView: 'api_tests.users.views.sanction_response.test_user_sanction_response',
    CountedAuthUsageView: 'api_tests.metrics.test_counted_usage',
    SSRMetricsView: 'api_tests.metrics.test_ssr_metrics',
    RegistrationCallbackView: 'api_tests.registrations.views.test_registration_callbacks',
    ParseCrossRefConfirmation: 'api_tests.crossref.views.test_crossref_email_response',
    MoveFileMetadataView: 'api_tests.wb.views.test_wb_hooks',
    CopyFileMetadataView: 'api_tests.wb.views.test_wb_hooks',
    SendGridEventWebhook: 'api_tests.sendgrid.test_sendgrid_event_webhook',
}
