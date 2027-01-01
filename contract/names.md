# Naming register

`papaia_kit.names` is the binding register of names in the papaia realm and
stack: audiences, exchange scopes, clients, roles, service accounts, core
services and core networks. Every entry names the repository that owns it.
Realm rendering in the core, the realm conformance check and every module read
names from here instead of spelling them on their own.

## Rules

| Kind | Rule | Examples |
|---|---|---|
| Audience of an MCP server | `mcp-<system>` | `mcp-paperless`, `mcp-wiki`, `mcp-probe-<id>` |
| Audience of the personal area of an add-on | `mcp-<system>-me`, next to its tools' `mcp-<system>` | `mcp-espocrm-me` |
| Audience of a module or core service | `papaia-<module>[-<surface>]` | `papaia-studio`, `papaia-studio-me`, `papaia-prefs`, `papaia-audit` |
| Exchange scope | `aud-<audience>`, built only by `exchange_scope` | `aud-mcp-paperless`, `aud-papaia-data`, `aud-flow` |
| Client | `papaia-<module>[-<surface>]`; resource servers `mcp-<system>` (bearer-only unless they read preferences, named like their audience); service account clients `svc-<module>-<purpose>` | `papaia-data-ui`, `papaia-studio-gateway`, `mcp-paperless`, `svc-flow-events` |
| Module role | `<module>-<role>`; `<module>` is one of `studio`, `data`, `flow`, `assist`, `me`, `manager`, `connect`, `prefs`, `work`, `messenger` (`ROLE_MODULES`) | `flow-admin`, `data-reviewer`, `prefs-read` |
| Platform role | `papaia-<role>` | `papaia-auditor`, `papaia-confirm` |
| Service account | `svc-<module>-<purpose>` | `svc-flow-events`, `svc-studio-notify` |
| Core service, core network | `papaia-<name>` | `papaia-replay`, `papaia-docker-gate-net` |

Names consist of lower-case ASCII letters and digits in segments joined by
`-`, start with a letter and are at most 64 characters long; an audience at
most 60, so that its exchange scope fits. The OIDC scopes `openid` and
`offline_access` are registered as they are.

Existing names that predate the rules stay valid because they are registered:
the audiences and clients `flow` and `assist-api`, the clients `flow-engine`,
`flow-console`, `flow-cli`, `assist-gate` and `librechat`, the role `user` and
the service accounts `flow-directory` and `flow-control`. A new name that is not
registered must follow the rule of its kind. A role whose prefix is no known
module (`foo-bar`, `wiki-admin`) is rejected; a new module extends
`ROLE_MODULES` in the same change that registers it.

The register also carries the core person search (security 1.9): the audience
and bearer-only client `papaia-people` with its exchange scope
`aud-papaia-people`, and the service account `svc-papaia-people`. It carries the
client `papaia-kit-testclient`
(owner `papaia-kit`, `test_profile_only = true`). The test client exists only in
the realm of the test profile; the realm sync of the product profile does not
create it, and the realm conformance check of the product profile reports it as
a deviation if it is present (PLT-21-A5).

The register also carries the core chat relay (core ADR 0029): the audience and
the client `papaia-chat-relay` (owner `papaia`, client with token exchange) and
its exchange scope `aud-papaia-chat-relay`, built by `exchange_scope`. The chat
token carries the relay's audience; the relay exchanges it for a token with
exactly the audience of one add-on outside the suite. The register only names
them and grants nothing: the core creates the client, its audience mapper on
`librechat` and its optional scopes only while an add-on is allowed for the
chat, and no pairing names the relay as an audience, so the realm never holds
the scope `aud-papaia-chat-relay`.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `papaia-chat-relay` | audience | `papaia` | – |
| `papaia-chat-relay` | client | `papaia` | yes |
| `aud-papaia-chat-relay` | scope | `papaia` | – |

The register carries the names of the add-on `espocrm`: the audience and
client `mcp-espocrm` of its MCP server (a
[preference reader](#preference-readers)) with the exchange scope
`aud-mcp-espocrm`, built by `exchange_scope`, and the realm roles
`espocrm-user` and `espocrm-admin`.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `mcp-espocrm` | audience | `espocrm-mcp-rbac` | – |
| `mcp-espocrm` | client | `espocrm-mcp-rbac` | no |
| `aud-mcp-espocrm` | scope | `espocrm-mcp-rbac` | – |
| `espocrm-user` | role | `espocrm` | – |
| `espocrm-admin` | role | `espocrm` | – |
| `mcp-espocrm-me` | audience | `espocrm-mcp-rbac` | – |
| `mcp-espocrm-me` | client | `espocrm-mcp-rbac` | no |
| `aud-mcp-espocrm-me` | scope | `espocrm-mcp-rbac` | – |

`mcp-espocrm-me` is the audience of the personal area of the add-on, the entry
of kind `me` (core ADR 0045). The audience and its exchange scope list the module
`espocrm` ([Owner and declaring modules](#owner-and-declaring-modules)): no other
add-on may declare it. Such an entry admits persons only, and the
identity provider then refuses every service token for its audience, so it
cannot share `mcp-espocrm` with the tools, which service accounts reach. One
server may serve both: it runs one check chain per audience, binds the routes of
the personal area to `mcp-espocrm-me` and every other route to `mcp-espocrm`,
and mounts the allow list of each. Modules name the audience of their personal
area `papaia-<module>-me`.

`espocrm-user` works in the CRM through the platform with own rights;
`espocrm-admin` administers the CRM. `espocrm` is no entry of `ROLE_MODULES`:
the two roles are valid because they are registered, any other `espocrm-…`
role is rejected, and the add-on keeps its module name `espocrm` (a prefix in
`ROLE_MODULES` belongs to `papaia-<module>` only).

The register carries the audience `papaia-manager-api` of the Manager's
service API (owner `papaia-manager`): routes other modules call with a service
token or a person's delegated token, such as the upload of one document into
the folder of an ingest job. It is a bearer-only client of the same name with
the exchange scope `aud-papaia-manager-api`, built by `exchange_scope`. The
Manager's own client `papaia-manager` exchanges tokens and stays no audience.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `papaia-manager-api` | audience | `papaia-manager` | – |
| `papaia-manager-api` | client | `papaia-manager` | no |
| `aud-papaia-manager-api` | scope | `papaia-manager` | – |

The register carries the service account `svc-rag-ingest` of the core profile
`rag` (owner `papaia-rag`, the module name the core gives that profile). The
RAG ingester signs in with it at the connection register (`papaia-connect`) and
reads the source credentials of the accounts the account owns; the register
refuses a service client that is not listed here. `papaia-rag` is no
repository: the profile is part of the core, and the owner names the module
that declares the account, so no other module may declare it.

| Name | Kind | Owner |
|---|---|---|
| `svc-rag-ingest` | service account | `papaia-rag` |

The register carries the service account `svc-flow-knowledge` of Flow: a
workflow that reads the knowledge base without a person (a summary of a new
document for a team) runs as it, with the audience of the search server and
the effect read only. It is apart from `svc-flow-events`, so that runs started
by webhooks and schedules reach no documents.

| Name | Kind | Owner |
|---|---|---|
| `svc-flow-knowledge` | service account | `papaia-flow` |

The register carries the service account `svc-flow-mail` of Flow: a workflow
that works on a team mailbox through an add-on (sorting incoming mail, drafting
a reply for the team) runs as it. It is apart from `svc-flow-events` and
`svc-flow-knowledge`, so that runs started by webhooks and schedules reach no
mailbox and a run that reads documents reaches no mail.

| Name | Kind | Owner |
|---|---|---|
| `svc-flow-mail` | service account | `papaia-flow` |

The register carries the names of the core profile `memory` (owner
`papaia-memory`, the module name the core gives that profile): the audience and
bearer-only client `papaia-memory` with the exchange scope
`aud-papaia-memory`, built by `exchange_scope`, and the role `memory-editor`.
Me and the Manager exchange a person's token for the audience. The role keeps
the entries of the company and of teams and shows no memory of a person; it is
not part of `papaia-admin`. `memory` is no entry of `ROLE_MODULES`: any other
`memory-…` role is rejected. As with `papaia-rag`, the owner names the module
that declares the names, not a repository.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `papaia-memory` | audience | `papaia-memory` | – |
| `papaia-memory` | client | `papaia-memory` | no |
| `aud-papaia-memory` | scope | `papaia-memory` | – |
| `memory-editor` | role | `papaia-memory` | – |

The register carries the role `rag-user` of the core profile `rag` (owner
`papaia-rag`): who holds it sees the number of their own documents in the
knowledge base on the start page of the workplace. It grants nothing at the
search server, which keeps to its grant list. `rag` is no entry of
`ROLE_MODULES`: any other `rag-…` role is rejected.

| Name | Kind | Owner |
|---|---|---|
| `rag-user` | role | `papaia-rag` |

The register carries the web search server of the core profile
`web-search-mcp` (owner `papaia-websearch`, the module name the core gives that
profile): the audience and bearer-only client `mcp-websearch` with the exchange
scope `aud-mcp-websearch`, built by `exchange_scope`. Web search for persons of
the workplace goes through it.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `mcp-websearch` | audience | `papaia-websearch` | – |
| `mcp-websearch` | client | `papaia-websearch` | no |
| `aud-mcp-websearch` | scope | `papaia-websearch` | – |

The register carries the names of the module `papaia-messenger`, with the role
prefix `messenger`. `papaia-messenger-gate` is the third holder of delegations,
next to `flow-engine` and `assist-gate`, with the purpose `messenger.start`
([`exposes.md`](exposes.md#delegation)); it signs nobody in and is never an
audience. `papaia-messenger-ui` signs persons in for the pages of the module and
exchanges no token; `papaia-messenger-me` is the audience of its module API.

| Name | Kind | Owner | Token exchange |
|---|---|---|---|
| `papaia-messenger-me` | audience | `papaia-messenger` | – |
| `papaia-messenger-me` | client | `papaia-messenger` | no |
| `aud-papaia-messenger-me` | scope | `papaia-messenger` | – |
| `papaia-messenger-gate` | client | `papaia-messenger` | yes |
| `papaia-messenger-ui` | client | `papaia-messenger` | no |
| `messenger-member` | role | `papaia-messenger` | – |
| `messenger-admin` | role | `papaia-messenger` | – |
| `svc-messenger-connect` | service account | `papaia-messenger` | – |

The register also carries the role `probe-user` of the kit's probe add-on
(owner `probe`, `test_profile_only = true`). A role of a platform module that is
not registered is never created: the core's realm sync stops at it, and
`papaia-kit conformance manifest` reports it ([`conformance.md`](conformance.md)).
An add-on from another catalog brings its own roles through the layers below
([Names outside the platform register](#names-outside-the-platform-register)).

A client with token exchange is never an audience. The named exceptions are the
chain holder `papaia-data`, the core chat relay `papaia-chat-relay` and the
[preference readers](#preference-readers) once their pairing is set up.
`papaia-data-ui`, `flow-console`, `flow-engine` and the other exchanging clients
are therefore rejected as audiences and as the audience part of an exchange
scope.

### Preference readers

A tool server receives the person's token and needs the person's language. The
register marks such a resource client with `prefs_reader` (core ADR 0046):
`mcp-espocrm` and `mcp-paperless`. `papaia-kit names list` prints the property
for every entry. The property stands on the client of the audience
`mcp-<system>` only; it is not `token_exchange`: the client stays an audience,
keeps its exchange scope and its pairings.

It allows one exchange, and only once the core has set it up: a token the
server received for its own audience is exchanged for `papaia-prefs`, whose
allow list releases the client for reading only. The exchange client of the kit takes
`downstream=("papaia-prefs",)` for such a client and no other declaration
([`exchange.md`](exchange.md)); the realm suite admits the client only with the
settings of [`conformance.md`](conformance.md#realm). Without a confirmed
pairing with `prefs` the client has no token exchange and the realm refuses the
request.

## Owner and declaring modules

`owner` is the repository accountable for a name. A module declares names in its
manifest (`exposes[].roles`, `service_accounts[]`, its audience), and by default
only the module named like the owner may declare a registered name. Where the
module names differ from the repository, the entry lists the modules that may
declare it in `modules`; `owner` stays the repository.

| Entry | `modules` | May declare |
|---|---|---|
| without `modules` | empty | the module named like `owner` (`papaia-flow` for `flow-admin`) |
| with `modules` | module names | exactly the listed modules; a module named like `owner` only when listed |

The Paperless add-ons `paperless` and `paperless-connect` serve the audience
`mcp-paperless` of the repository `paperless-mcp-rbac`. Both may declare its two
roles:

| Name | Kind | Owner | Modules |
|---|---|---|---|
| `paperless-user` | role | `paperless-mcp-rbac` | `paperless`, `paperless-connect` |
| `paperless-admin` | role | `paperless-mcp-rbac` | `paperless`, `paperless-connect` |

`paperless-user` works in the archive through the platform with own rights;
`paperless-admin` administers the archive and, by the `-admin` convention, is
part of `papaia-admin`. `paperless` is no entry of `ROLE_MODULES`: the roles are
valid because they are registered, and the add-ons keep their own module names.
The audience `mcp-paperless`, its client and its exchange scope list no modules.
The audience `mcp-espocrm-me` and its exchange scope list `espocrm`.

`Entry.modules` is a `frozenset` of module names (`^[a-z][a-z0-9]*(-[a-z0-9]+)*$`)
and `Entry.declarers` the modules sorted, or `(owner,)` without them.
`declarers(name, kind)` returns them for a registered name and `None` for any
other; `may_declare(module, name, kind)` answers for one module. An exchange
scope carries the `modules` of its audience. The core's realm sync refuses a
role, service account or client declared by a module outside `declarers`, and
`addon install` an audience whose entry gives it to another module. The manifest
check (`papaia-kit conformance manifest`) refuses such a role or service account
too and keeps the prefix rule (`<module>-<role>`, `svc-<module>-<purpose>`) for
names without `modules`; it refuses an audience of `exposes` whose entry lists
`modules` without the declaring module. `papaia-kit names list` prints `modules`
for every entry.

## Removed names

| Removed | Use instead |
|---|---|
| `data` | `papaia-data` |
| `aud-data` | `aud-papaia-data` |
| `wiki-mcp` | `mcp-wiki` |
| `aud-wiki-mcp` | `aud-mcp-wiki` |
| `aud-studio` | `aud-papaia-studio` |
| `papaia-flow-console` | `flow-console` |
| `svc-<module>-prefs` | `svc-<module>-notify` |
| scope `flow` | `aud-flow` |
| `papaia-connections` | `papaia-connect` |
| `aud-papaia-connections` | `aud-papaia-connect` |
| `connections-admin` | `connect-admin` |

Validation rejects a removed name with an `InvalidName` error whose
`successor` attribute and message name the replacement. The hint always names a
valid name: a scope `aud-<x>` whose audience was replaced by a client that is
never an audience (`aud-papaia-flow-console`) is rejected without a successor.

`wiki-mcp` and `aud-wiki-mcp` have a transition until the end of stage 1
(RE-10, `Removed.until_stage = 1`). `validate` rejects them in every stage, so
no new code uses them. The realm sync and the realm conformance check may keep
the old objects next to `mcp-wiki` while `transitional(name, kind, stage)`
returns the entry, that is in stages 0 and 1; from stage 2 on they are
deviations.

## Keycloak built-in objects

`BUILTIN` lists the objects Keycloak creates in every realm, each with owner
`papaia` and the purpose prefix `built-in, not managed`:

- client scopes `acr`, `address`, `basic`, `email`, `microprofile-jwt`,
  `organization`, `phone`, `profile`, `role_list`, `roles`, `service_account`,
  `web-origins`
- realm roles `offline_access`, `uma_authorization`, `default-roles-papaia`
- clients `account`, `account-console`, `admin-cli`, `broker`,
  `realm-management`, `security-admin-console`

The scope `offline_access` is a built-in scope as well, but it is a registered
scope because the stack grants it on purpose. A realm comparison accepts an
object when `lookup(name, kind)` or `builtin(name, kind)` finds it; built-in
objects are never names to create, and `validate` does not accept them.

## Exchange scope

```python
from papaia_kit.names import exchange_scope

scope = exchange_scope("papaia-studio")  # "aud-papaia-studio"
```

`exchange_scope` takes exactly one audience as a string; a list, set or tuple
is a `TypeError`, so a token request can never ask for two audiences. It is the
only supported way to build `aud-<audience>`; code must not concatenate the
prefix itself. Code that only reads scope names, such as a realm check, tells
an exchange scope by its form with `has_exchange_prefix(name)` instead of
holding the prefix itself.

## Names outside the platform register

The register above lists the names of the core, the platform modules and the
first-party add-ons. Add-ons from other catalogs bring their own names in two
further layers (ADR 0049 of the core); `papaia_kit.names.layers` reads and checks
them. `lookup` and `validate` never read these layers.

- A **catalog register** ships with a catalog as `names.yaml` (format
  `papaia.catalog-names/1`): `publisher`, `contact`, a positive `serial`, the
  `namespaces` the catalog claims and its `entries` (`name`, `kind`, `owner`,
  optional `purpose` and `modules`). Every owner, every module in `modules` and
  every name lies in the register's own namespaces; anything else refuses the
  register as a whole. `accepts_update` refuses a lower serial, a change without
  a higher serial, and reports a change of namespaces for a new confirmation.
- The **installation register** `names-installation.json` (format
  `papaia.names-installation/1`) holds the names an installation confirmed:
  `name`, `kind`, `owner` (the add-on's module), `namespace`, `layer` (`catalog`
  or `addon`), `catalog`, `ref`, `content` (commit or `sha256:` hash) and
  `confirmation` (`sha256:` hash). In layer `addon` the namespace is the owner.

Only roles, service accounts and audiences can be named outside the platform
register, each carrying its namespace `<ns>`:

| Kind | Rule |
|---|---|
| role | `<ns>-<role>` |
| service account | `svc-<ns>-<purpose>` |
| audience | `mcp-<ns>` or `mcp-<ns>-<surface>`; its exchange scope comes from `exchange_scope` |

A namespace is a module name that does not start with `papaia`, `svc`, `mcp` or
`aud`, and does not overlap a module of the platform register or a name the
caller reserves (components of the compatibility matrix, the core's profile
modules, namespaces of other catalogs and add-ons, tombstones). Two names
overlap at a hyphen boundary: `acme` overlaps `acme-crm`, not `acmecrm`. Neither
layer has a field for token exchange, chain holders or test-profile names, and
neither may use a name of the platform register. A service account of an
installed add-on holds only its module's roles and `prefs-read`.

The manifest check accepts an unregistered role of an add-on if it follows the
rule for the add-on's own module as namespace; collisions with other catalogs
are checked when the add-on is installed.

## Person identifier

The person identifier is `sub`. `person_id` equals `sub` for persons and is
absent for service accounts. `person_id(claims)` applies this rule to verified
token claims: it returns `sub` for a person token and `None` for a service
account token (no session id `sid`, or `azp` is a service account). It rejects a
`person_id` claim that differs from `sub`, a service account token that carries
`person_id` or a session id, a token without `sid` whose `azp` is a registered
client that is not a service account (a person client never issues such a
token; this points to a misconfiguration such as lightweight tokens), and a
missing or malformed `sub`.

## Command line

```sh
uv run --locked papaia-kit names list                      # the register as JSON
uv run --locked papaia-kit names list --kind service-account
uv run --locked papaia-kit names check --kind audience mcp-wiki flow
uv run --locked papaia-kit names scope papaia-studio       # prints aud-papaia-studio
uv run --locked papaia-kit names check --kind client papaia-chat-relay
```

`names check` exits with 1 and names the successor of every rejected name.
