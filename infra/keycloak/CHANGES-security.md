# Realm changes for account security (recovery codes, two-step sign-in, passkeys, sign-in alerts)

`agora-realm.json` already has these changes for a fresh import. A running server only takes admin-API changes, so apply
the steps below there. **None of this has been run against a real Keycloak**: written for Keycloak 26.8.2 from the docs
(recovery codes are fully supported since 26.3, passkeys in the passwordless policy since 26.4). Try it on a copy first.

What stays the same: browser flow alias `agora-browser`; identity providers `orcid`, `google`, `apple`; staff (admin,
moderator) still REQUIRE a passkey/security key or an authenticator app (`agora-staff-*` flows untouched, no recovery
codes there: a staff member who loses their factor is reset by another admin). Member two-step sign-in stays OPTIONAL: a
member with nothing configured signs in with a password only (the e2e walks rely on that).

## 0. Admin session

```sh
KC=/opt/keycloak/bin/kcadm.sh
$KC config credentials --server http://localhost:8080 --realm master --user "$KC_ADMIN_USER" --password "$KC_ADMIN_PASSWORD"
R=agora
```

Raw REST equivalent: get a token from `/realms/master/protocol/openid-connect/token` (admin-cli), then call the
`/admin/realms/agora/...` paths named below with `Authorization: Bearer <token>`.

## 1. Member two-step subflow: app, security key or recovery code (conditional: only when configured)

The subflow `agora-member-otp` (inside `agora-browser forms`) keeps its three conditions (`conditional-user-configured`,
not admin, not moderator). Its OTP step changes from REQUIRED to ALTERNATIVE and two ALTERNATIVEs are added.
`conditional-user-configured` is true when at least one ALTERNATIVE is configured for the user, so members with none
are never prompted.

```sh
# list executions (REST: GET /admin/realms/agora/authentication/flows/agora-member-otp/executions)
$KC get authentication/flows/agora-member-otp/executions -r $R --fields id,providerId,requirement

# OTP form -> ALTERNATIVE (REST: PUT same path, body {"id": "<otp execution id>", "requirement": "ALTERNATIVE"})
OTP_ID=$($KC get authentication/flows/agora-member-otp/executions -r $R | jq -r '.[]|select(.providerId=="auth-otp-form").id')
$KC update authentication/flows/agora-member-otp/executions -r $R -b "{\"id\":\"$OTP_ID\",\"requirement\":\"ALTERNATIVE\"}"

# add security key and recovery code steps
# (REST: POST /admin/realms/agora/authentication/flows/agora-member-otp/executions/execution {"provider": "..."})
for P in webauthn-authenticator auth-recovery-authn-code-form; do
  $KC create authentication/flows/agora-member-otp/executions/execution -r $R -s provider=$P
  ID=$($KC get authentication/flows/agora-member-otp/executions -r $R | jq -r ".[]|select(.providerId==\"$P\").id")
  $KC update authentication/flows/agora-member-otp/executions -r $R -b "{\"id\":\"$ID\",\"requirement\":\"ALTERNATIVE\"}"
done
```

Expected order: conditional-user-configured, not-admin, not-moderator (REQUIRED), then OTP form, WebAuthn
authenticator, Recovery Authentication Code Form (ALTERNATIVE). Use `.../executions/{id}/raise-priority` if needed.

## 2. Required actions (what the "Set up" buttons start via `kc_action`)

```sh
# REST: POST /admin/realms/agora/authentication/register-required-action {"providerId": "...", "name": "..."}
$KC create authentication/register-required-action -r $R -s providerId=webauthn-register-passwordless -s "name=Webauthn Register Passwordless"
$KC create authentication/register-required-action -r $R -s providerId=CONFIGURE_RECOVERY_AUTHN_CODES -s "name=Recovery Authentication Codes"
# (a 409 means it is already registered; fine)
# REST: PUT /admin/realms/agora/authentication/required-actions/<alias> {..., "enabled": true, "defaultAction": false}
for A in CONFIGURE_TOTP webauthn-register webauthn-register-passwordless CONFIGURE_RECOVERY_AUTHN_CODES UPDATE_PASSWORD; do
  $KC update authentication/required-actions/$A -r $R -s enabled=true -s defaultAction=false
done
```

Optional (console, Authentication > Required actions > Configure OTP > settings): turn on the switch that also asks for
recovery codes right after an authenticator app is set up. Its config key was not checked, so it is not scripted here.
Note: a member who sets up recovery codes but no app or key is asked for a recovery code at each sign-in (the
conditional sees a configured factor). The web page therefore only offers recovery codes once two-step sign-in is on.

## 3. Passkeys (passwordless WebAuthn policy)

```sh
# REST: PUT /admin/realms/agora with this partial body
$KC update realms/$R -b '{
  "webAuthnPolicyPasswordlessRpEntityName": "Agora",
  "webAuthnPolicyPasswordlessSignatureAlgorithms": ["ES256", "RS256"],
  "webAuthnPolicyPasswordlessUserVerificationRequirement": "required",
  "webAuthnPolicyPasswordlessRequireResidentKey": "Yes",
  "webAuthnPolicyPasswordlessAttestationConveyancePreference": "none",
  "webAuthnPolicyPasswordlessAvoidSameAuthenticatorRegister": true,
  "webAuthnPolicyPasswordlessPasskeysEnabled": true }'
```

`webAuthnPolicyPasswordlessPasskeysEnabled` follows the naming of the other policy fields (`WebAuthnPolicy.passkeysEnabled`)
[UNVERIFIED name; if the PUT ignores it, switch on "Enable Passkeys" in Authentication > Policies > Webauthn Passwordless
Policy]. With it on, the username/password form offers "Sign in with passkey". Passkeys are not a member second factor
here (the WebAuthn step in step 1 checks only security keys), so adding a passkey never forces a prompt. Staff signing
in with a passkey still pass `agora-staff-*` (REQUIRED). Optional later: Keycloak's "Condition - credential" can skip
member two-step after a passkey sign-in; not added (config keys not checked).

## 4. Sign-in and credential events (for sign-in alerts)

`enabledEventTypes` replaces the whole list, so send all of it. Expiration drops from 30 to 7 days (least data).

```sh
# REST: PUT /admin/realms/agora/events/config {...}  (kcadm: update events/config)
$KC update events/config -r $R -b '{
  "eventsEnabled": true, "eventsExpiration": 604800,
  "eventsListeners": ["jboss-logging"],
  "enabledEventTypes": ["REGISTER","LOGIN","LOGIN_ERROR","UPDATE_EMAIL","VERIFY_EMAIL","DELETE_ACCOUNT","UPDATE_PROFILE",
    "IDENTITY_PROVIDER_LINK_ACCOUNT","UPDATE_TOTP","REMOVE_TOTP","UPDATE_CREDENTIAL","REMOVE_CREDENTIAL","UPDATE_PASSWORD"] }'
```

Routing: the realm has no webhook listener yet (only `jboss-logging`; see README "Events webhook"). Once the webhook SPI
is installed, add its provider id to `eventsListeners` above (keep `jboss-logging`); REGISTER and these events then go
to `POST /v1/account/keycloak/events` together. Listeners receive every event; `enabledEventTypes` only picks what is
stored. Until then no sign-in alerts are sent (the API still works; it just never hears about sign-ins).
The webhook must not forward more than the event JSON; the API keeps only a coarse browser/OS and a salted hash of the
IP /24 (IPv4) or /48 (IPv6).

## 5. Service-account client for the API (sessions list, sign out, credential status)

```sh
$KC create clients -r $R -b '{"clientId":"agora-security","name":"Agora API: account security (service account)",
  "enabled":true,"publicClient":false,"standardFlowEnabled":false,"directAccessGrantsEnabled":false,
  "serviceAccountsEnabled":true,"secret":"'"$KC_AGORA_SECURITY_CLIENT_SECRET"'"}'
$KC add-roles -r $R --uusername service-account-agora-security --cclientid realm-management --rolename view-users --rolename manage-users
# REST: GET /clients?clientId=agora-security -> id; GET /clients/{id}/service-account-user -> user id;
#       GET /clients?clientId=realm-management -> rm id; GET /clients/{rm id}/roles/view-users (and manage-users);
#       POST /users/{user id}/role-mappings/clients/{rm id} [role reps]
```

`manage-users` is needed to end sessions (`DELETE /admin/realms/agora/sessions/{id}`, `POST /users/{id}/logout`); it
is broad, so keep the secret only in the API's env. API env: `AGORA_KEYCLOAK_ADMIN_URL=http://keycloak:8080`,
`AGORA_KEYCLOAK_ADMIN_REALM=agora`, `AGORA_KEYCLOAK_ADMIN_CLIENT_ID=agora-security`,
`AGORA_KEYCLOAK_ADMIN_CLIENT_SECRET=<same secret>`. Unset URL = the API uses its in-memory fake.

## 6. Check

1. Fresh member, password only: signs in with no second prompt.
2. Member sets up an authenticator app (Settings > Security > Set up): next sign-in asks for the code, with "Try another
   way" offering a recovery code once codes are set.
3. Admin and moderator test accounts: still must present passkey/security key or app code.
4. `GET /v1/security/overview` lists the credentials; a sign-in from a new browser creates a "New sign-in" notification.

## If the admin API refuses the agora-security token (401)

Seen on the test server (2026-12-07): `agora-security` gets a token, but every `/admin/realms/agora/...` call returns 401,
while a master-realm admin token works. Before switching, capture the reason: decode the token (check `sub`, `azp`,
`iss`, `typ`) and run Keycloak with `--log-level=INFO,org.keycloak.services:DEBUG` for one failing call.

Fallback that avoids the realm's own service-account token: a confidential client in the **master** realm whose
service account holds only the agora realm's management roles (`view-users`, `manage-users` on the master-realm
client `agora-realm`).

```bash
kc() { /opt/keycloak/bin/kcadm.sh "$@"; }
kc create clients -r master -s clientId=agora-security-admin -s publicClient=false -s serviceAccountsEnabled=true \
  -s standardFlowEnabled=false -s directAccessGrantsEnabled=false -s secret="$KC_AGORA_SECURITY_CLIENT_SECRET"
kc add-roles -r master --uusername service-account-agora-security-admin --cclientid agora-realm \
  --rolename view-users --rolename manage-users
```

Then set `AGORA_KEYCLOAK_ADMIN_TOKEN_REALM=master` and `AGORA_KEYCLOAK_ADMIN_CLIENT_ID=agora-security-admin`
(the admin calls still target `AGORA_KEYCLOAK_ADMIN_REALM`, default `agora`).
