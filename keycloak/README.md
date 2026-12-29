# Keycloak

Keycloak, the appliance's sign-in: its configuration, the production realm and the sūveryn theme,
installed by [`suveryn-provision`](../provision/README.md).

| File | What |
|---|---|
| [`keycloak.conf.example`](keycloak.conf.example) | Keycloak's production configuration, copied as `conf/keycloak.conf` |
| [`quarkus.properties`](quarkus.properties) | The one setting `keycloak.conf` has no option for: a pooled database connection is checked before use |
| [`realm/`](realm/README.md) | The production realm, built from suveryn-core's development realm |
| [`theme/`](theme/README.md) | The sūveryn theme: login pages, account console and emails |
| [`distribution.py`](distribution.py) | The pinned Keycloak (`provision/versions.json`), downloaded and checked, for the live test and the screenshots |
| [`tests/`](tests/test_live.py) | The live test: a real Keycloak, set up as provisioning sets it up |
| [`conftest.py`](conftest.py) | With `SUVERYN_REQUIRE_KEYCLOAK`, a Keycloak test that skips fails |

## The live test

`tests/test_live.py` starts the Keycloak that `provision/versions.json` pins, the way `suveryn-provision`
does: `keycloak.conf.example` and `quarkus.properties` as they are, the built theme, `kc.sh build`, the
production realm with an administrator, `kc.sh import`, `kc.sh start --optimized`. It then stands where the
reverse proxy stands and checks that:

- the sign-in page is ours in Dutch, French and English (our words, logo and stylesheet);
- a wrong password signs nobody in;
- the administrator signs in end to end: the page, the password, the code, the tokens;
- two-step sign-in is set up on our page, with a wrong code first, and then used to sign in.

It needs Java 21, the built theme, a suveryn-core with the pinned commit (`SUVERYN_CORE`), and an empty
PostgreSQL database `keycloak` owned by a role `keycloak`, on `127.0.0.1:5432` as on the appliance:

```bash
uv run keycloak/theme/build_theme.py
sudo -u postgres psql -c "create role keycloak login password 'only-for-this-test'" -c "create database keycloak owner keycloak"
SUVERYN_TEST_KEYCLOAK_DB_PASSWORD=only-for-this-test python3 -m pytest keycloak/tests
```

`SUVERYN_TEST_KEYCLOAK_DB_URL` names a database elsewhere (a JDBC address). Without any of these the test
skips. CI runs it on every pull request (the `keycloak` job) with `SUVERYN_REQUIRE_KEYCLOAK`, which makes
every skip under `keycloak/` a failure ([`conftest.py`](conftest.py)): a skip stays green
(suveryn-tracker#223). Not covered: the eight pages one by one
([`theme/screenshots`](theme/screenshots/README.md)), and the password minimum as Keycloak enforces it.
