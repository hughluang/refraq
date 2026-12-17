# refraq

<a href="docs/business-branding.md#5-visual-assets"><img align="right" src="backend/admin/branding/seeds/logo.svg" width="96" height="96" alt="Refraq Aperture logo"></a>

**Refraq** is a **Data Product Integration Platform**. It brings data from separate business systems together so teams can publish, govern, and reuse data products across the organization.

For example, a team can publish a Customer entity once. Applications can read it through the Entity Data API, and analysts can query it through Entity MCP. The same access rules determine which records and fields each caller can see.

## Core Capabilities

### Data Product Capabilities

- Integrate data from distributed enterprise source systems into consistent internal data products
- Support shared business entities and consumer-facing delivery layers for different use cases
- Enable governed, reusable, and auditable data consumption across internal teams

### Metadata Foundation

Teams can discover and interpret source data before using it in a product:

- Sources (embedded reachability for database kinds) and structure Jobs
- Catalog structure, semantics, joins, and controlled read-only query
- Metadata MCP tools for catalog discovery, semantics, joins, and controlled queries

### Management Foundation

These are the enabling capabilities required to operate the platform in a controlled environment:

- Users (people), accounts, and login
- Sessions and authenticated state
- Configurable roles and a fixed permission catalog
- Personal access tokens (User PATs) and OAuth delegation for applications acting on behalf of a user

## Management Console

Choose a workspace in the sidebar, then use the horizontal links to switch modules. Each workspace opens the first module you can list. Workbench opens the dashboard at `/console`. The other workspaces are organized into three sections:

| Section | Workspaces |
| --- | --- |
| Data products | Data access, Business entities, Data channels |
| Governance & operations | Asset governance, Monitoring & jobs |
| Platform | Integration resources, Identity & access, Platform management |

Open the global MCP utility at `/console/mcp` from the top bar for connection details. Use the account menu to manage your profile and personal access tokens in Account Center. See the [Console navigation guide](docs/business-management-console.md) for module placement and permissions.

## External Access

Use the same site origin for HTTP APIs and MCP. Choose the endpoint for the operation:

| Interface | Public path | OAuth resource |
| --- | --- | --- |
| [General API](docs/api-contracts-entity.md) for Entity definitions and lifecycle | `/api/entities` | `{origin}/api` |
| [Entity Data API](docs/api-contracts-entity-data.md) for discovery, schema, and row reads and writes | `/api/data/v1` | `{origin}/api/data` |
| [Metadata MCP](docs/api-contracts-metadata-mcp.md) for source and catalog tools | `/mcp/metadata` | `{origin}/mcp/metadata` |
| [Entity MCP](docs/api-contracts-entity-mcp.md) for read-only Entity tools and SQL | `/mcp/entity` | `{origin}/mcp/entity` |

For example, `POST /api/data/v1/entities` lists readable published Entities. Use a returned `table_name` in `POST /api/data/v1/entities/{table_name}/schema` to inspect the fields available to you. Both accept `{}` as the request body.

The Data API accepts a Session cookie or a Bearer token. MCP requires a Bearer token; the root `/mcp` is not served. Use a [User PAT](docs/business-user-tokens.md) or request an [OAuth delegated token](docs/api-contracts-oauth.md) for the exact resource. Delegated tokens cannot be reused across resources, even when permissions overlap.

## Repository Structure

- `backend/`: APIs, MCP services, and business rules
- `frontend/`: frontend foundation for the platform console and user-facing workflows
- `docs/`: committed source of truth for architecture, business rules, and API contracts (process checklists stay in `.process/`)
