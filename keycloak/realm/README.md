# Production realm

The appliance's Keycloak realm, built from suveryn-core's development realm (suveryn-tracker#16).
One source: [`suveryn-realm.json`](https://github.com/suveryn/suveryn-core/blob/main/packages/api-gateway/keycloak/suveryn-realm.json)
in suveryn-core defines the client, its flow, the roles and the brute-force rules; the production password's least length is the web setup's (below).
`build_realm.py` takes it at the commit in `realm-lock.json` (checked by SHA-256) and lays the
production settings over it.

```bash
python3 keycloak/realm/build_realm.py --public-url https://suveryn.office.example --out /root/suveryn-realm
kc.sh import --file /root/suveryn-realm/suveryn-realm.json   # or the admin console; then delete the file
```

It writes two files, both 0600 and git-ignored here:

- `suveryn-realm.json`: to import once, then delete, because it holds the client secret (and, with
  `--administrator FILE`, the office's administrator from the web setup);
- `gateway-oidc.env`: `SUVERYN_OIDC_ISSUER`, `SUVERYN_OIDC_CLIENT_ID`, `SUVERYN_OIDC_CLIENT_SECRET` and
  `SUVERYN_PUBLIC_URL` for the gateway's environment file; and, when suveryn-core's realm has the
  `suveryn-directory` client (cases, suveryn-tracker#10), `SUVERYN_DIRECTORY_CLIENT_ID` and a fresh
  `SUVERYN_DIRECTORY_CLIENT_SECRET` for it.

The `suveryn-directory` client is the gateway's read-only view of the office's accounts, so a case's
manager can add colleagues by name, and to know who administers (the badge on their avatar, suveryn-core
`docs/design/avatars.md`): a service account whose only roles are `view-users` and `view-realm`, both
read-only, no sign-in flow, no redirect URIs. The build refuses a realm where that service account has any other role,
where the chat client has a service account, or where the directory client could sign in.

A client's scope (`clientScopeMappings`) may carry the directory's two roles, and for the chat client Keycloak's own
`account` role `manage-account`: with it the gateway keeps a person's interface language on their account (Keycloak's
`locale`) with their own token, through Keycloak's account API (suveryn-tracker#128). The build refuses any other
mapping. Every account holds `manage-account` through the realm's default role, `default-roles-suveryn`, which Keycloak
gives every account it creates (Administration › Users) but an account in an imported file only when the file names
it: the web setup's administrator does.

## What production changes

| Setting | Development | Production | Why |
|---|---|---|---|
| `sslRequired` | `external` | `all` | `external` lets private addresses use plain HTTP, which in an office means every workstation |
| Sign-in events | off | on, kept 180 days | Failed sign-ins, lock-outs and logins can be investigated; username, IP and time only |
| Admin events | off | on, kept 180 days, no details | Who changed which user, role or client; not the changed data itself |
| Redirect, base and logout URLs | `http://localhost:5173/…` | exactly `<public-url>/…` | No wildcards: a wildcard lets a crafted link send the sign-in code elsewhere |
| Themes | Keycloak's | `suveryn` (login, account, email) | This repository's [theme](../theme/README.md) |
| Client secrets | none in the file | new random ones per build (`suveryn-chat`, and `suveryn-directory` when present) | Rotation: build again and re-import the clients |
| Password policy | at least 12 characters, not the user name or email | at least the web setup's least length (`password_min` in suveryn-core's `setup-limits.json`, pinned beside the realm in `realm-lock.json`), not the user name or email | The web setup's rule for the administrator (#37), for every account; the screen and the setup service read the same file (#163). The leaked-password list (`passwordBlacklist`) joins once it is on the appliance |
| The `suveryn-admin` role | as suveryn-core's realm | the same, checked: it may carry `manage-users`, `view-users`, `view-realm`, `view-events` and `manage-realm` (realm-management) and nothing more, and no other realm role may carry any | Administration › Users manages the accounts with the administrator's own token, and Settings' two-step sign-in for everyone changes the browser flow (`manage-realm`, decision, 30 October 2026; it also lets the administrator change the realm's other settings) (suveryn-core `keycloak/README.md`): no extra client or secret, and the admin events name the administrator. |
| The office's administrator | none | with `--administrator FILE` (`{name, email, password}`, from the web setup): signs in with the email address; realm role `suveryn-admin` and user management in the admin console (`manage-users`, `view-users`, `query-users`, `query-groups`); through `suveryn-admin` also `manage-realm`, for the two-step setting | Made by the realm import, so no password passes through Keycloak's admin API. The file holds only a pbkdf2-sha512 hash (210,000 iterations), which Keycloak 26 reads; checked by signing in with Keycloak 26.8 |

Everything else comes unchanged from the development realm:

- the authorisation-code flow with PKCE S256 only;
- no password grant;
- brute-force protection;
- no self-registration and no external identity providers.

`build_realm.py` refuses to build if the development realm ever loses one of these, or the password
policy drops below the web setup's least length.

Event retention is 180 days, decided on 2026-10-11. Long enough to investigate an incident found months later, short enough for data minimisation. Keycloak deletes older events itself: sign-in events through the realm's `eventsExpiration`, admin events through its `adminEventsExpiration` attribute, which Keycloak 26.8's event store reads. Keycloak's own log (the `jboss-logging` listener) goes to the journal, whose retention the appliance sets.

## Keycloak itself

[`../keycloak.conf.example`](../keycloak.conf.example) is the production configuration:

- a fixed `hostname` (`https://<office>/idp`), so issuer and redirects never come from request headers;
- `proxy-headers=xforwarded` behind the appliance's TLS proxy, listening on loopback only;
- PostgreSQL, with the password from the environment, never from the file;
- health checks on, metrics off.

[`../quarkus.properties`](../quarkus.properties) holds the one setting keycloak.conf has no option for: a pooled database connection is checked before use (`quarkus.datasource.jdbc.validate-on-borrow`), so that after PostgreSQL restarts the first sign-in doesn't fail on a dead connection (found by suveryn-core's end-to-end lifecycle scenarios, 2 November 2026). Provisioning copies it beside keycloak.conf.

With `sslRequired: all`, the gateway must reach Keycloak through its public https URL. That is the issuer in `gateway-oidc.env`. The appliance must therefore resolve its own name to itself. Plain http to the realm is refused (checked: 403).

## Tested

**Tests** (`python3 -m pytest keycloak/realm/tests`, with a suveryn-core checkout next to this one):

- the overrides are applied;
- everything else equals the development realm;
- weakened development realms are refused;
- the public URL must be plain https;
- each build gets a new secret, written 0600;
- the built files can't be committed.

**Imported into Keycloak 26.8.0** on the dev pod as a temporary realm, read back through the admin API, then deleted (2026-10-11):

- every setting above arrived as intended, including the client's exact URLs, PKCE S256 and the admin-events expiry;
- http requests to the realm were refused.

**Started in production mode on every pull request** ([`../tests`](../tests/test_live.py)): the pinned Keycloak with `keycloak.conf.example`, this realm imported, and the administrator signed in.
