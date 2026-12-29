import blinker

signals = blinker.Namespace()
user_registered = signals.signal('user-registered')
user_confirmed = signals.signal('user-confirmed')
user_email_removed = signals.signal('user-email-removed')
user_account_merged = signals.signal('user-account-merged')

unconfirmed_user_created = signals.signal('unconfirmed-user-created')
