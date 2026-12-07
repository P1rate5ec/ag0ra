# Harness only, run with `manage.py shell` inside the chat engine container by mail-check.sh: makes the engine send the
# member-facing e-mails that need a server-side trigger, through its own code paths and SMTP settings.
# `manage.py shell` takes no arguments: mail-check.sh fills in __MEMBER__ and __MESSAGE_ID__ before piping this in.
from django.test import RequestFactory

from zerver.actions.users import do_send_password_reset_email
from zerver.lib.email_notifications import MissedMessageData, handle_missedmessage_emails
from zerver.models import UserProfile
from zerver.models.realms import get_realm
from zerver.signals import email_on_new_login

realm = get_realm("")
member = UserProfile.objects.get(realm=realm, delivery_email="__MEMBER__")
# 1. password reset (the same call the reset form makes; the edge keeps the form itself away from members)
do_send_password_reset_email(member.delivery_email, realm, member)
print("TRIGGERED password_reset")
# 2. new-login notice (as on a sign-in from a new browser)
member.enable_login_emails = True
member.save(update_fields=["enable_login_emails"])
req = RequestFactory().get("/", HTTP_USER_AGENT="Mozilla/5.0 (X11; Linux x86_64) Firefox/140.0", REMOTE_ADDR="127.0.0.1")
email_on_new_login(sender=None, user=member, request=req)
print("TRIGGERED notify_new_login")
# 3. missed-message notification for the direct message mail-check.sh sent just before
member.enable_offline_email_notifications = True
member.save(update_fields=["enable_offline_email_notifications"])
handle_missedmessage_emails(member.id, {__MESSAGE_ID__: MissedMessageData(trigger="direct_message")})
print("TRIGGERED missed_message")
