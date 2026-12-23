# refraq Business Rules: Entity

## 1. Scope

This document defines the **Business Entity** definition surface: how a reusable business thing is declared, what meaning its declaration must carry, how an unpublished version is saved, how **Publish** creates that version's **Entity Table**, how a published Entity is locked and iterated, how an Entity is deprecated, and how a never-published definition is deleted. It defines the authorization, Console, and audit rules for that surface, and the Entity-owned semantic index used by `search_entities`. The definition surface is Console HTTP. The Metadata **MCP endpoint** does not expose Business Entity. Who may read or write which rows and attributes of Entity data is **Entity Access Control** (`docs/business-entity-access.md`). Read-only consumption of that data, including Entity SQL and `search_entities`, is the **Entity MCP endpoint** (`docs/api-contracts-entity-mcp.md`).

Mapping a source column onto an attribute, transforming values, channel load, and recording lineage belong to a **Data Channel**. The **Entity Data API** (`docs/api-contracts-entity-data.md`) exposes serving Entity discovery, head-table schemas, and synchronous row reads and writes under `/api/data/v1`. Definition and lifecycle operations stay under `/api/entities`. Both the Data Channel and the Data API may write the same head table. The stored row is not tagged with provenance. An equal update does not write. The entity **Change Log**, not the row, carries the source.

Related boundaries:

- Sources, catalog, **Object Semantics**, **Normalized Type**, and **Controlled Query**: `docs/business-metadata.md`. Console, MCP, and Catalog Sample send a guarded read. A Data Channel SQL node may send the author's statement to a **Source**.
- Platform **Job**: `docs/business-jobs.md`. Platform **Scheduled Task**: `docs/business-scheduled-tasks.md`. Publish and table drop use the Job mechanism and do not make Entity a scheduling domain. `entity_embed` is minted only by its site schedule.
- Shared embedding call and generation: `docs/business-model-services.md`. Catalog ranking is not this index.
- **Permission** and role grants: `docs/business-login-auth.md`.
- Row, column, and cell access to Entity data, definition visibility, and the entity database roles that enforce them: `docs/business-entity-access.md`, `docs/api-contracts-entity-access.md`.
- Definition HTTP contract: `docs/api-contracts-entity.md`. Entity Data API: `docs/api-contracts-entity-data.md`. Entity MCP endpoint: `docs/api-contracts-entity-mcp.md`.
- Console shell and module registration: `docs/business-management-console.md`.
- Problem Codes and error envelope: `docs/conventions-errors.md`. List envelopes: `docs/conventions-pagination.md`. **Instant** handling: `docs/conventions-time.md`.
- Connection settings and variable ownership: `docs/env.md`.
- Terminology: `docs/glossary.md`.

## 2. Business Entity Definition

### 2.1 Identity

A Business Entity is identified by an immutable `table_name`. That value is the stem view name in the entity database (§4.3) and spans every **Entity Version** of the Entity. It is unique across the platform.

`table_name` is the business name of the Entity and the name of a view in the entity database. It is lowercase ASCII letters, digits, and underscores; it starts with a letter; length at most 63, the identifier limit. It must not match a physical table name: one or more characters, then `__v`, one or more digits, `__`, and 16 lowercase hexadecimal digits (for example `material__v1__0123456789abcdef`). A `table_name` outside those constraints is rejected with `ENTITY_TABLE_NAME_INVALID`. A `table_name` already registered is rejected with `ENTITY_TABLE_NAME_DUP`.

A Business Entity is not scoped to a **Source**. It may describe a business thing whose rows will later be assembled from several Sources.

### 2.2 Required Meaning

A Business Entity exists only because a person authored it, so the product requires meaning at declaration time rather than accepting a bare shape. These fields are required:

| Field | Rule |
| --- | --- |
| `table_name` | §2.1 |
| `name` | Short display name |
| `description` | Natural-language statement of what the business thing is |

Shape is declared as `attributes` (§2.3). The list may be empty on an unpublished version. Publish refuses an empty list (`ENTITY_PUBLISH_EMPTY`).

Display identity (`name`, `description`) is one set for the whole Entity. It is writable only while the current version is unpublished and the Entity is not deprecated. `table_name` never changes after create.

An optional Entity-level `title_attribute` (`string | null`) may name one `string` or `text` attribute on the serving head (or the current version when never published) as the human-readable row label for display surfaces. It is writable on create, on unpublished `PATCH`, and on `PUT /entities/{id}/title-attribute` while the Entity is not deprecated (`entity:write`), including after publish without opening a new version. A successor publish that removes the named attribute or changes its type out of `string` / `text` clears `title_attribute` to `null` rather than blocking publish. Changing `title_attribute` writes one Management Audit Event (`entity.title_attribute_set`) and does not trigger view regeneration or `entity_embed`.

The definition carries no source binding, extract SQL, transform, dependency graph, or lineage. Those are **Data Channel** concerns and are out of scope for this document.

### 2.3 Attributes

A version may declare no attributes while unpublished. Each attribute has one **Attribute Type** and a `config` object for that type. Attributes share one name namespace inside an **Entity Version**. There is no `kind`.

The closed set is `string`, `text`, `integer`, `decimal`, `number`, `boolean`, `date`, `timestamp`, `time`, `json`, `dictionary`, `reference`, and `user`. It is not the **Normalized Type** set. Normalized Type stays the catalog column vocabulary assigned by **Type Mapping**. **Semantic Type**, a JSON Schema or OpenAPI format, a unit, a quantity, a multi-value, a file, a localized label, and `array` are not members and are not config keys. A JSON array is a value of `json`, not its own type. A unit or quantity, if added later, is a new type or a composite value, not a key of `decimal` config. A multi-value is not a cardinality on `reference` config. A dictionary is not a constraint on `string` or `integer`.

Every attribute also declares whether it is `required`, whether it is `unique`, whether it is `indexed`, which `access_patterns` the author requests (`exact`, `range`, `prefix`, `contains`), whether it is the version's **Business Key** (`business_key`), an optional `display_name` (a single-language short display name of at most 256 characters; distinct from a localized label map, which remains out of scope), and an optional `description`. `indexed: true` with no patterns is stored as `exact`. `prefix` and `contains` are only valid on `string` and `text`.

The definition API returns the normalized declaration. Reading and saving an unchanged attribute must preserve that declaration. The effective **Access Pattern** set adds `exact` for every Business Key and `prefix` for string keys. Index creation, index advice and query schemas use these effective patterns.

Every attribute also carries a server-assigned `attribute_id`. Publish gives an attribute the id of the same-named attribute in the latest published version, and a new id otherwise. Access policy names attributes by that id, so renaming an attribute makes it a new attribute. `required`, `unique`, `indexed`, and `business_key` default to false. A `number` attribute may be unique or indexed. It is a poor business key: the value is approximate and may be NaN. A **Business Key** is defined in §2.6.

`string` requires `config.max_length`, an integer from 1 through 65535. There is no default. 65535 is the product cap for a bounded string, not a ceiling for all text and not the Postgres `VARCHAR` limit. Longer or unbounded text is `text`.

`text`, `integer`, `number`, `boolean`, `date`, `timestamp`, `time`, `json`, and `user` require `config` to be `{}`. `user` stores the id of one **User** and is not a Business Key (`docs/business-entity-access.md` §3). `timestamp` is one instant. The attribute does not choose a timezone. `json` carries a JSON document, including a JSON array, and does not carry a schema, a path, or a format.

`decimal` requires `config.precision` (an integer from 1 through 1000) and `config.scale` (an integer from 0 through `precision`). There is no default.

`dictionary` is its own type. `config.dictionary_id` is required and is the only config key. It names one **Dictionary** (§2.5). The attribute does not own codes. `entries` on an attribute is `ENTITY_ATTRIBUTE_INVALID`. An integer code is not a second code kind. A later locale map for labels must not change the column type. When a version read includes attributes, a `dictionary` also carries a read-only `dictionary` of `{ id, name, display_name, deprecated }`, or `null` when the id does not resolve, and `behind` (§2.5). Other attribute types omit both. Neither field is stored on the attribute or accepted on write.

`reference` is an **Entity Reference**. `config.target_entity_id` is required and is the only config key. On write it is `self` or the id of an existing Business Entity that is not deprecated. `self` means the entity of the request and is replaced with that entity's id before the shape is stored. A read never returns `self`. The target may still be unpublished. The same entity may be the target. When a version read includes attributes, a `reference` also carries a read-only `target` of `{ entity_id, name, table_name, business_key }`, or `null` when the id does not resolve. `business_key` is the name of the target current version's **Business Key** attribute, or `null` when that version has none. Other attribute types omit `target`. `target` is not stored and is not accepted on write. `unique` means at most one row of this entity points at a given target business-key value. The stored value is that business key, not `row_id`. It may not resolve to a live row. The product does not create a foreign key and does not cascade. Save does not require the target to declare a Business Key. Publish does (§2.6, §3.3).

A config key that belongs to another type, an unknown config key, or a top-level `kind`, `normalized_type`, `precision`, `scale`, `target_table_name`, `enumeration`, or `entries` is `ENTITY_ATTRIBUTE_INVALID`.

**Inbound Reference** is not an attribute. It is derived when a current version, including this entity's own and including an unpublished current version, has an Entity Reference whose `target_entity_id` is this entity's id. Historical versions do not count. The derived fact carries the referring entity's id and `table_name`, and that attribute's `name`; it has no name or description of its own. A many-to-many is an ordinary Business Entity that declares two Entity References, not a third type and not a link table.

Attribute names are unique within an **Entity Version** and follow the same character set as `table_name` (lowercase ASCII letters, digits, and underscores; starts with a letter), because each attribute becomes a physical column. They are not subject to the reserved physical-table-name rule. The name `row_id` is reserved for the platform primary key (§2.4). Violations, including a missing or unknown type, a `string` without `max_length`, a `decimal` without precision or scale, an illegal dictionary, a `target_entity_id` that is missing, unknown, or names a deprecated entity, or a **Business Key** that breaks §2.6, are `ENTITY_ATTRIBUTE_INVALID`; Problem `detail` names the concrete rule.

`unique` is a single-column UNIQUE constraint. A unique attribute may leave `required` false; Postgres treats distinct NULLs as non-conflicting. `exact` and `range` share a non-unique btree. When `unique` is true, publish does not also create that btree. `prefix` is a btree on the column with `COLLATE "C"`. `contains` is a `pg_trgm` GIN index. Composite unique constraints and composite indexes are out of scope. The legacy `indexed` boolean remains: true means `exact` when `access_patterns` is empty.

**Attribute Type** is the vocabulary an author uses to define an attribute. **Normalized Type** is the vocabulary a catalog column receives once a **Type Mapping** has classified an engine-native type. The two are not one language. Which source column feeds which attribute belongs to a **Data Channel** and is not stored on the definition.

### 2.4 Platform Row Identity

Every **Entity Table** carries a platform column `row_id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY`. It is not an authorable attribute, is not listed on the definition, is not a **Data Channel** match key, and is not the value an **Entity Reference** stores. Inserts omit it. The **Entity Data API** may address one row by `row_id`. The stable business identity of a row, when the version declares one, is the **Business Key** (§2.6).

The platform reserves `row_id` so authors can map a source primary key to `id`. By default a successor starts with an empty table and assigns fresh row IDs. A publish with `preserve_rows` retains existing row IDs (§3.3). References always store the target Business Key.

### 2.5 Dictionary

A **Dictionary** is the shared code set a `dictionary` attribute references. It is not an **Enum Catalog**. An Enum Catalog is evidence attached to a catalog column. A Dictionary is authored, and more than one attribute may name the same one.

A Dictionary has an id, an immutable `name`, a `display_name`, an optional `description`, a `revision`, and an optional `deprecated_at`. `name` is unique, uses the `table_name` character set (lowercase ASCII letters, digits, and underscores; starts with a letter), and is at most 63 characters. `revision` starts at 1 and increases only when the set of active codes changes.

Each entry has a required `code`, an optional `label`, and `active`. A code is a non-empty string of at most 64 characters and is case-sensitive, with no further character-set restriction. A label is at most 200 characters and is a single language. Codes are unique on the list. A code is not renamed. A code that has never appeared in a publish snapshot may be removed. A code that has appeared in a snapshot stays on the list and can only be deactivated. Adding, removing, activating, or deactivating a code changes the active set and increments `revision`. Changing a label, `display_name`, `description`, or order does not. A patch that omits entries does not write entry rows. Concurrent patches of one Dictionary commit one at a time: a patch that includes entries replaces the whole set, and a concurrent patch does not fail as an internal error.

Deprecate sets `deprecated_at`. A deprecated Dictionary cannot be selected by a new dictionary attribute, or by an attribute whose `dictionary_id` changes. An unpublished save may keep an attribute that already names it. Deprecate does not change a published CHECK.

Delete is refused while any **Entity Version** attribute names the Dictionary, or any publish snapshot names it, including a historical version and including a version whose table has been dropped (`DICTIONARY_IN_USE`). Problem `detail` names the referring entities and attributes.

Publish acceptance reads each dictionary attribute's Dictionary once and freezes the active codes and whether that Dictionary is already deprecated into the Job input. A Dictionary with no active code, or an unknown `dictionary_id`, refuses acceptance (`ENTITY_ATTRIBUTE_INVALID`) and does not enqueue. Execution requires the same active code set, and refuses a Dictionary that becomes deprecated after acceptance. Either mismatch fails the Job (`ENTITY_ATTRIBUTE_INVALID`): the version returns to `unpublished` and no table is created. The CHECK and the snapshot codes are the frozen codes. The snapshot stores `dictionary_id`, the Dictionary's `revision` at execution, and those codes. A Dictionary already deprecated at acceptance may still publish when the code set is unchanged. A later edit of the Dictionary does not change the snapshot or the CHECK. The snapshot remains after the table is dropped.

`behind` is true on a dictionary attribute when a publish snapshot for that attribute names its Dictionary and the snapshot `revision` is less than the Dictionary's current `revision`. The snapshot compared is the one stored on the version being read, or, when that version has none, the latest published version's snapshot for the same attribute and Dictionary. A label change does not by itself make an attribute behind, because it does not increase `revision`.

The classifier compares code sets. When a published snapshot exists for the attribute, that snapshot's codes are the baseline and the active codes of the Dictionary named by the proposed attribute are the proposal. Adding codes while every snapshotted code remains is `non_breaking`. Removing a code from the active set is `breaking`. An equal set is `unchanged`, including a change that touches only labels and a switch to another Dictionary with the same codes. The change lists the added codes and the removed codes. When no snapshot exists, the baseline is the active codes of the Dictionary named by the saved attribute. The classifier does not gate save or publish.

### 2.6 Business Key

A **Business Key** is the single attribute of an **Entity Version** marked `business_key: true`. The version may mark none. It may not mark two. The marked attribute is the business identity of a row: an **Entity Reference** stores that attribute's value, and the **Entity Data API** may address a row by it.

The marked attribute must be `string` or `integer`, and the author must set `unique: true` and `required: true` on it. The service does not imply those flags. A `business_key` on any other type, a business key that is not unique or not required, or a second business key in the same version is `ENTITY_ATTRIBUTE_INVALID`. A `string` Business Key value must not be empty or whitespace-only. A row write that supplies one is `ENTITY_ROW_INVALID`.

Changing which attribute is the Business Key, clearing it, or changing the marked attribute's type or `string` `max_length` is `breaking` in the classifier. Save and publish refuse that change with `ENTITY_REFERENCED` while a current version (including this entity's own) has an **Entity Reference** aimed at this entity, or another entity's serving head freezes a reference to this entity. This entity's own serving head does not count: the successor publish retires that binding. A version that is no longer serving does not count. An unpublished current version that does not change the Business Key may still be saved and published.

Publish of a version that declares a `reference` resolves each target's current version, which may be unpublished. `self` resolves to this version after `self` is bound. That current version must declare a Business Key; otherwise publish is `ENTITY_ATTRIBUTE_INVALID` and is not enqueued. Acceptance freezes, for each reference attribute, the target attribute name, its type, and `max_length` when the type is `string`. Execution copies that freeze into the version's reference snapshot and uses it for the column type (§4.4). A target Business Key that no longer matches the freeze fails the Job with `ENTITY_ATTRIBUTE_INVALID`: the version returns to `unpublished` and no table is created. The snapshot remains after the table is dropped. Row writes encode the reference by the snapshot, not by a later edit of the target. A stored value may not name a live row. A version published before reference snapshots existed stores an empty snapshot. While that version declares a reference and no successor publish has written the snapshot, the Entity Data API refuses that head with `ENTITY_NOT_SERVING`.

### 2.7 Tags

Tags belong to the Business Entity. They are not part of an Entity Version and they are not part of an Entity Table. A new Entity, and every Entity that existed before assignments, has no Tags and `tag_revision` 1.

An operator with `entity:write` may replace the set from create, from edit, and from show. The set holds at most ten Tag ids. Show and edit save that set with their own action. That action does not write the definition, does not change the Entity or version `updated_at`, and does not mark the definition form dirty. Create sends the set on the create body. `PATCH` does not accept Tags.

Assignment is allowed while the current version is `unpublished`, `publishing`, or `published`. A deprecated Entity refuses it (`ENTITY_DEPRECATED`). Opening a version, publishing, dropping a table, and deprecating leave the set and `tag_revision` unchanged. Deprecate does not remove Tags.

Deleting a never-published Entity removes its assignments in that same successful delete. A refused delete leaves them. An inline name on create or replace requires `entity:write` and does not require `tag:write`. A name that folds onto an existing Tag attaches that Tag and does not change its stored display name.

The Entity list shows each Entity's Tags. Repeatable `tag_id` keeps Entities that carry any of those Tags. That condition combines with the name query and the entity-status filter. Omitting `tag_id` applies no Tag condition. An id that is not a live Tag matches no Entity and does not fail the list; other ids in the same request still match. The condition is applied with the name query and the entity-status filter, before paging. `total` counts that set. A caller who does not see every definition still sees only the visible Entities of that set.

### 2.8 Business Domain

Each Business Entity has an optional `domain_id` foreign key (`null` means **Uncategorized**). An operator with `entity:write` may assign or clear the domain on create, or in place on show and edit (`PUT /entities/{id}/domain`, `POST /entities/domain`). Assignment is allowed while the current version is `unpublished`, `publishing`, or `published`, and is refused when deprecated (`ENTITY_DEPRECATED`). Changing `domain_id` does not change `updated_at` or `draft_revision` and does not enqueue `entity_embed`. `PATCH` does not accept `domain_id`.

## 3. Entity Version, Save, And Publish

### 3.1 A Version Is One Published Shape

An **Entity Version** is one shape under a Business Entity `table_name`, and it owns exactly one **Entity Table**. No Entity Table is shared between versions.

A version stores a publish status: `unpublished`, `publishing`, or `published`. Create and **Open new version** start `unpublished`. Publish is the only act that creates that version's table. A version is published at most once. There is no product path that ALTERs a published table.

A read-only classifier still reports `breaking` / `non_breaking` / `unchanged` for a proposed shape (`docs/api-contracts-entity.md` §3.4). That judgment is not a write gate. An unpublished current version may save any valid shape. Changing **Attribute Type** is breaking, including `string` to `text`, `integer` to `number`, and `integer` to `decimal`. Widening `string` `max_length` is `non_breaking` as a classifier signal and is not an ALTER of a published column. Narrowing `max_length` is breaking. Changing decimal precision or scale is breaking. For a dictionary, the classifier compares code sets as in §2.5. Those classes are not an ALTER of the published CHECK. Changing `target_entity_id` is breaking. Changing `business_key`, or the type or `string` `max_length` of the attribute that carries it, is breaking (§2.6). Adding an attribute is non-breaking when the new attribute is not required, and breaking when it is. Removing an attribute is breaking. Changing `display_name` or `description` is `unchanged`.

### 3.2 Save Writes Definition Only

Save writes metadata only. `PATCH` Entity identity may include the current unpublished version's `attributes` on the same request. `PATCH` a version's attributes remains valid. A `tags` field on `PATCH` is `REQUEST_INVALID` and leaves the Tag set and `tag_revision` unchanged. Save does not create or alter a table, does not change publish status, and does not enqueue a Job.

Save is refused when the Entity is deprecated (`ENTITY_DEPRECATED`), when any version of it is `publishing` (`ENTITY_PUBLISHING`), when the target version is not the current version (`ENTITY_VERSION_SUPERSEDED`), or when the current version is not `unpublished` (`ENTITY_NOT_UNPUBLISHED`).

### 3.3 Publish Creates The Table And Locks The Version

A new publish targets the current `unpublished` version. It refuses an empty attribute list (`ENTITY_PUBLISH_EMPTY`) and a deprecated Entity (`ENTITY_DEPRECATED`). Only recovery of an interrupted publish or an outstanding Change Log policy can target another state.

The first publish of an Entity, and any publish whose shape is not `unchanged` relative to the latest published shape, applies the attribute write rules. A reference without `target_entity_id`, or a reference whose target current version has no **Business Key**, is `ENTITY_ATTRIBUTE_INVALID` and is not enqueued. Acceptance freezes each reference's target Business Key as in §2.6. An `unchanged` successor of an already published shape is enqueued as stored and still freezes those keys from the targets' current versions. Publish does not rewrite that stored shape. While an **Inbound Reference** exists, a publish that changes this entity's Business Key is `ENTITY_REFERENCED` (§2.6).

Acceptance marks the version `publishing` and records the `entity_reconcile` Job ID. The version stays locked against definition saves, version opens, identity edits, deletion and deprecation. Tag assignment remains available (§2.7). Execution verifies that this Job still owns the attempt and freezes the attribute IDs before any database switch.

By default the new table starts empty. A publisher who also holds `entity:access_manage` may select `preserve_rows` for a successor that only removes attributes. Keep the Business Key, retained definitions and ordering, dictionary codes, reference bindings and effective Change Log settings unchanged. Custom access policies must have no outstanding dependencies on removed attributes. Updating the shared all-clear profile may only narrow access. Preview lists removed attributes, affected policies and linked Channels. Check SQL and implicit mappings separately. The service repeats eligibility checks at enqueue and execution.

- On success the entity database has committed the new table, optional copy, Change Log policy, triggers, stem and Profile Views together (§4.2). Metadata records the attribute and binding snapshots, `published` and the applied policy. The new version is frozen. The author can open a version or deprecate the Entity. Publish leaves Tags and `tag_revision` unchanged.
- A confirmed failure before the entity transaction commits rolls back that transaction and returns the version to `unpublished`. If the transaction committed, or its outcome cannot be determined, the version stays `publishing` until metadata completes. Retry publish with the same copy mode. Recovery reuses the frozen Job input and attribute IDs, verifies the serving table and logging configuration, and finishes metadata without repeating a committed copy.

A matching in-flight request returns its Job. Changing the copy mode during an attempt is refused. Publish and table drop share the per-Entity execution lock `entity_table:{entity_id}`. A `published` version with an outstanding `pending` policy can retry the policy alone while it remains the latest published version, including when a newer draft exists. A superseded published version cannot change the effective policy.

A derived `table_present` flag remains: the snapshot is non-empty. It is not the publish status. An existing deployment whose snapshot is already non-empty is treated as `published` on upgrade.

### 3.4 Open New Version

Opening the next version is permitted only when the current version is `published` and the Entity is not deprecated. Otherwise `ENTITY_NOT_PUBLISHED` or `ENTITY_DEPRECATED`.

The new version starts as a copy of the current version's saved shape and is `unpublished`. Its table does not exist until that version is published. The prior version becomes superseded. The prior version's table and rows are untouched.

The body may overlay that copy. The overlay is classified against the published shape before any write rule runs. An `unchanged` result, including an omitted `attributes` field, stores a copy of the published attributes and does not re-apply write rules. A changed overlay must satisfy the same write rules as save. A reference without `target_entity_id` on that changed overlay is `ENTITY_ATTRIBUTE_INVALID`.

While the new version is unpublished, display identity (`name`, `description`) is writable again. `table_name` stays immutable. Publishing the new version freezes display identity once more.

### 3.5 Deprecate

Deprecate is an Entity-level terminal act. Versions do not have a deprecated status; they only iterate.

Deprecate is permitted only when the Entity has been published at least once (`ENTITY_NEVER_PUBLISHED` otherwise). It is refused while any version is `publishing`. It is refused when a current version, including this entity's own, has an **Entity Reference** whose target is this entity (`ENTITY_REFERENCED`); a historical version does not count. It cannot be undone (`ENTITY_ALREADY_DEPRECATED` on a second call).

A deprecated Entity is read-only for authoring: no save, publish, open version, identity patch, or delete. Table drop remains available under §5.

After Deprecate, the Entity Data API and Entity MCP refuse reads and writes (`ENTITY_DEPRECATED`). Emptying remaining rows through those surfaces is then closed. Dropping the remaining table through the product still requires an empty table (§5); empty the rows before Deprecate if that drop is intended.

Deprecate is allowed while the current version is still unpublished (for example v2 after a published v1). That unpublished version then cannot be saved or published.

## 4. Entity Table

### 4.1 Where The Table Lives

Entity Tables live in an entity database that refraq owns, declared by its own connection setting separate from the metadata database (`docs/env.md` owns the variable). Keeping the two apart keeps the platform connection budget in `docs/business-metadata.md` honest about metadata volume, and leaves the entity database free to grow with business data.

The entity database must be a different database from the metadata database; it may share a server. Startup refuses a configuration where both settings name the same database. Runtime connections to the entity database never use a superuser: the owner connection runs DDL, writes, and Data Channel SQL against the entity database, and a separate read-only reader connection serves **Entity Data API** reads and **Entity MCP endpoint** reads, including Entity SQL, through **Profile View**s (`docs/business-entity-access.md` §15). A bootstrap command, run with admin credentials that runtime processes never hold, creates the roles, schemas, and functions. The worker opens the owner pool for publish, drop, view regeneration, and that SQL. Persistent API opens process-local owner and reader pools for the **Entity Data API**. API and worker sign access contexts with the owner pool. The Entity MCP process opens the reader pool and a signer pool whose login may execute only `acl.ensure_signing_key()`. It does not open the owner pool. The Metadata MCP process does not open an entity pool.

Publish never creates an Entity Table inside a **Source**. Console, MCP, and Catalog Sample send one guarded read (**Controlled Query**, Catalog Sample). A Data Channel SQL node sends the author's statement on the Source connection and returns the driver result (`docs/business-data-channel.md`).

Entity Tables are not collected as **Catalog Object**s. The Entity definition is already the authoritative statement of their shape.

### 4.2 Publish Is The Create Job

Creating or saving a draft writes metadata only. The publish Job creates a separate physical table under the name in §4.3. It leaves the previous physical table in place. A conflicting relation in `entity_data` fails the Job with `ENTITY_TABLE_NAME_CONFLICT`.

In PostgreSQL the publisher takes an exclusive transaction advisory lock for the Entity. It waits for Entity Data API and Channel row writes holding shared locks. With `preserve_rows`, it copies retained attributes and `row_id` and advances the new identity sequence before installing triggers. The copy emits no Change Log entries and leaves Channel Checkpoints unchanged. The same transaction applies the effective policy, reconciles triggers on existing physical tables, replaces the stem and Profile Views, and verifies the target, policy and triggers before commit.

The product head is the latest published version with a table. During `publishing` metadata readers still resolve the previous published head, if one exists. SQL against the stem can see the new table once PostgreSQL commits, before metadata has finished. Reader connections use authorized Profile Views and cannot read the underlying physical tables directly. Entity Data API and Channel row writes are refused during `publishing` and while the serving version has recording enabled with a pending policy. Each writer rechecks its target after acquiring the shared lock and holds it through commit.

### 4.3 Physical Naming And Collision

The Entity has one `table_name` (the stem). That name is a view. Each version's physical table name is derived, never stored, and never renamed. It is the stem, then `__v`, then the version number with no zero-padding, then `__`, then the version id. A version id is 16 lowercase hexadecimal digits and has no prefix. Stem `material`, version `1`, and id `0123456789abcdef` produce `material__v1__0123456789abcdef`.

The application composes that name and keeps it within 63 characters. It does not send a longer identifier to the engine. When the stem and the suffix together exceed 63 characters, the stem is shortened from the right until the name is exactly 63 characters. The suffix stays whole. A version number is a 32-bit integer, at most 10 digits, so the suffix is at most 31 characters and at least 32 characters of the stem remain. When the stem is shortened, publish writes `COMMENT ON TABLE` set to the full stem. When the stem fits, publish writes no comment. An `encv_` prefix is not a version id and is not a physical table name.

Reported names:

- No table (`table_present` is false, including unpublished versions): the version's reported `table_name` is `null`.
- A version that still has a table reports the composed physical name.

Opening a new version does not move the view. The prior published version's physical table stays in place. A successor publish replaces the stem view so it selects the new table, and then stores `published`. A **Data Channel** write node addresses the Entity by id and writes the head resolved at execution (`docs/business-data-channel.md` §5.3). The **Entity Data API** always addresses the metadata head by `table_name`.

Physical tables and stem views live in the fixed schema `entity_data`; Profile Views live in `entity_access`; signature and mask functions live in `acl`. The bootstrap creates these schemas. All DDL is schema-qualified, and emptiness and collision checks are evaluated in `entity_data` so their meaning does not drift with a connection-level `search_path`.

Two Business Entities cannot collide, because `table_name` is unique. A physical table name, or the stem view, may still collide with a relation already present in `entity_data`. Publish then fails with `ENTITY_TABLE_NAME_CONFLICT`. refraq does not rename around a collision.

Constraints and indexes are named from the physical table, so two versions do not share them. Publish does not rename a superseded table.

### 4.4 Attribute Type To Physical Type

Each **Attribute Type** maps to one physical type in the entity database engine. That mapping is product-owned and fixed; it is not a maintainable registry and not a **System Parameter**. It differs from **Type Mapping**, which classifies many engines' native types *into* **Normalized Type**. Here there is a single target engine and no second type registry for an operator to maintain. `string` is `VARCHAR(max_length)`. `text` is `TEXT`. `integer` is `BIGINT`. `decimal` is `NUMERIC(precision, scale)`. `number` is `DOUBLE PRECISION`. `boolean`, `date`, `timestamp`, and `time` are `BOOLEAN`, `DATE`, `TIMESTAMPTZ`, and `TIME`. `json` is `JSONB`. `user` is `VARCHAR(64)` holding a User id, with no foreign key. `dictionary` is `VARCHAR(64)` plus a CHECK that non-null values are members of the codes snapshotted from the **Dictionary** at publish; `required` decides whether the column is `NOT NULL`. It is not a Postgres ENUM. Changing the Dictionary does not `ALTER` that CHECK. An **Entity Reference** is not a foreign key. Its column type is the snapshotted target **Business Key**: `VARCHAR(max_length)` when that key is `string`, and `BIGINT` when it is `integer`. An **Inbound Reference** creates no column. Publish creates that version's physical table (§4.2). It does not `ALTER` a published column or CHECK when the classifier reports `non_breaking` for a wider `max_length` or an added code. Publishing a successor does not rewrite values already stored in referring tables; those values are target business keys and stay valid on the new head when the Business Key is unchanged.

## 5. Supersession And Disposal

A version is **superseded** when a newer version exists. Supersession is a derived fact — not a stored flag, and not something a user does.

Deleting a definition never drops a table. Deleting a never-published Business Entity removes definition rows only.

Delete is permitted only when the Entity has never been published (`ENTITY_ALREADY_PUBLISHED` otherwise), no Data Channel node names it by entity id (`ENTITY_IN_USE` otherwise), and no current version, including this entity's own, has an **Entity Reference** whose target is this entity (`ENTITY_REFERENCED` otherwise). An entity-database SQL relation that names the same table does not block that delete. A historical version does not count. A never-published Entity has no table; delete removes definition rows and that Entity's Tag assignments. A refused delete leaves the assignments. Opening a version and dropping a table do not change them.

Dropping an **Entity Table** is a separate destructive act behind its own **Permission** (§6). It runs as a **Job** (`entity_table_drop`). While the Entity is not deprecated, drop is permitted only on a published version that is not the metadata head (the latest published version that still has a table). The head may be dropped only after the Entity is deprecated. That drop, in one entity-database transaction, drops every view in `entity_exposure` and `entity_access` that currently depends on that physical table, then the stem view, then the table. Each view is dropped by name. The drop does not use `CASCADE`. A companion that the current shape did not create is not required. After that transaction commits, the Entity's profile-view bindings are cleared so the catalog matches the database. Drop of the table still in service — the metadata head while the Entity is not deprecated — is `ENTITY_TABLE_IN_SERVICE`. Drop of that head is also `ENTITY_IN_USE` while a Data Channel names the Entity by id or an entity-database SQL relation currently resolves to it. An empty superseded table may be dropped while those channels still reference the live head. Opening a newer unpublished version does not move the head, so the prior version remains undeletable until a successor publish stores `published`, or the Entity is deprecated. Drop is refused while the table holds rows, rejected with `ENTITY_TABLE_NOT_EMPTY`, and emptiness is checked in the same transaction as the drop. Because refraq owns the entity database, emptiness is a fact it reads rather than a policy it assumes. Emptying a table is the operator's act in the entity database, not a product path.

It is refused while a **Data Channel** references any version, rejected with `ENTITY_IN_USE`.

## 6. Authorization

Platform capability, management scope, membership assignment, data access, and lifecycle auto-grants are separate layers. A **Role** Permission decides which kinds of operation a User may perform. An **Entity Membership** decides which Business Entities that User may manage. `entity:membership_manage` decides who may change memberships. **Entity Access Control** decides row, column, cell, and data-operation rights (`docs/business-entity-access.md`). Creation and first successful publish write automatic grants under their own rules. A membership does not grant Entity data. HTTP authorization uses the current request's `Principal.effective_permissions`. A narrowed OAuth or PAT scope cannot be widened by re-reading the Role's full permission set.

| Permission | Grants |
| --- | --- |
| `entity:read` | Read Business Entity definitions, versions, and attributes. Which Entities and attributes a holder sees follows `docs/business-entity-access.md` §12 |
| `entity:write` | Site-wide definition management: create and save unpublished definitions, publish, open versions, deprecate, delete a never-published definition, assign or clear the Entity's **Business Domain**, and replace the Entity's Tags, including an inline Tag name. Inline Tag creation does not require `tag:write` |
| `entity:write_assigned` | Assigned-entity definition management. Requires `entity:read`. Effective only on an Entity where the caller has a membership capability `definition` |
| `entity:create` | Create a Business Entity. Requires `entity:read` and `entity:write_assigned`. Site-wide `entity:write` also creates |
| `entity:access_manage` | Site-wide access-policy management (`docs/business-entity-access.md`) |
| `entity:access_manage_assigned` | Assigned-entity access-policy management. Effective only on an Entity where the caller has a membership capability `access_policy` |
| `entity:access_log_read` | Site-wide monitoring, named consumers, SQL summaries and access log reads |
| `entity:membership_manage` | Site-wide **Entity Membership** assignment: list every Entity as a management summary, and create, change, and delete memberships |
| `entity:drop_table` | Enqueue an **Entity Table** drop (§5) |
| `entity:data_read` | Master switch for **Entity Data API** discovery, schema, dictionary codes, get, and query (`docs/api-contracts-entity-data.md`); data is reached only through an effective **Access Grant** |
| `entity:data_write` | Master switch for Entity Data API write verbs; always required together with `entity:data_read`; a write is reached only through an attributing **Access Grant** |

`entity:drop_table` is in the Permission catalog and is not seeded onto the `operator` **Role**. It is not implied by `entity:write`. `entity:access_manage`, `entity:access_manage_assigned`, `entity:write_assigned`, `entity:create`, and `entity:membership_manage` are not seeded onto `operator` and are not implied by `entity:write`. `entity:data_read` and `entity:data_write` are not seeded onto `operator`, are held by `super_admin` by default, and are not implied by `entity:read` / `entity:write` (or the reverse). No Permission, including those of `super_admin`, bypasses **Access Grant**s for Entity data. Migration `0137_entity_access_log_read` adds log access once to existing Roles with site-wide policy management. Subsequent Role changes manage these permissions independently.

`entity:write_assigned` without `entity:read`, or `entity:create` without both `entity:write_assigned` and `entity:read`, is `400 ROLE_INVALID_PERMISSION`. The response names the missing keys. `entity:access_manage_assigned` and `entity:membership_manage` have no extra definition-read dependency. `entity:membership_manage` and `entity:access_manage_assigned` are granting Permissions: an Identity Provider auto-provisioning default Role must not contain them. OAuth supports both policy management permissions. Membership assignment and log reads remain non-delegable.

### 6.1 Entity Membership

An **Entity Membership** binds one subject (`user`, `role`, or `group`) to one Business Entity with an independent capability set. The capabilities are `definition` (definition and lifecycle management) and `access_policy` (data access policy management). One subject has at most one membership per Entity. A membership must carry at least one capability. The two capabilities are independent; there is no level and no inheritance.

Effective capabilities on one Entity are the union of memberships that match the User, every Role the User currently holds, and every **User Group** the User belongs to. Functional Permissions and membership may come from different Roles. A missing subject grants nothing and is still listed as missing. A site-wide Permission is not narrowed by a membership. Revoking one membership does not remove another source. Removing a Role switch suspends the matching membership capability and keeps the row. Restoring the switch reactivates it. Leaving a group or changing Role recomputes the matching sources on the next request. **Business Domain** and **Tag** do not participate in this calculation. A membership change does not increase `policy_revision` and does not regenerate Profile Views.

Effective rights on one target Entity:

- `can_manage_definition` = `entity:write`, or (`entity:read` and `entity:write_assigned` and membership `definition`)
- `can_manage_access_policy` = `entity:access_manage`, or (`entity:access_manage_assigned` and membership `access_policy`)
- `can_create` = `entity:write`, or (`entity:read` and `entity:write_assigned` and `entity:create`)
- `can_manage_memberships` = `entity:membership_manage`
- `can_view_memberships` = `can_manage_memberships` or `can_manage_definition` or `can_manage_access_policy`
- `can_preserve_rows` = `can_manage_definition` and `can_manage_access_policy` on that same Entity

A holder of `entity:membership_manage` may assign memberships to self, to any Role the holder currently holds, and to groups the holder belongs to. The matching Role switch still gates the actual management operation. A Role that holds both membership assignment and a restricted management switch can therefore extend that management scope to any Entity by self-assignment. Role configuration and assignment copy state that effect.

### 6.2 Definition And Policy Management

A restricted definition manager on an assigned Entity may read the complete definition and historical versions, edit an unpublished Entity and its attributes, change name, description, and title attribute, open a version, publish, retry, and recover publish, configure Change Log and retention, change the Entity's Business Domain, add, remove, or replace Tags including an inline Tag name, deprecate, delete a never-published Entity, and view the membership list.

Global shared Dictionary reads require `dictionary:read`. Maintenance, including inline creation, requires `dictionary:write`. Entity authors can bind available Dictionaries by identity without inspecting entries. Physical table drop stays `entity:drop_table`. Access-policy writes require `can_manage_access_policy`. Membership writes require `entity:membership_manage`. Preserve-rows publish requires `can_preserve_rows` on that Entity. Existing status, freeze, reference, retention, and publish conditions still apply.

A policy manager on an assigned Entity may manage that Entity's presentation ladders, Access Profiles, Access Grants, Access Restrictions, row rules, and column masks, copy a profile, preview a subject's shape, and read the membership list. A policy manager may grant data access to self, to the manager's Role, and to groups the manager belongs to. Actual data reads and writes still require the matching data master switch and an effective Access Grant. A preview that returns rows requires `entity:data_read`, applies the previewed subject's rules, and records both the caller and the previewed subject. Copying an Access Profile across Entities requires access-policy management on both the source and the target.

Assigning or bulk-assigning a Business Domain requires definition management on every target Entity. **Domain Transfer** stays `domain:write` and keeps its current behavior of moving hidden assets in the domain. Domain transfer does not change any Entity Membership.

Adding or changing an **Entity Reference** requires the target to be definition-visible to the caller. The caller need not manage the target. An existing reference to an Entity the caller cannot see may be kept unchanged or removed. A known id cannot be used to add a reference to an invisible Entity. Self-reference stays allowed. A reference does not grant data access on the target.

Access-log browse, named consumer identities, and monitoring SQL summaries require site-wide `entity:access_log_read`. Full Job detail and logs stay `jobs:read`. Restricted management extends ordinary monitoring visibility only for the managed Entities, using the existing monitoring entry permissions.

### 6.3 Creator Membership And First Publish

Every newly created Business Entity, including one created by a site-wide administrator, receives a personal membership for the creating User. The membership always includes `definition`. When the creating request's effective permissions include `entity:access_manage` or `entity:access_manage_assigned`, the membership also includes `access_policy`. Later acquisition of a policy switch does not backfill historical Entities. The creator membership may be changed or revoked. Entity, initial version, Tag assignment, and creator membership commit together. Hard delete of a never-published Entity removes its memberships. Deprecation keeps memberships and audit history. Historical creators are not backfilled.

Demoting a site-wide administrator to a restricted manager keeps personal memberships written at creation. User detail explains those sources. A Role change does not delete memberships. Removing a Role switch only suspends the matching capability. A later Role may reactivate stored memberships. A site-wide Permission may cover a local membership.

The first successful publish of an Entity grants one ordinary Access Grant to the User who initiated the Job that completed that first publish: all rows, profile `all_clear`, actions `read`, `export`, and `write` (`docs/business-entity-access.md` §17). The creator does not receive that grant merely by creating the Entity. A later version does not re-issue a revoked personal grant. The System Identity locked grant is unchanged.

Publish acceptance checks current management rights and locks or conditionally updates the target version's publish status. The Job's `created_by` is the candidate publisher. The personal grant is constructed with a real grant id and compiled into Profile Views before the entity-database switch. The management-database completion transaction rechecks the current version, the owning Job, and the policy revision, then commits the personal grant, its audit, the policy revision, view bindings, publish status, and Job success together. A failed condition rolls that transaction back. After the entity-database switch has committed, recovery keeps that switch and completes metadata without repeating it. A recovery Job uses its own initiator. An in-flight Job reused by a later request keeps the original initiator. A confirmed rollback leaves no personal grant from that attempt. Manual grants and the System Identity grant are not removed by recovery. An already accepted publish Job continues after a membership is revoked. A later submit, retry, or recovery is authorized again. Revoking a membership does not delete an Access Grant.

### 6.4 Publish Structure And `all_clear`

The `all_clear` profile still follows the published head: a newly added attribute is `clear` on that profile, and a removed attribute leaves the profile. Holders of an effective `all_clear` grant may therefore gain clear access to a newly added field. This applies to site-wide and restricted definition managers. Ordinary publish stays `can_manage_definition` and does not require policy-management rights. Publish preview reports the `all_clear` field change. A publisher without access-policy management sees the field change and the risk statement, and does not see grant subjects, groups, grant records, or other policy content.

## 7. Management Console

The Business entities workspace (`business-entities`) in Data products (`data-products`) contains `entities` (`/console/entities`) followed by `dictionaries` (`/console/dictionaries`). The Entity list and show pages accept any of `entity:read`, `entity:data_read`, `entity:access_manage`, `entity:access_manage_assigned`, or `entity:membership_manage`. Dictionary list and show require `dictionary:read`. Each HTTP operation still checks its own permissions. Create, edit, and delete routes are candidate-admitted by the module identity; the create button, command palette, and create route use the full `can_create` combination, and the backend remains authoritative.

Data browsing and access management are part of the Entity record, not separate modules or a consumption workspace. Entity monitoring belongs to Monitoring & jobs (`operations`).

The Console presents definitions, versions with stored publish status, and attributes. Entity status and version publish status are different facts. Each fact appears once on a screen.

Entity status is derived, not stored. It is **Deprecated** when `deprecated_at` is set. Otherwise it is **In service** when the Entity has ever been published: a live table cannot be dropped until the Entity is deprecated, and opening another version does not remove the table still in service. Otherwise it is **Not in service**, including while the first publish has not succeeded. Deprecate wins, so a deprecated Entity does not also show whether a table remains.

The list shows entity status and the current version's publish status. The page title shows entity status. Each version row shows that version's publish status, attribute count, created time, and latest publish Job, including after the Entity is deprecated. While the Entity is not deprecated, the row for the metadata head — the latest published version that still has a table — is marked in use. A row action opens a read-only view of that version's saved attributes. The overview shows the current version's publish Job and does not repeat a version status.

The Console list filters by entity status. The control opens on **Not in service** and **In service** and sends that selection as `status`. The list API applies an entity-status predicate only when `status` is present. The same list shows each row's Tags and Business Domain (linked to the domain when `domain:read` is held, otherwise plain text), and the Data Channels whose effective graph reads or writes the Entity. Color marks write versus read. The first two Channels are links; the overflow control opens the rest as the same links. A Channel the operator cannot read, and a Channel that no longer exists, has no name and no link. The list filters by Tag and by Business Domain (`domain_id`, `include_subdomains`, `uncategorized`), and does not group rows in memory. The Tag control searches the Tag vocabulary as the operator types and does not create a Tag. Each selected id is sent as `tag_id`. Choosing no Tag omits that parameter. The opening request stays **Not in service** and **In service**, with no Tag id. An operator who can read Entities can search and select Tags without `tag:read`.

The Dictionary list shows status: **Available** when `deprecated_at` is null, otherwise **Deprecated**. The list filters by that status. The control opens on **Available** and sends that selection as `status`. The list API applies a dictionary-status predicate only when `status` is present.

The list's table name opens the record. A row offers the same lifecycle and standard verbs under the same gates. Open new version on the list asks for confirmation and opens the edit route. The record header opens a new version without a confirmation. Publish, Deprecate and Delete ask for confirmation on the list and leave the operator there. Publish confirmation describes the new table and frozen definition. A successor defaults to an empty table with prior rows left on the previous table. For an eligible attribute removal, explicitly selecting the copy option changes the confirmation to describe retained rows and row IDs. Drop table stays on the version row.

`entities` is a record authoring surface (`docs/ui-console-record-form.md`). Create, show, and edit share one layout. Identity and attributes are authored on create and, while the current version is unpublished, on edit. Show renders the same fields in display mode. Visiting edit when authoring is refused redirects to show.

Page actions:

- Unpublished: Save (definition) on create and edit; Publish on show and edit. Publish is disabled while the form is dirty or the saved shape is empty.
- Published: Open new version and Deprecate.
- Publishing: no write actions.
- Deprecated: no authoring actions; table drop remains for holders of `entity:drop_table`.
- Delete appears only when the Entity has never been published.
- Tags are a separate control. On create they submit with the create body. On show and edit they save by themselves and do not dirty the definition form, so Publish and Open new version stay available. While the editable field holds a name that write will submit, the section does not say there are no Tags. A deprecated Entity, and any mode without definition management on that Entity, shows that control in display mode.

The record also carries a Management Members tab, an access control tab, and a data page. Management Members is visible when `can_view_memberships` is true on that Entity. Writes on that tab require `entity:membership_manage`. Access-control rules are `docs/business-entity-access.md` §19. The version tab shows physical table names only when the caller has definition management on that Entity. List, detail, and tabs use the response `management_capabilities` for that Entity. A holder of `entity:membership_manage` can open a management-summary list of every Entity, including when the caller also holds `entity:read`. Summary mode renders only the tabs the caller can use and does not request the full definition when the definition is not visible.

Publish, retry, and recovery follow the Entity version `publish_status` and `alignment` fields. A caller with definition management and without `jobs:read` tracks that status and does not call Job get or logs. A caller with `jobs:read` may open Job detail and logs. Retry is shown only when the caller has the matching management capability.

## 8. Semantic Index

Entity owns the text it submits, the rows in `entity_embeddings`, and the ready bit on `entity_index_state`. Both tables live on the platform metadata database. They are not stored in the entity database and they are not Catalog embedding rows. `entity` does not import `metadata`.

The projected text is `table_name`, `name`, `description`, and Tag names, in assignment order `(name_key, id)`. Blank parts are omitted. Domain names, attributes, dictionary codes, relation targets, business rows, masked values, and hidden schema are not part of the text, so renaming or moving a Business Domain takes effect immediately without re-embedding. The platform does not generate a summary.

A name change, a description change, a Tag assignment change, a Tag rename, a successful publish that moves the serving head, and deprecation delete that Entity's projection row immediately and enqueue one `entity_embed` sweep. The delete does not call the model. Authoring and publication do not wait for the model. A stale head, content hash, generation, or processing contract cannot become the current row.

`entity_embed` is a Job kind minted only by the site **Scheduled Task** `entity_embed:site`, including run-now from Model Service HTTP and from Schedules in Monitoring & jobs. It is not created by `POST /jobs` and not by MCP. Summary is `entity_embed`. `trigger_kind` is `schedule`. Input is empty. Default cadence is daily `0 3 * * *`, evaluated in the site `schedule_timezone` (the parameter seed is UTC). The row is undeletable. The sweep and the Catalog `catalog_embed` sweep do not wait for each other.

The runner takes a site-wide lock named `entity_embed`. Contention ends that Job `succeeded` with `outcome=skipped` and `reason=already_active`. No in-use service (`no_service`), a closed purpose (`closed`), a generation change (`generation_changed`), or a control-revision change (`aborted`) is the same skip and does not set ready.

The first sweep of a generation, and every later full sweep while the index is not ready, sets `entity_index_state.ready` only when every current serving target succeeded. An empty current set can succeed and set ready. A failed current target on that initial sweep fails the Job, leaves ready unset, and drops the failed projection. After ready is set, a sweep that fails some current targets stays ready, records the failed and attempted counts, and leaves those targets as a gap. Ready does not mean every incremental target is present. This rule is not Catalog's partial-failure rule.

A Job whose captured generation or control revision is no longer current cannot set the Entity ready bit.

## 9. Management Audit

Persist a **Management Audit Event** for: Business Entity create, definition save, version open, publish enqueue, deprecate, definition delete, and table drop enqueue; for **Business Domain** assignment (`entity.domain_assign`); for **Dictionary** create, update, and delete; and for **Entity Membership** create, update, and delete (`entity_membership.create`, `entity_membership.update`, `entity_membership.delete`). A membership event records actor, token identity, Entity, subject, capabilities before and after, and the authorization source. Creator auto-assignment, self-assignment by a membership manager, and the first-publish personal Access Grant are auditable. A failed operation writes no success audit. A committed Tag-set change writes one event with resource type `entity`, action `tags.replace`, and the resulting Tag ids. An inline Tag create also writes the Tag create event. A replacement that does not change the set writes neither. A Tag change does not write a definition-save event. Each event records actor, **Instant**, resource, action, and result. Access policy changes and the Entity Access Log follow `docs/business-entity-access.md` §16.

## 10. Non-Goals

1. Moving rows into an **Entity Table** via channel load — mapping, transform, lineage, cadence, and load runs belong to a **Data Channel**.
2. Serving delivery targets and Serving-layer delivery contracts.
3. Composite unique constraints and composite indexes.
4. ALTER of a published **Entity Table**, and any per-Entity schema-evolution policy switch.
5. Dropping a non-empty **Entity Table**, cascading disposal, and reclaiming entity database storage.
6. Serving-reference graphs and undoing deprecate.
7. Collecting Entity Tables as **Catalog Object**s, or registering the entity database as a **Source**.
8. Creating tables inside a Source, or any write SQL against a Source.
9. A hierarchy or inheritance between Business Entities. An **Inbound Reference** is not a saved relationship, and a many-to-many is not a link table or a relationship-entity subtype.
10. Exposing Business Entity definition, the **Entity Data API**, or `search_entities` as Metadata **MCP endpoint** tools. Entity data reads, Entity SQL, and `search_entities` are the **Entity MCP endpoint** (`docs/api-contracts-entity-mcp.md`). Row tools and SQL read through the same Profile Views (`docs/business-entity-access.md` §15).
11. **Semantic Type**, or a JSON Schema or OpenAPI format, as an **Attribute Type**.
12. A unit or quantity on a `decimal` attribute. A later quantity is a new type or a composite value, not a `decimal` config key.
13. A multi-value attribute, including a cardinality on `reference` config. A many-to-many stays two **Entity Reference**s on an ordinary Business Entity.
14. A dictionary as a constraint on a `string` or `integer` attribute, or an integer code kind.
15. A foreign key from a `user` attribute to the metadata database.
16. Row-level semantic search, a lexical fallback from `search_entities`, and applying Catalog's partial-failure ready rule to the Entity index.
17. Authorization by Business Domain or Tag, wildcard Entity Membership, explicit deny, capability-level inheritance, membership expiry, an approval workflow, ordinary Entity-admin reassignment of membership, and bulk membership assignment across Entities.
18. Local physical table drop, local access-log browse, Data Channel management-permission changes, historical creator backfill, and a change to the current `all_clear` dynamic field coverage.

## 11. References

- `docs/business-metadata.md`
- `docs/business-jobs.md`
- `docs/business-model-services.md`
- `docs/business-scheduled-tasks.md`
- `docs/business-login-auth.md`
- `docs/business-entity-access.md`
- `docs/api-contracts-entity-access.md`
- `docs/business-management-console.md`
- `docs/conventions-errors.md`
- `docs/conventions-pagination.md`
- `docs/conventions-time.md`
- `docs/env.md`
- `docs/api-contracts-entity.md`
- `docs/api-contracts-entity-data.md`
- `docs/api-contracts-entity-mcp.md`
- `docs/ui-console-record-form.md`
- `docs/glossary.md`
