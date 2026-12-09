# Harness only (run by bootstrap.sh inside the Zulip container with `manage.py shell`): idempotently creates the
# bridge bot of the root-domain "Agora" organization as a realm administrator who may create users, plus a human
# organization OWNER (the provisioner) for the endpoints Zulip refuses to bots (/bots) and for the realm safety
# settings only owners may change (bridge/realm_policy.py), and prints BOT_EMAIL, BOT_KEY, ADMIN_EMAIL,
# ADMIN_KEY on stdout. Throwaway data; never run against a real server.
from zerver.actions.create_user import do_create_user
from zerver.actions.users import do_change_can_create_users, do_change_user_role
from zerver.models import UserProfile
from zerver.models.realms import get_realm

realm = get_realm("")
owner = UserProfile.objects.get(realm=realm, delivery_email="owner@agora-test.example")
email = "agora-bridge-bot@zulip.local"
bot = UserProfile.objects.filter(realm=realm, delivery_email=email).first()
if bot is None:
    bot = do_create_user(email, None, realm, "Agora Bridge", bot_type=UserProfile.DEFAULT_BOT,
                         bot_owner=owner, acting_user=owner)
if bot.role != UserProfile.ROLE_REALM_ADMINISTRATOR:
    do_change_user_role(bot, UserProfile.ROLE_REALM_ADMINISTRATOR, acting_user=owner)
if not bot.can_create_users:
    do_change_can_create_users(bot, True)
print(f"BOT_EMAIL={bot.delivery_email}")
print(f"BOT_KEY={bot.api_key}")

admin_email = "agora-provisioner@agora-test.example"
admin = UserProfile.objects.filter(realm=realm, delivery_email=admin_email).first()
if admin is None:
    admin = do_create_user(admin_email, None, realm, "Agora Provisioner",
                           role=UserProfile.ROLE_REALM_OWNER, acting_user=owner)
if admin.role != UserProfile.ROLE_REALM_OWNER:
    do_change_user_role(admin, UserProfile.ROLE_REALM_OWNER, acting_user=owner)
print(f"ADMIN_EMAIL={admin.delivery_email}")
print(f"ADMIN_KEY={admin.api_key}")
