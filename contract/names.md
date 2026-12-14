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
| Audience of a module or core service | `papaia-<module>[-<surface>]` | `papaia-studio`, `papaia-studio-me`, `papaia-prefs`, `papaia-audit` |
| Exchange scope | `aud-<audience>`, built only by `exchange_scope` | `aud-mcp-paperless`, `aud-papaia-data`, `aud-flow` |
| Client | `papaia-<module>[-<surface>]`; resource servers `mcp-<system>` (bearer-only, named like their audience); service account clients `svc-<module>-<purpose>` | `papaia-data-ui`, `papaia-studio-gateway`, `mcp-paperless`, `svc-flow-events` |
| Module role | `<module>-<role>`; `<module>` is one of `studio`, `data`, `flow`, `assist`, `me`, `manager`, `connect`, `prefs`, `work` (`ROLE_MODULES`) | `flow-admin`, `data-reviewer`, `prefs-read` |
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

The register carries the module roles of the add-on `paperless`:
`paperless-member` and `paperless-admin`, which the realm sync creates and puts
on the name list of the add-on's gate, and which `ui[].visible_for_roles` of its
interface names. It also carries the role `probe-user` of the kit's probe
add-on (owner `probe`, `test_profile_only = true`).

| Name | Kind | Owner | Test profile only |
|---|---|---|---|
| `paperless-member` | role | `paperless` | no |
| `paperless-admin` | role | `paperless` | no |
| `probe-user` | role | `probe` | yes |

`paperless-member` uses the archive through its tools with own rights;
`paperless-admin` does the same, and Paperless itself grants the administration
rights. `paperless` is no entry of `ROLE_MODULES`: the two roles are valid
because they are registered, any other `paperless-…` role is rejected, and the
add-on keeps its module name `paperless` (a prefix in `ROLE_MODULES` belongs to
`papaia-<module>` only). A module role that is not registered is never created:
the core's realm sync stops at it, and `papaia-kit conformance manifest` reports
it ([`conformance.md`](conformance.md)).

A client with token exchange is never an audience. The named exceptions are the
chain holder `papaia-data` and the core chat relay `papaia-chat-relay`.
`papaia-data-ui`, `flow-console`, `flow-engine` and the other exchanging clients
are therefore rejected as audiences and as the audience part of an exchange
scope.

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
