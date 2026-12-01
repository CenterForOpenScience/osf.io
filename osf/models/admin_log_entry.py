from django.contrib.admin.models import LogEntry, LogEntryManager

UNKNOWN = 0

# Depreciated, used for Prereg Challenge
# ACCEPT_PREREG = 10
# REJECT_PREREG = 11
# COMMENT_PREREG = 12
# CHECKOUT_CHECKUP = 13

CONFIRM_SPAM = 20
CONFIRM_HAM = 21
UNFLAG_SPAM = 22

NODE_REMOVED = 30
NODE_RESTORED = 31
CONTRIBUTOR_REMOVED = 32
NODE_MADE_PRIVATE = 33

EMBARGO_UPDATED = 34

USER_REMOVED = 40
USER_RESTORED = 41
USER_2_FACTOR = 42
USER_EMAILED = 43
USER_GDPR_DELETED = 44
USER_SHARE_INDEXING_CHANGED = 45

REINDEX_SHARE = 50
REINDEX_ELASTIC = 51

APPROVE_WITHDRAWAL = 60
REJECT_WITHDRAWAL = 61
REGISTRATION_WITHDRAWN = 62
REGISTRATION_UNWITHDRAWN = 63

PREPRINT_REMOVED = 70
PREPRINT_RESTORED = 71
PREPRINT_RECOVERED = 72

DOI_CREATION_FAILED = 80
DOI_UPDATE_FAILED = 81

MANUAL_ARCHIVE_RESTART = 90

FILE_REMOVED = 100
FILE_VERSION_REMOVED = 101

USER_EXTERNAL_IDENTITY_REMOVED = 102
EXTERNAL_IDENTITY_CONNECTED = 103


def external_identity_connected_log_message(provider, external_id):
    return f'{provider} identity {external_id} connected'


# 102-109 reserved for file actions
REMOVE_GUID = 110
UPDATE_GUID_REDIRECT_URL = 111

def update_admin_log(user_id, object_id, object_repr, message, action_flag=UNKNOWN):
    AdminLogEntry.objects.log_action(
        user_id=user_id,
        content_type_id=None,
        object_id=object_id,
        object_repr=object_repr,
        change_message=message,
        action_flag=action_flag
    )


class AdminLogEntryManager(LogEntryManager):
    pass


class AdminLogEntry(LogEntry):
    primary_identifier_name = 'id'
    def message(self):
        return self.change_message
    message.allow_tags = True

    objects = AdminLogEntryManager()

    class Meta:
        proxy = True
